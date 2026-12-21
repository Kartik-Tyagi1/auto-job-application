"""Resume and cover letter tailoring with the writing model (Sonnet by default).

The writer never sees the raw job posting. It gets the scorer's requirements brief and
your facts bank, which keeps it focused on what the job actually asks for.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from .config import get_settings
from .llm import structured_call
from .profile import Profile, SkillGroup
from .scoring import FitAssessment


class TailoredBullet(BaseModel):
    text: str
    source_fact_ids: list[str] = Field(description="Ids of the facts-bank bullets this is based on.")
    added_terms: list[str] = Field(
        description="Job keywords you worked in that are NOT literally in the source bullets. Empty if none."
    )


class TailoredRole(BaseModel):
    role_id: str
    bullets: list[TailoredBullet]


class TailoredProject(BaseModel):
    project_id: str
    bullets: list[TailoredBullet]


class CoverLetter(BaseModel):
    greeting: str
    paragraphs: list[str]
    sign_off: str


class TailoredApplication(BaseModel):
    headline: str
    summary: str
    skills: list[SkillGroup]
    experience: list[TailoredRole]
    projects: list[TailoredProject]
    cover_letter: CoverLetter
    notes_for_candidate: list[str] = Field(
        description="Anything the candidate should double-check or could strengthen before sending."
    )


SYSTEM_PROMPT = """You are an expert resume writer. You tailor one candidate's resume and write a cover letter for a specific job, working from a recruiter's requirements brief and the candidate's facts bank.

How to tailor:
- Start from the resume track named in the brief (its headline, summary and skills), then adapt. Prefer bullets tagged for that track (untagged bullets suit every track).
- Choose and order the facts-bank bullets that best prove the must-have requirements. Rephrase them to mirror the posting's language and keywords. Every bullet must cite the fact ids it is based on.
- Include every role in the facts bank, in the same order. The current role gets 3-5 bullets, earlier roles 2-3. Include the 2-3 most relevant projects with 1-3 bullets each. The whole resume must fit on two pages.
- You may work in job keywords for tools, practices or concepts that are a reasonable extension of what the candidate has demonstrably done (for example "least privilege" for someone who built RBAC). List every such term in that bullet's added_terms so the candidate can verify it. You may likewise add a few skills the posting asks for that the facts clearly support.
- Never invent employers, job titles, dates, degrees, certifications, clearances, metrics or numbers, team sizes, or project names. Numbers must come from the cited facts unchanged.
- Write plainly. No buzzword soup, no "spearheaded", no first person in bullets.

Cover letter:
- 3-4 short paragraphs, under 300 words, addressed to the hiring team (no invented names).
- Open with the specific role and one concrete reason this candidate fits it. Use 2-3 specific accomplishments from the facts bank that map to the job's priorities. Mention education or ongoing study where it helps. Close briefly.
- Sound like a capable engineer writing plainly, not a template. Use the candidate's cover letter notes for tone and motivation if provided.
- sign_off is the closing line only, such as "Sincerely,"; the name is added automatically.

The candidate's facts bank follows."""


def build_prompt(job: dict[str, Any], assessment: FitAssessment) -> str:
    brief = assessment.model_dump_json(
        indent=2,
        include={"track", "summary", "angle", "matched_strengths", "gaps", "requirements", "keywords", "seniority_fit"},
    )
    return (
        f"Tailor the resume and write the cover letter for {job['title']} at {job['company']}.\n\n"
        f"<requirements_brief>\n{brief}\n</requirements_brief>"
    )


NUMBER_RE = re.compile(r"\d[\d,.]*\s*(?:%|\+|k|m|x)?", re.IGNORECASE)


def _numbers(text: str) -> set[str]:
    return {re.sub(r"[\s,]", "", m.group()).rstrip(".").lower() for m in NUMBER_RE.finditer(text)}


def review(tailored: TailoredApplication, profile: Profile) -> tuple[TailoredApplication, list[dict[str, str]]]:
    """Check the draft against the facts bank and repair what can be repaired.

    Returns the cleaned draft and review flags for anything you should eyeball.
    Added keywords are allowed but flagged; unknown roles and invented numbers are flagged loudly.
    """
    facts = profile.fact_index()
    flags: list[dict[str, str]] = []

    roles_by_id = {r.role_id: r for r in tailored.experience}
    for role_id in roles_by_id.keys() - {r.id for r in profile.experience}:
        flags.append({"level": "warn", "message": f"Dropped an unknown role '{role_id}'."})
    ordered_roles = []
    for role in profile.experience:
        tailored_role = roles_by_id.get(role.id)
        if tailored_role is None or not tailored_role.bullets:
            flags.append({"level": "info", "message": f"{role.company} had no bullets; used your original ones."})
            tailored_role = TailoredRole(
                role_id=role.id,
                bullets=[TailoredBullet(text=f.text, source_fact_ids=[f.id], added_terms=[]) for f in role.bullets[:3]],
            )
        ordered_roles.append(tailored_role)
    tailored.experience = ordered_roles

    project_ids = {p.id for p in profile.projects}
    kept_projects = []
    for project in tailored.projects:
        if project.project_id not in project_ids:
            flags.append({"level": "warn", "message": f"Dropped an unknown project '{project.project_id}'."})
            continue
        kept_projects.append(project)
    tailored.projects = kept_projects

    all_bullets = [b for r in tailored.experience for b in r.bullets] + [b for p in tailored.projects for b in p.bullets]
    for bullet in all_bullets:
        unknown = [fid for fid in bullet.source_fact_ids if fid not in facts]
        if unknown or not bullet.source_fact_ids:
            flags.append({"level": "warn", "message": f"Bullet isn't tied to a known fact: \"{bullet.text[:90]}\""})
        source_numbers = set().union(*(_numbers(facts[f]) for f in bullet.source_fact_ids if f in facts)) if bullet.source_fact_ids else set()
        new_numbers = _numbers(bullet.text) - source_numbers
        if new_numbers:
            flags.append({
                "level": "warn",
                "message": f"Number(s) {', '.join(sorted(new_numbers))} not in your original bullet: \"{bullet.text[:90]}\"",
            })
        if bullet.added_terms:
            flags.append({
                "level": "info",
                "message": f"Added keyword(s) {', '.join(bullet.added_terms)}. Make sure you can speak to them.",
            })

    known_skills = profile.all_skills()
    added_skills = [item for group in tailored.skills for item in group.items if item.strip().lower() not in known_skills]
    if added_skills:
        flags.append({"level": "info", "message": f"Skills not on your base resumes: {', '.join(added_skills)}."})

    return tailored, flags


def tailor_job(job: dict[str, Any], assessment: FitAssessment, profile: Profile) -> tuple[TailoredApplication, list[dict[str, str]], dict[str, int]]:
    settings = get_settings()
    draft, usage = structured_call(
        model=settings.tailoring_model,
        system=SYSTEM_PROMPT,
        cached_context=f"<facts_bank>\n{profile.to_prompt_yaml()}\n</facts_bank>",
        prompt=build_prompt(job, assessment),
        output_type=TailoredApplication,
        effort=settings.tailoring_effort,
    )
    cleaned, flags = review(draft, profile)
    return cleaned, flags, usage
