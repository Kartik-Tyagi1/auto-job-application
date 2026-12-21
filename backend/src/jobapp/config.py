"""Settings, loaded from the repo-root .env file and environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")


def _path(name: str, default: Path) -> Path:
    value = os.getenv(name)
    if not value:
        return default
    path = Path(value).expanduser()
    return path if path.is_absolute() else REPO_ROOT / path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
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
    cyber_rank_bonus: int
    max_score_per_run: int
    max_tailor_per_run: int
    llm_workers: int
    browser_channel: str | None

    @property
    def has_api_key(self) -> bool:
        return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


@lru_cache
def get_settings() -> Settings:
    data_dir = _path("JOBAPP_DATA_DIR", REPO_ROOT / "data")
    apply_threshold = int(os.getenv("JOBAPP_APPLY_THRESHOLD", "80"))
    return Settings(
        data_dir=data_dir,
        profile_path=_path("JOBAPP_PROFILE", data_dir / "profile.yaml"),
        companies_path=_path("JOBAPP_COMPANIES", data_dir / "companies.yaml"),
        db_path=_path("JOBAPP_DB", data_dir / "jobapp.db"),
        output_dir=_path("JOBAPP_OUTPUT_DIR", data_dir / "output"),
        scoring_model=os.getenv("JOBAPP_SCORING_MODEL", "claude-opus-5-5"),
        tailoring_model=os.getenv("JOBAPP_TAILORING_MODEL", "claude-sonnet-5-5"),
        scoring_effort=os.getenv("JOBAPP_SCORING_EFFORT", "medium"),
        tailoring_effort=os.getenv("JOBAPP_TAILORING_EFFORT", "medium"),
        apply_threshold=apply_threshold,
        tailor_threshold=int(os.getenv("JOBAPP_TAILOR_THRESHOLD", str(apply_threshold))),
        cyber_rank_bonus=int(os.getenv("JOBAPP_CYBER_RANK_BONUS", "5")),
        max_score_per_run=int(os.getenv("JOBAPP_MAX_SCORE_PER_RUN", "150")),
        max_tailor_per_run=int(os.getenv("JOBAPP_MAX_TAILOR_PER_RUN", "25")),
        llm_workers=int(os.getenv("JOBAPP_LLM_WORKERS", "4")),
        browser_channel=os.getenv("JOBAPP_BROWSER_CHANNEL") or None,
    )
