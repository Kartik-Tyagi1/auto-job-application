"""Settings, loaded from the repo-root .env file and environment variables.

Each person using the tool gets their own folder under data/users/<user id>/ holding their
profile, database and generated PDFs. The active user is tracked in a context variable that
the API sets per request and the CLI sets from --user.
"""

from __future__ import annotations

import contextvars
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")

current_user: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_user", default=None)


def _path(name: str, default: Path) -> Path:
    value = os.getenv(name)
    if not value:
        return default
    path = Path(value).expanduser()
    return path if path.is_absolute() else REPO_ROOT / path


def data_dir() -> Path:
    return _path("JOBAPP_DATA_DIR", REPO_ROOT / "data")


def users_dir() -> Path:
    return data_dir() / "users"


@dataclass(frozen=True)
class Settings:
    user: str
    user_dir: Path
    profile_path: Path
    companies_path: Path
    db_path: Path
    output_dir: Path
    scoring_model: str
    tailoring_model: str
    scoring_effort: str
    tailoring_effort: str
    apply_threshold: int
    tailor_threshold: int
    preferred_rank_bonus: int
    max_score_per_run: int
    max_tailor_per_run: int
    llm_workers: int
    browser_channel: str | None

    @property
    def has_api_key(self) -> bool:
        return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


class NoUserError(LookupError):
    pass


def resolve_user(user: str | None = None) -> str:
    """The user to act as: explicit, then the request/CLI context, then JOBAPP_USER, then the only/first user."""
    from .users import list_user_ids  # local import: users.py imports this module

    user = user or current_user.get() or os.getenv("JOBAPP_USER")
    if user:
        return user
    ids = list_user_ids()
    if not ids:
        raise NoUserError("No users yet. Add one in the dashboard or with `uv run jobapp users add <name>`.")
    return ids[0]


def get_settings(user: str | None = None) -> Settings:
    return _settings_for(resolve_user(user))


@lru_cache
def _settings_for(user: str) -> Settings:
    user_dir = users_dir() / user
    apply_threshold = int(os.getenv("JOBAPP_APPLY_THRESHOLD", "80"))
    own_companies = user_dir / "companies.yaml"
    return Settings(
        user=user,
        user_dir=user_dir,
        profile_path=user_dir / "profile.yaml",
        # A user can have their own company list; otherwise the shared one is used.
        companies_path=own_companies if own_companies.exists() else _path("JOBAPP_COMPANIES", data_dir() / "companies.yaml"),
        db_path=user_dir / "jobapp.db",
        output_dir=user_dir / "output",
        scoring_model=os.getenv("JOBAPP_SCORING_MODEL", "claude-opus-5-5"),
        tailoring_model=os.getenv("JOBAPP_TAILORING_MODEL", "claude-sonnet-5-5"),
        scoring_effort=os.getenv("JOBAPP_SCORING_EFFORT", "medium"),
        tailoring_effort=os.getenv("JOBAPP_TAILORING_EFFORT", "medium"),
        apply_threshold=apply_threshold,
        tailor_threshold=int(os.getenv("JOBAPP_TAILOR_THRESHOLD", str(apply_threshold))),
        preferred_rank_bonus=int(os.getenv("JOBAPP_PREFERRED_RANK_BONUS", os.getenv("JOBAPP_CYBER_RANK_BONUS", "5"))),
        max_score_per_run=int(os.getenv("JOBAPP_MAX_SCORE_PER_RUN", "150")),
        max_tailor_per_run=int(os.getenv("JOBAPP_MAX_TAILOR_PER_RUN", "25")),
        llm_workers=int(os.getenv("JOBAPP_LLM_WORKERS", "4")),
        browser_channel=os.getenv("JOBAPP_BROWSER_CHANNEL") or None,
    )


def clear_settings_cache() -> None:
    _settings_for.cache_clear()
