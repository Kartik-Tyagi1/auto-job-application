"""HTTP API for the review dashboard (frontend/)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, pipeline
from .config import REPO_ROOT, get_settings
from .profile import load_profile
from .scoring import rank_value
from .tailoring import TailoredApplication

app = FastAPI(title="Job Application Automation")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

LIST_COLUMNS = (
    "id, company, category, ats, title, location, remote, url, apply_url, posted_at, first_seen, "
    "status, score, track, recommendation, scored_at, tailored_at, applied_at, notes"
)


def _job_or_404(conn, job_id: int) -> dict[str, Any]:
    job = db.get_job(conn, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@app.get("/api/config")
def config() -> dict[str, Any]:
    settings = get_settings()
    return {
        "apply_threshold": settings.apply_threshold,
        "tailor_threshold": settings.tailor_threshold,
        "scoring_model": settings.scoring_model,
        "tailoring_model": settings.tailoring_model,
        "has_api_key": settings.has_api_key,
        "profile_found": settings.profile_path.exists(),
        "statuses": db.STATUSES,
    }


def _link_label(url: str) -> str:
    lowered = url.lower()
    if "linkedin.com" in lowered:
        return "LinkedIn"
    if "github.com" in lowered:
        return f"GitHub ({url.rstrip('/').rsplit('/', 1)[-1]})"
    return url.split("//")[-1].split("/")[0]


@app.get("/api/quick-copy")
def quick_copy() -> list[dict[str, str]]:
    """Your contact details and links, for pasting into application forms."""
    try:
        contact = load_profile().contact
    except FileNotFoundError:
        return []
    items = [{"label": "Email", "value": contact.email}]
    if contact.phone:
        items.append({"label": "Phone", "value": contact.phone})
    for link in contact.links:
        url = link if link.startswith(("http://", "https://")) else f"https://{link}"
        items.append({"label": _link_label(url), "value": url})
    return items


@app.get("/api/stats")
def stats() -> dict[str, Any]:
    threshold = get_settings().apply_threshold
    with db.connect() as conn:
        by_status = dict(conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())
        buckets = dict(conn.execute(
            """SELECT CASE WHEN score <= 10 THEN 0 ELSE (score - 1) / 10 END AS bucket, COUNT(*)
               FROM jobs WHERE score IS NOT NULL AND status != 'closed' GROUP BY bucket"""
        ).fetchall())
        unscored = conn.execute("SELECT COUNT(*) FROM jobs WHERE score IS NULL AND status != 'closed'").fetchone()[0]
        strong = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE score >= ? AND status NOT IN ('closed', 'skipped')", (threshold,)
        ).fetchone()[0]
    return {
        "by_status": by_status,
        "strong_matches": strong,
        "total": sum(by_status.values()),
        "unscored": unscored,
        # Score ranges 0-10, 11-20, ..., 91-100, keyed by their lower bound.
        "score_ranges": {("0" if b == 0 else str(b * 10 + 1)): buckets.get(b, 0) for b in range(10)},
    }


@app.get("/api/jobs")
def list_jobs(
    status: str | None = None,
    min_score: int | None = None,
    max_score: int | None = None,
    scored: bool | None = None,
    track: str | None = None,
    q: str | None = None,
    include_closed: bool = False,
) -> list[dict[str, Any]]:
    clauses, params = [], []
    if status:
        clauses.append("status = ?")
        params.append(status)
    elif not include_closed:
        clauses.append("status != 'closed'")
    if min_score is not None:
        clauses.append("score >= ?")
        params.append(min_score)
    if max_score is not None:
        clauses.append("score <= ?")
        params.append(max_score)
    if scored is not None:
        clauses.append("score IS NOT NULL" if scored else "score IS NULL")
    if track:
        clauses.append("track = ?")
        params.append(track)
    if q:
        clauses.append("(title LIKE ? OR company LIKE ? OR location LIKE ?)")
        params += [f"%{q}%"] * 3
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db.connect() as conn:
        rows = conn.execute(f"SELECT {LIST_COLUMNS} FROM jobs {where}", params).fetchall()
    jobs = [db.row_to_dict(r) for r in rows]
    jobs.sort(key=lambda j: (rank_value(j["score"], j["track"]), j["first_seen"]), reverse=True)
    return jobs


@app.get("/api/jobs/{job_id}")
def job_detail(job_id: int) -> dict[str, Any]:
    with db.connect() as conn:
        return _job_or_404(conn, job_id)


class JobUpdate(BaseModel):
    status: Literal[db.STATUSES] | None = None  # type: ignore[valid-type]
    notes: str | None = None


@app.patch("/api/jobs/{job_id}")
def update_job(job_id: int, update: JobUpdate) -> dict[str, Any]:
    fields = update.model_dump(exclude_none=True)
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
        if fields.get("status") == "applied" and not job.get("applied_at"):
            fields["applied_at"] = db.now()
        db.update_job(conn, job_id, **fields)
        return db.get_job(conn, job_id)


@app.post("/api/jobs/{job_id}/score")
def rescore(job_id: int) -> dict[str, Any]:
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
    pipeline.score_one(job, load_profile())
    return job_detail(job_id)


@app.post("/api/jobs/{job_id}/tailor")
def retailor(job_id: int) -> dict[str, Any]:
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
    profile = load_profile()
    if not job.get("assessment"):
        pipeline.score_one(job, profile)
        job = job_detail(job_id)
    pipeline.tailor_one(job, profile)
    return job_detail(job_id)


@app.put("/api/jobs/{job_id}/tailored")
def save_tailored(job_id: int, tailored: TailoredApplication) -> dict[str, Any]:
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
    job["tailored"] = tailored.model_dump()
    pipeline.rerender(job)
    return job_detail(job_id)


@app.get("/api/jobs/{job_id}/{kind}.pdf")
def job_pdf(job_id: int, kind: Literal["resume", "cover"]) -> FileResponse:
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
    path = job.get("resume_pdf" if kind == "resume" else "cover_pdf")
    if not path or not Path(path).exists():
        raise HTTPException(404, "Not generated yet")
    return FileResponse(path, media_type="application/pdf", filename=Path(path).name,
                        content_disposition_type="inline")


class RunRequest(BaseModel):
    stages: list[Literal["collect", "score", "tailor"]] = ["collect", "score", "tailor"]


@app.post("/api/pipeline/run")
def start_run(request: RunRequest) -> dict[str, Any]:
    if pipeline.STATE.running:
        raise HTTPException(409, "A run is already in progress")
    threading.Thread(target=pipeline.run_all, args=(tuple(request.stages),), daemon=True).start()
    return {"started": True}


@app.get("/api/pipeline/status")
def run_status() -> dict[str, Any]:
    state = pipeline.STATE
    return {
        "running": state.running, "stage": state.stage, "done": state.done, "total": state.total,
        "messages": state.messages[-20:], "errors": state.errors[-20:], "usage": state.usage,
    }


# Serve the built dashboard (npm run build) from the same server when it exists.
_dist = REPO_ROOT / "frontend" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="dashboard")
