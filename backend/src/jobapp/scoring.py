"""Fit scoring with the judgment model (Opus by default).

The scorer reads one job description against your profile and returns a fit score plus
a structured requirements brief. That brief is what the tailoring model works from.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .config import get_settings
from .llm import structured_call
from .profile import Profile


class Requirement(BaseModel):
    requirement: str = Field(description="One requirement or responsibility from the posting, paraphrased briefly.")
    importance: Literal["must_have", "nice_to_have"]
    coverage: Literal["strong", "partial", "none"] = Field(
        description="How well the candidate's real experience covers it."
    )
    evidence: str = Field(
        description="Fact ids (e.g. 'anc-1') or profile items that show this, or a short note on why it's missing."
    )


class FitAssessment(BaseModel):
    score: int = Field(description="0-100. 80+ means a strong application is realistic.")
    track: str = Field(description="Name of the candidate's resume track (a key under `tracks`) that fits this role best.")
    recommendation: Literal["apply", "maybe", "skip"]
    location_ok: bool = Field(description="False if the role breaks the candidate's location rules.")
    location_note: str
    seniority_fit: Literal["under_qualified", "good", "over_qualified"]
    dealbreakers: list[str] = Field(description="Hard blockers, e.g. clearance or license required, wrong country, far more years required.")
    summary: str = Field(description="2-3 sentences: why this score, in plain English.")
    matched_strengths: list[str]
    gaps: list[str]
    requirements: list[Requirement]
    keywords: list[str] = Field(description="Exact terms from the posting an ATS would look for.")
    angle: str = Field(description="One sentence on how to position the candidate for this role.")


SYSTEM_PROMPT = """You are an experienced recruiter. You assess how well one candidate fits one job posting. Be calibrated and honest: the candidate uses your score to decide where to spend effort, so inflated scores waste their time and deflated scores hide good opportunities.

Scoring guide:
- 90-100: meets essentially every must-have, seniority matches, strong domain overlap.
- 80-89: meets most must-haves; the gaps are learnable or adjacent to what they've done. Worth applying.
- 65-79: plausible stretch; several real gaps.
- below 65: poor fit or blocked by a dealbreaker.
A dealbreaker (a clearance or license they don't hold, a location that breaks their rules, a non-US role, far more years than they have) caps the score at 40.

Apply the candidate's own location rules and preferences from the `search` section of their profile. If they prefer one track, keep scoring on the merits (don't inflate those roles), but mention it in the summary when relevant. Set `track` to the name of the candidate's resume track (a key under `tracks`) whose framing fits the job best; each track's `description` says what it's for.

The candidate's profile follows. Each resume bullet has an id; cite those ids as evidence."""


def build_prompt(job: dict[str, Any]) -> str:
    return (
        "Assess this job posting.\n\n"
        f"<company>{job['company']}</company>\n"
        f"<title>{job['title']}</title>\n"
        f"<location>{job.get('location') or 'not listed'}</location>\n"
        f"<job_description>\n{job.get('description') or '(no description)'}\n</job_description>"
    )


def score_job(job: dict[str, Any], profile: Profile) -> tuple[FitAssessment, dict[str, int]]:
    settings = get_settings()
    assessment, usage = structured_call(
        model=settings.scoring_model,
        system=SYSTEM_PROMPT,
        cached_context=f"<candidate_profile>\n{profile.to_prompt_yaml()}\n</candidate_profile>",
        prompt=build_prompt(job),
        output_type=FitAssessment,
        effort=settings.scoring_effort,
    )
    assessment.score = max(0, min(100, assessment.score))
    if assessment.track not in profile.tracks:
        assessment.track = profile.default_track()
    return assessment, usage


def rank_value(score: int | None, track: str | None, preferred_track: str | None) -> int:
    """Sort key: your preferred track nudges ranking without changing the score."""
    if score is None:
        return -1
    bonus = get_settings().preferred_rank_bonus if preferred_track and track == preferred_track else 0
    return score + bonus
