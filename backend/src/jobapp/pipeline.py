"""The three pipeline stages: collect -> score -> tailor."""

from __future__ import annotations

import contextvars
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Callable

from . import db
from .config import current_user, get_settings
from .filters import prefilter
from .llm import LLMError
from .profile import Profile, load_profile
from .render import render_application
from .scoring import FitAssessment, score_job
from .sources import SourceError, fetch_company_jobs, load_companies, make_client
from .tailoring import TailoredApplication, review, tailor_job

log = logging.getLogger("jobapp")


@dataclass
class RunState:
    """Progress of the current run, polled by the dashboard."""

    running: bool = False
    stage: str = "idle"
    done: int = 0
    total: int = 0
    messages: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)

    def log(self, message: str) -> None:
        log.info(message)
        self.messages = (self.messages + [message])[-200:]

    def error(self, message: str) -> None:
        log.warning(message)
        self.errors = (self.errors + [message])[-200:]

    def add_usage(self, usage: dict[str, int]) -> None:
        for key, value in usage.items():
            self.usage[key] = self.usage.get(key, 0) + value


_states: dict[str, RunState] = {}
_run_lock = threading.Lock()


def state_for(user: str | None = None) -> RunState:
    """Run progress for one user (defaults to the active user)."""
    user = user or get_settings().user
    return _states.setdefault(user, RunState())


def run_in_progress() -> bool:
    return _run_lock.locked()


def _submit(pool: ThreadPoolExecutor, fn, *args):
    # Carry the active user into the worker thread.
    return pool.submit(contextvars.copy_context().run, fn, *args)


def collect(state: RunState | None = None, profile: Profile | None = None) -> dict[str, int]:
    state = state or state_for()
    profile = profile or load_profile()
    companies = load_companies()
    state.stage, state.done, state.total = "collect", 0, len(companies)
    stats = {"companies": len(companies), "seen": 0, "kept": 0, "new": 0, "closed": 0, "errors": 0}

    def fetch(company):
        with make_client() as client:
            return company, fetch_company_jobs(company, client)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [_submit(pool, fetch, c) for c in companies]
        for future in as_completed(futures):
            state.done += 1
            try:
                company, jobs = future.result()
            except (SourceError, Exception) as exc:  # noqa: BLE001 - one bad board shouldn't stop the run
                stats["errors"] += 1
                state.error(f"collect: {exc}")
                continue
            stats["seen"] += len(jobs)
            kept = [j for j in jobs if prefilter(j, profile.search).keep]
            with db.connect() as conn:
                for job in kept:
                    stats["new"] += db.upsert_job(conn, job)
                # A posting that vanished from the board, or that no longer passes the filters, is closed.
                stats["closed"] += db.mark_closed(conn, company.name, {j["source_key"] for j in kept})
            stats["kept"] += len(kept)
    state.log(
        f"Collected {stats['seen']} postings from {stats['companies']} companies; "
        f"{stats['kept']} match your filters ({stats['new']} new, {stats['closed']} closed)."
    )
    return stats


def _parallel(items: list[dict[str, Any]], worker: Callable[[dict[str, Any]], None], state: RunState) -> None:
    with ThreadPoolExecutor(max_workers=get_settings().llm_workers) as pool:
        futures = {_submit(pool, worker, item): item for item in items}
        for future in as_completed(futures):
            state.done += 1
            item = futures[future]
            try:
                future.result()
            except Exception as exc:  # noqa: BLE001
                state.error(f"{state.stage}: {item['company']} - {item['title']}: {exc}")


def score_one(job: dict[str, Any], profile: Profile, state: RunState | None = None) -> FitAssessment:
    state = state or state_for()
    assessment, usage = score_job(job, profile)
    state.add_usage(usage)
    with db.connect() as conn:
        current = db.get_job(conn, job["id"])
        status = current["status"] if current and current["status"] not in ("new", "closed") else "scored"
        db.update_job(
            conn, job["id"],
            score=assessment.score, track=assessment.track, recommendation=assessment.recommendation,
            assessment=assessment.model_dump(), scored_at=db.now(), status=status,
        )
    return assessment


def score(state: RunState | None = None, profile: Profile | None = None, limit: int | None = None) -> int:
    state = state or state_for()
    profile = profile or load_profile()
    limit = limit or get_settings().max_score_per_run
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status = 'new' ORDER BY first_seen DESC LIMIT ?", (limit,)
        ).fetchall()
    jobs = [db.row_to_dict(r) for r in rows]
    state.stage, state.done, state.total = "score", 0, len(jobs)
    _parallel(jobs, lambda job: score_one(job, profile, state), state)
    state.log(f"Scored {len(jobs)} jobs.")
    return len(jobs)


def tailor_one(job: dict[str, Any], profile: Profile, state: RunState | None = None) -> None:
    assessment = FitAssessment.model_validate(job["assessment"])
    tailored, flags, usage = tailor_job(job, assessment, profile)
    (state or state_for()).add_usage(usage)
    resume_pdf, cover_pdf = render_application(job, tailored, profile, assessment.track)
    with db.connect() as conn:
        db.update_job(
            conn, job["id"],
            tailored=tailored.model_dump(), tailor_flags=flags, tailored_at=db.now(),
            resume_pdf=str(resume_pdf), cover_pdf=str(cover_pdf),
            status="tailored" if job["status"] in ("new", "scored") else job["status"],
        )


def rerender(job: dict[str, Any], profile: Profile | None = None) -> list[dict[str, str]]:
    """Re-check and re-render after you edit a tailored draft in the dashboard."""
    profile = profile or load_profile()
    tailored, flags = review(TailoredApplication.model_validate(job["tailored"]), profile)
    resume_pdf, cover_pdf = render_application(job, tailored, profile, job.get("track") or profile.default_track())
    with db.connect() as conn:
        db.update_job(conn, job["id"], tailored=tailored.model_dump(), tailor_flags=flags,
                      resume_pdf=str(resume_pdf), cover_pdf=str(cover_pdf))
    return flags


def tailor(state: RunState | None = None, profile: Profile | None = None, limit: int | None = None) -> int:
    state = state or state_for()
    settings = get_settings()
    profile = profile or load_profile()
    limit = limit or settings.max_tailor_per_run
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT * FROM jobs WHERE status = 'scored' AND tailored IS NULL AND score >= ?
               AND recommendation != 'skip' ORDER BY score DESC LIMIT ?""",
            (settings.tailor_threshold, limit),
        ).fetchall()
    jobs = [db.row_to_dict(r) for r in rows]
    state.stage, state.done, state.total = "tailor", 0, len(jobs)
    _parallel(jobs, lambda job: tailor_one(job, profile, state), state)
    state.log(f"Tailored {len(jobs)} applications (score >= {settings.tailor_threshold}).")
    return len(jobs)


def run_all(stages: tuple[str, ...] = ("collect", "score", "tailor"), user: str | None = None) -> None:
    """Run the pipeline for one user. Only one run (for any user) happens at a time."""
    if user:
        current_user.set(user)
    state = state_for()
    if not _run_lock.acquire(blocking=False):
        state.error("Another run is already in progress.")
        state.running = False
        return
    try:
        state.running, state.errors, state.messages, state.usage = True, [], [], {}
        profile = load_profile()
        if "collect" in stages:
            collect(state, profile)
        if "score" in stages or "tailor" in stages:
            if not get_settings().has_api_key:
                raise LLMError("ANTHROPIC_API_KEY is not set in .env, so scoring and tailoring are skipped.")
        if "score" in stages:
            score(state, profile)
        if "tailor" in stages:
            tailor(state, profile)
        state.log("Run finished.")
    except Exception as exc:  # noqa: BLE001
        state.error(str(exc))
    finally:
        state.running, state.stage = False, "idle"
        _run_lock.release()
