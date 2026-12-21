"""Fit scoring with the judgment model (Opus by default).

The scorer reads one job description against your profile and returns a fit score plus
a structured requirements brief. That brief is what the tailoring model works from.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .config import get_settings
from .llm import structured_call
from .profile import Profile, Track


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
    track: Track = Field(description="Which base resume fits this role better.")
    recommendation: Literal["apply", "maybe", "skip"]
    location_ok: bool = Field(description="False if the role needs relocation outside NY/NJ or is non-US.")
    location_note: str
    seniority_fit: Literal["under_qualified", "good", "over_qualified"]
    dealbreakers: list[str] = Field(description="Hard blockers, e.g. clearance required, wrong country, 10+ yrs required.")
    summary: str = Field(description="2-3 sentences: why this score, in plain English.")
    matched_strengths: list[str]
    gaps: list[str]
    requirements: list[Requirement]
    keywords: list[str] = Field(description="Exact terms from the posting an ATS would look for.")
    angle: str = Field(description="One sentence on how to position the candidate for this role.")


SYSTEM_PROMPT = """You are an experienced technical recruiter who specializes in cybersecurity and software engineering roles in the New York / New Jersey market.

You assess how well one candidate fits one job posting. Be calibrated and honest: the candidate uses your score to decide where to spend effort, so inflated scores waste their time and deflated scores hide good opportunities.

Scoring guide:
- 90-100: meets essentially every must-have, seniority matches, strong domain overlap.
- 80-89: meets most must-haves; the gaps are learnable or adjacent to what they've done. Worth applying.
- 65-79: plausible stretch; several real gaps.
- below 65: poor fit or blocked by a dealbreaker.
A dealbreaker (security clearance they don't hold, relocation outside NY/NJ, non-US role, far more years than they have) caps the score at 40.

Location rules: the candidate lives in the NY/NJ area. On-site or hybrid roles in NY or NJ are fine. Remote roles are fine only if open to someone living in NY/NJ (US-wide remote is fine; "remote, must be based in California" is not).

The candidate prefers cybersecurity roles (they are completing an M.S. in Cybersecurity at NYU) but software engineering roles are also welcome. Score fit on the merits; do not inflate cybersecurity roles. Pick the track whose base resume fits the job better. Security-flavored software roles (auth, platform security, fraud/risk, infra security) usually fit the cybersecurity track.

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
    return assessment, usage


def rank_value(score: int | None, track: str | None) -> int:
    """Sort key: your preference for cybersecurity nudges ranking without changing the score."""
    if score is None:
        return -1
    bonus = get_settings().cyber_rank_bonus if track == "cybersecurity" else 0
    return score + bonus
