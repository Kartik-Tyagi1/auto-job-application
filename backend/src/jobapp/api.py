"""HTTP API for the review dashboard (frontend/)."""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from . import db, links, outreach, pipeline, users
from .config import REPO_ROOT, current_user, get_settings
from .llm import LLMError
from .profile import load_profile, parse_profile
from .scoring import rank_value
from .sources import SourceError
from .tailoring import TailoredApplication

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    users.migrate_single_user_layout()
    yield


app = FastAPI(title="Job Application Automation", lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

USER_HEADER = "X-Jobapp-User"


@app.exception_handler(LLMError)
def _llm_error(_request: Request, exc: LLMError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=502)


@app.exception_handler(outreach.OutreachError)
def _outreach_error(_request: Request, exc: outreach.OutreachError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.middleware("http")
async def _select_user(request: Request, call_next):
    """Every /api call except /api/users acts as the user named in the X-Jobapp-User header
    (or ?user= for links such as PDF previews)."""
    path = request.url.path
    if path.startswith("/api/") and not path.startswith("/api/users"):
        user = request.headers.get(USER_HEADER) or request.query_params.get("user")
        if not user or not users.user_exists(user):
            return JSONResponse({"detail": "Choose a user first."}, status_code=400)
        token = current_user.set(user)
        try:
            return await call_next(request)
        finally:
            current_user.reset(token)
    return await call_next(request)


def _profile_or_400():
    try:
        return load_profile()
    except FileNotFoundError as exc:
        raise HTTPException(400, "This user has no profile yet. Set one up in the Profile tab.") from exc
    except (ValidationError, ValueError) as exc:
        raise HTTPException(400, f"This user's profile has an error: {exc}") from exc


# --- Users ---------------------------------------------------------------------------


@app.get("/api/users")
def list_users() -> list[dict[str, Any]]:
    return users.list_users()


class NewUser(BaseModel):
    name: str


@app.post("/api/users")
def create_user(body: NewUser) -> dict[str, Any]:
    try:
        return users.create_user(body.name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.patch("/api/users/{user_id}")
def rename_user(user_id: str, body: NewUser) -> dict[str, Any]:
    if not users.user_exists(user_id):
        raise HTTPException(404, "No such user")
    return users.rename_user(user_id, body.name)


@app.delete("/api/users/{user_id}")
def delete_user(user_id: str) -> dict[str, bool]:
    if not users.user_exists(user_id):
        raise HTTPException(404, "No such user")
    if pipeline.run_in_progress():
        raise HTTPException(409, "Wait for the current run to finish first.")
    users.delete_user(user_id)
    return {"deleted": True}


# --- Profile -------------------------------------------------------------------------


@app.get("/api/profile")
def get_profile() -> dict[str, Any]:
    path = get_settings().profile_path
    if not path.exists():
        example = REPO_ROOT / "data" / "profile.example.yaml"
        return {"exists": False, "yaml": example.read_text() if example.exists() else "", "error": None}
    text = path.read_text()
    try:
        parse_profile(text)
        error = None
    except Exception as exc:  # noqa: BLE001
        error = str(exc)
    return {"exists": True, "yaml": text, "error": error}


class ProfileText(BaseModel):
    yaml: str


@app.put("/api/profile")
def save_profile(body: ProfileText) -> dict[str, Any]:
    try:
        parse_profile(body.yaml)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"Not saved: {exc}") from exc
    path = get_settings().profile_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body.yaml)
    return get_profile()


@app.post("/api/profile/from-resume")
def profile_from_resume(files: list[UploadFile] = File(...), notes: str = Form("")) -> dict[str, Any]:
    """Draft a profile from resume PDFs. The draft is returned for review, not saved."""
    if not get_settings().has_api_key:
        raise HTTPException(400, "Add ANTHROPIC_API_KEY to .env first.")
    pdfs = []
    for upload in files:
        data = upload.file.read()
        if not data.startswith(b"%PDF"):
            raise HTTPException(400, f"{upload.filename} isn't a PDF.")
        pdfs.append((upload.filename or "resume.pdf", data))
    from .profile_builder import build_profile

    text, usage = build_profile(pdfs, notes)
    resumes = get_settings().user_dir / "resumes"
    resumes.mkdir(parents=True, exist_ok=True)
    for filename, data in pdfs:
        (resumes / Path(filename).name).write_bytes(data)
    return {"yaml": text, "usage": usage}

LIST_COLUMNS = (
    "id, company, category, ats, title, location, remote, url, apply_url, posted_at, first_seen, "
    "status, score, track, recommendation, scored_at, tailored_at, applied_at, notes"
)


# A message went out a week ago, with no reply and no follow-up, and the job is still waiting on an answer.
FOLLOW_UP_DUE = """(status = 'applied' AND EXISTS (SELECT 1 FROM contacts c WHERE c.job_id = jobs.id
    AND c.sent_at <= ? AND c.followed_up_at IS NULL AND c.replied_at IS NULL))"""


def _follow_up_cutoff() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=outreach.FOLLOW_UP_DAYS)).isoformat(timespec="seconds")


def _job_or_404(conn, job_id: int) -> dict[str, Any]:
    job = db.get_job(conn, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@app.get("/api/config")
def config() -> dict[str, Any]:
    settings = get_settings()
    tracks: dict[str, str] = {}
    preferred = None
    try:
        profile = load_profile()
        tracks = {name: profile.track_label(name) for name in profile.tracks}
        preferred = profile.search.preferred_track
    except Exception:  # noqa: BLE001 - missing or invalid profile: the dashboard shows why
        pass
    return {
        "user": settings.user,
        "tracks": tracks,
        "preferred_track": preferred,
        "apply_threshold": settings.apply_threshold,
        "tailor_threshold": settings.tailor_threshold,
        "scoring_model": settings.scoring_model,
        "tailoring_model": settings.tailoring_model,
        "has_api_key": settings.has_api_key,
        "has_hunter_key": outreach.hunter_key() is not None,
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
        follow_ups = conn.execute(f"SELECT COUNT(*) FROM jobs WHERE {FOLLOW_UP_DUE}", (_follow_up_cutoff(),)).fetchone()[0]
    return {
        "by_status": by_status,
        "strong_matches": strong,
        "total": sum(by_status.values()),
        "unscored": unscored,
        "follow_ups_due": follow_ups,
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
    manual: bool | None = None,
    follow_up: bool = False,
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
    if manual is not None:
        clauses.append("manual = ?")
        params.append(int(manual))
    if follow_up:
        clauses.append(FOLLOW_UP_DUE)
        params.append(_follow_up_cutoff())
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
    try:
        preferred = load_profile().search.preferred_track
    except Exception:  # noqa: BLE001
        preferred = None
    jobs.sort(key=lambda j: (rank_value(j["score"], j["track"], preferred), j["first_seen"]), reverse=True)
    return jobs


class NewJob(BaseModel):
    """A link on its own is read automatically. Send the details too when the page can't be read."""

    url: str
    title: str = ""
    company: str = ""
    location: str = ""
    description: str = ""


@app.post("/api/jobs")
def add_job(new: NewJob) -> dict[str, Any]:
    """Add one posting by link. It isn't scored until you ask for it or the next run."""
    pasted = {k: v.strip() for k, v in new.model_dump(exclude={"url"}).items()}
    try:
        url = links.normalize_url(new.url)
        if any(pasted.values()):
            if not (pasted["title"] and pasted["company"] and pasted["description"]):
                raise SourceError("Fill in the title, company and description.")
            ats, source_key = links.source_for(url)
            job = {**pasted, "ats": ats, "source_key": source_key, "url": url, "apply_url": url,
                   "remote": "remote" in pasted["location"].lower()}
        else:
            job = links.fetch_job(url)
    except SourceError as exc:
        raise HTTPException(422, str(exc)) from exc
    with db.connect() as conn:
        db.upsert_job(conn, {**job, "manual": True})
        row = conn.execute("SELECT id FROM jobs WHERE source_key = ?", (job["source_key"],)).fetchone()
        return db.get_job(conn, row["id"])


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
    pipeline.score_one(job, _profile_or_400())
    return job_detail(job_id)


@app.post("/api/jobs/{job_id}/tailor")
def retailor(job_id: int) -> dict[str, Any]:
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
    profile = _profile_or_400()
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


# --- Reaching out ----------------------------------------------------------------------


def _outreach(job_id: int) -> dict[str, Any]:
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
        contacts = db.list_contacts(conn, job_id)
    cutoff = _follow_up_cutoff()
    for contact in contacts:
        waiting = contact["sent_at"] and not contact["followed_up_at"] and not contact["replied_at"]
        contact["follow_up_due"] = bool(waiting and job["status"] == "applied" and contact["sent_at"] <= cutoff)
    plan = job.get("outreach_plan")
    return {"plan": plan, "searches": outreach.linkedin_searches(job["company"], plan), "contacts": contacts}


@app.get("/api/jobs/{job_id}/outreach")
def get_outreach(job_id: int) -> dict[str, Any]:
    return _outreach(job_id)


@app.post("/api/jobs/{job_id}/outreach/plan")
def plan_outreach(job_id: int) -> dict[str, Any]:
    """Read the posting for named people and the hiring manager's likely titles."""
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
    plan, usage = outreach.make_plan(job)
    pipeline.state_for().add_usage(usage)
    with db.connect() as conn:
        db.update_job(conn, job_id, outreach_plan=plan.model_dump())
    return _outreach(job_id)


class PeopleSearch(BaseModel):
    department: outreach.Department
    domain: str = ""


@app.post("/api/jobs/{job_id}/outreach/search")
def search_people(job_id: int, search: PeopleSearch) -> dict[str, Any]:
    """People at the company, from Hunter. Only the ones you add are saved."""
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
    return outreach.find_people(job["company"], search.domain, search.department)


class NewContact(BaseModel):
    name: str
    position: str = ""
    email: str = ""
    confidence: int | None = None
    verification: str | None = None
    linkedin: str | None = None
    domain: str = ""
    find_email: bool = False


@app.post("/api/jobs/{job_id}/contacts")
def add_contact(job_id: int, new: NewContact) -> dict[str, Any]:
    contact = new.model_dump(exclude={"domain", "find_email"})
    for key in ("name", "position", "email"):
        contact[key] = contact[key].strip()
    contact["linkedin"] = outreach.linkedin_profile(new.linkedin)
    if not contact["name"]:
        raise HTTPException(422, "Enter the person's name.")
    with db.connect() as conn:
        job = _job_or_404(conn, job_id)
        names = {c["name"].lower() for c in db.list_contacts(conn, job_id)}
    if contact["name"].lower() in names:
        raise HTTPException(409, f"{contact['name']} is already on this job.")
    found = None
    if new.find_email and not contact["email"]:
        found = outreach.find_email(job["company"], new.domain, contact["name"])
        if found:
            contact.update({**found, "position": contact["position"] or found["position"]})
    with db.connect() as conn:
        db.add_contact(conn, job_id, contact)
    return {**_outreach(job_id), "email_found": bool(found)}


def _contact_or_404(conn, contact_id: int) -> dict[str, Any]:
    contact = db.get_contact(conn, contact_id)
    if not contact:
        raise HTTPException(404, "Contact not found")
    return contact


class ContactUpdate(BaseModel):
    """Set sent, followed_up or replied to record when it happened, or to false to undo."""

    email: str | None = None
    draft: outreach.Draft | None = None
    sent: bool | None = None
    followed_up: bool | None = None
    replied: bool | None = None


@app.patch("/api/contacts/{contact_id}")
def update_contact(contact_id: int, update: ContactUpdate) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if update.email is not None:
        # A corrected address no longer has Hunter's confidence behind it.
        fields.update(email=update.email.strip(), confidence=None, verification=None)
    if update.draft is not None:
        fields["draft"] = update.draft.model_dump()
    for name in ("sent", "followed_up", "replied"):
        value = getattr(update, name)
        if value is not None:
            fields[f"{name}_at"] = db.now() if value else None
    with db.connect() as conn:
        contact = _contact_or_404(conn, contact_id)
        db.update_contact(conn, contact_id, **fields)
    return _outreach(contact["job_id"])


@app.delete("/api/contacts/{contact_id}")
def delete_contact(contact_id: int) -> dict[str, Any]:
    with db.connect() as conn:
        contact = _contact_or_404(conn, contact_id)
        db.delete_contact(conn, contact_id)
    return _outreach(contact["job_id"])


@app.post("/api/contacts/{contact_id}/draft")
def draft_messages(contact_id: int) -> dict[str, Any]:
    with db.connect() as conn:
        contact = _contact_or_404(conn, contact_id)
        job = _job_or_404(conn, contact["job_id"])
    draft, warnings, usage = outreach.write_draft(job, contact, _profile_or_400())
    pipeline.state_for().add_usage(usage)
    with db.connect() as conn:
        db.update_contact(conn, contact_id, draft=draft, draft_warnings=warnings)
    return _outreach(contact["job_id"])


class RunRequest(BaseModel):
    stages: list[Literal["collect", "score", "tailor"]] = ["collect", "score", "tailor"]


@app.post("/api/pipeline/run")
def start_run(request: RunRequest) -> dict[str, Any]:
    if pipeline.run_in_progress():
        raise HTTPException(409, "A run is already in progress")
    _profile_or_400()
    user = get_settings().user
    state = pipeline.state_for(user)
    state.running, state.stage, state.done, state.total = True, request.stages[0], 0, 0
    threading.Thread(target=pipeline.run_all, args=(tuple(request.stages), user), daemon=True).start()
    return {"started": True}


@app.get("/api/pipeline/status")
def run_status() -> dict[str, Any]:
    state = pipeline.state_for()
    return {
        "running": state.running, "stage": state.stage, "done": state.done, "total": state.total,
        "messages": state.messages[-20:], "errors": state.errors[-20:], "usage": state.usage,
    }


# Serve the built dashboard (npm run build) from the same server when it exists.
_dist = REPO_ROOT / "frontend" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="dashboard")
