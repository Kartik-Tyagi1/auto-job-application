"""SQLite storage for jobs and their scoring / tailoring results."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import get_settings

STATUSES = (
    "new",          # collected, not scored yet
    "scored",       # scored, below the tailoring threshold or waiting for tailoring
    "tailored",     # resume + cover letter generated, ready for review
    "applied",
    "interviewing",
    "offer",
    "rejected",
    "skipped",      # you decided not to apply
    "closed",       # posting disappeared from the job board
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source_key    TEXT NOT NULL UNIQUE,          -- "<ats>:<board>:<native id>"
    company       TEXT NOT NULL,
    category      TEXT,
    ats           TEXT NOT NULL,
    title         TEXT NOT NULL,
    location      TEXT,
    remote        INTEGER NOT NULL DEFAULT 0,
    url           TEXT,
    apply_url     TEXT,
    description   TEXT,
    posted_at     TEXT,
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'new',
    score         INTEGER,
    track         TEXT,
    recommendation TEXT,
    assessment    TEXT,                          -- JSON from the scoring model
    scored_at     TEXT,
    tailored      TEXT,                          -- JSON from the tailoring model (editable)
    tailor_flags  TEXT,                          -- JSON list of review flags
    tailored_at   TEXT,
    resume_pdf    TEXT,
    cover_pdf     TEXT,
    notes         TEXT,
    applied_at    TEXT,
    updated_at    TEXT NOT NULL,
    manual        INTEGER NOT NULL DEFAULT 0,    -- 1 when you added it from a link
    outreach_plan TEXT                           -- JSON: who the posting names, likely manager titles
);
CREATE TABLE IF NOT EXISTS contacts (            -- people you chose to reach out to about a job
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id        INTEGER NOT NULL REFERENCES jobs(id),
    name          TEXT NOT NULL,
    position      TEXT NOT NULL DEFAULT '',
    email         TEXT NOT NULL DEFAULT '',
    confidence    INTEGER,                       -- Hunter's 0-100 estimate that the email is right
    verification  TEXT,
    linkedin      TEXT,
    draft         TEXT,                          -- JSON: subject, email, linkedin_note, follow_up
    draft_warnings TEXT,                         -- JSON list
    sent_at       TEXT,
    followed_up_at TEXT,
    replied_at    TEXT,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS contacts_job ON contacts(job_id);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS jobs_score ON jobs(score);
"""

JSON_COLUMNS = {"assessment", "tailored", "tailor_flags", "outreach_plan"}
CONTACT_JSON_COLUMNS = {"draft", "draft_warnings"}

# Columns added since the first version, for databases created before them.
ADDED_COLUMNS = {"manual": "INTEGER NOT NULL DEFAULT 0", "outreach_plan": "TEXT"}

_lock = threading.Lock()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
    for column in ADDED_COLUMNS.keys() - existing:
        try:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {column} {ADDED_COLUMNS[column]}")
        except sqlite3.OperationalError as exc:  # another thread added it first
            if "duplicate column" not in str(exc):
                raise
    return conn


@contextmanager
def connect(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = _connect(path or get_settings().db_path)
    try:
        with _lock:
            yield conn
            conn.commit()
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    for column in JSON_COLUMNS:
        if data.get(column):
            data[column] = json.loads(data[column])
    data["remote"] = bool(data.get("remote"))
    return data


def upsert_job(conn: sqlite3.Connection, job: dict[str, Any]) -> bool:
    """Insert a newly seen job or refresh last_seen. Returns True when the job is new."""
    ts = now()
    existing = conn.execute(
        "SELECT id, status, score FROM jobs WHERE source_key = ?", (job["source_key"],)
    ).fetchone()
    if existing:
        status = existing["status"]
        if status == "closed":  # the posting came back
            status = "new" if existing["score"] is None else "scored"
        conn.execute(
            """UPDATE jobs SET title=?, location=?, remote=?, url=?, apply_url=?, description=?,
               posted_at=?, last_seen=?, status=?, updated_at=?, manual=MAX(manual, ?) WHERE id=?""",
            (job["title"], job.get("location"), int(job.get("remote", False)), job.get("url"),
             job.get("apply_url"), job.get("description"), job.get("posted_at"), ts, status, ts,
             int(job.get("manual", False)), existing["id"]),
        )
        return False
    conn.execute(
        """INSERT INTO jobs (source_key, company, category, ats, title, location, remote, url,
           apply_url, description, posted_at, first_seen, last_seen, status, updated_at, manual)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'new', ?, ?)""",
        (job["source_key"], job["company"], job.get("category"), job["ats"], job["title"],
         job.get("location"), int(job.get("remote", False)), job.get("url"), job.get("apply_url"),
         job.get("description"), job.get("posted_at"), ts, ts, ts, int(job.get("manual", False))),
    )
    return True


def mark_closed(conn: sqlite3.Connection, company: str, seen_keys: set[str]) -> int:
    """Close jobs from a company whose postings are no longer on its board. Jobs you added yourself stay open."""
    rows = conn.execute(
        "SELECT id, source_key FROM jobs WHERE company = ? AND manual = 0 AND status IN ('new', 'scored', 'tailored')",
        (company,),
    ).fetchall()
    closed = [r["id"] for r in rows if r["source_key"] not in seen_keys]
    for job_id in closed:
        conn.execute("UPDATE jobs SET status='closed', updated_at=? WHERE id=?", (now(), job_id))
    return len(closed)


def get_job(conn: sqlite3.Connection, job_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return row_to_dict(row) if row else None


def update_job(conn: sqlite3.Connection, job_id: int, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = now()
    for column in JSON_COLUMNS & fields.keys():
        if fields[column] is not None and not isinstance(fields[column], str):
            fields[column] = json.dumps(fields[column])
    assignments = ", ".join(f"{column} = ?" for column in fields)
    conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", (*fields.values(), job_id))


# --- People you reach out to ---------------------------------------------------------------


def _contact(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    for column in CONTACT_JSON_COLUMNS:
        data[column] = json.loads(data[column]) if data[column] else None
    return data


def list_contacts(conn: sqlite3.Connection, job_id: int) -> list[dict[str, Any]]:
    return [_contact(r) for r in conn.execute("SELECT * FROM contacts WHERE job_id = ? ORDER BY id", (job_id,))]


def get_contact(conn: sqlite3.Connection, contact_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
    return _contact(row) if row else None


def add_contact(conn: sqlite3.Connection, job_id: int, contact: dict[str, Any]) -> None:
    columns = ("name", "position", "email", "confidence", "verification", "linkedin")
    conn.execute(
        f"INSERT INTO contacts (job_id, created_at, {', '.join(columns)}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (job_id, now(), *(contact.get(c) for c in columns)),
    )


def update_contact(conn: sqlite3.Connection, contact_id: int, **fields: Any) -> None:
    if not fields:
        return
    for column in CONTACT_JSON_COLUMNS & fields.keys():
        fields[column] = json.dumps(fields[column])
    assignments = ", ".join(f"{column} = ?" for column in fields)
    conn.execute(f"UPDATE contacts SET {assignments} WHERE id = ?", (*fields.values(), contact_id))


def delete_contact(conn: sqlite3.Connection, contact_id: int) -> None:
    conn.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
