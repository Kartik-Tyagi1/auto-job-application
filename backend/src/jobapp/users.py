"""People who use this install. Each user is a folder under data/users/<id>/.

data/users/<id>/
    user.json        {"name": "Display Name"}
    profile.yaml     their facts bank and search preferences
    companies.yaml   optional: their own company list (else data/companies.yaml)
    jobapp.db        their jobs, scores and statuses
    output/          their generated PDFs
    resumes/         optional: their original resume PDFs, for reference
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import yaml

from .config import clear_settings_cache, data_dir, users_dir

USER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "user"


def list_user_ids() -> list[str]:
    root = users_dir()
    if not root.exists():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir() and (p / "user.json").exists())


def _user_dir(user_id: str) -> Path:
    if not USER_ID_RE.match(user_id):
        raise ValueError(f"Invalid user id '{user_id}'")
    return users_dir() / user_id


def user_exists(user_id: str) -> bool:
    return USER_ID_RE.match(user_id) is not None and (users_dir() / user_id / "user.json").exists()


def get_user(user_id: str) -> dict[str, Any]:
    folder = _user_dir(user_id)
    meta = json.loads((folder / "user.json").read_text())
    return {"id": user_id, "name": meta.get("name", user_id), "has_profile": (folder / "profile.yaml").exists()}


def list_users() -> list[dict[str, Any]]:
    return [get_user(user_id) for user_id in list_user_ids()]


def create_user(name: str, profile_text: str | None = None) -> dict[str, Any]:
    name = name.strip()
    if not name:
        raise ValueError("Name is required")
    base = slugify(name)
    user_id, n = base, 2
    while (users_dir() / user_id).exists():
        user_id, n = f"{base}-{n}", n + 1
    folder = _user_dir(user_id)
    folder.mkdir(parents=True)
    (folder / "user.json").write_text(json.dumps({"name": name}, indent=2))
    if profile_text:
        (folder / "profile.yaml").write_text(profile_text)
    return get_user(user_id)


def rename_user(user_id: str, name: str) -> dict[str, Any]:
    folder = _user_dir(user_id)
    (folder / "user.json").write_text(json.dumps({"name": name.strip()}, indent=2))
    return get_user(user_id)


def delete_user(user_id: str) -> None:
    """Permanently delete a user's folder: profile, jobs, scores and PDFs."""
    folder = _user_dir(user_id)
    if not (folder / "user.json").exists():
        raise FileNotFoundError(user_id)
    shutil.rmtree(folder)
    clear_settings_cache()


def migrate_single_user_layout() -> str | None:
    """Copy a pre-multi-user install (data/profile.yaml, data/jobapp.db, data/output/) into
    data/users/<name>/. Runs once; returns the new user id if it migrated anything.

    The originals are left in place (copied, not moved) so the old version keeps working
    if you switch back; delete them once you're happy with the new layout."""
    root = data_dir()
    legacy_profile = root / "profile.yaml"
    if not legacy_profile.exists() or list_user_ids():
        return None
    try:
        name = yaml.safe_load(legacy_profile.read_text())["contact"]["name"]
    except Exception:  # noqa: BLE001
        name = "Me"
    user = create_user(name)
    folder = _user_dir(user["id"])
    for item in ("profile.yaml", "jobapp.db", "jobapp.db-wal", "jobapp.db-shm", "output", "resumes"):
        source = root / item
        if source.is_dir():
            shutil.copytree(source, folder / item)
        elif source.exists():
            shutil.copy2(source, folder / item)
    db_path = folder / "jobapp.db"
    if db_path.exists():
        old_prefix, new_prefix = str(root / "output"), str(folder / "output")
        with sqlite3.connect(db_path) as conn:
            for column in ("resume_pdf", "cover_pdf"):
                conn.execute(
                    f"UPDATE jobs SET {column} = REPLACE({column}, ?, ?) WHERE {column} IS NOT NULL",
                    (old_prefix, new_prefix),
                )
    clear_settings_cache()
    return user["id"]
