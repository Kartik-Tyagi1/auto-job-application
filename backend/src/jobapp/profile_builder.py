"""Draft a profile (facts bank + search preferences) from one or more resume PDFs.

The draft is a starting point: the user reviews and edits the YAML in the dashboard.
"""

from __future__ import annotations

import base64
import re

import yaml
from pydantic import BaseModel, Field

from .config import get_settings
from .llm import structured_call
from .profile import Contact, Education, Profile, Project, Role, SearchPreferences, SkillGroup, TrackVariant


class DraftTrack(BaseModel):
    name: str = Field(description="snake_case id, e.g. 'cybersecurity' or 'product_marketing'.")
    label: str = Field(description="Short display name, e.g. 'Cyber'.")
    description: str = Field(description="What kinds of roles this version of the resume targets.")
    headline: str
    summary: str
    skills: list[SkillGroup]
    skills_heading: str = Field(description="Plain section heading, e.g. 'Skills' or 'Technical Skills'.")
    projects_heading: str = Field(description="Plain section heading, e.g. 'Projects'.")


class DraftProfile(BaseModel):
    contact: Contact
    tracks: list[DraftTrack]
    experience: list[Role]
    projects: list[Project]
    education: list[Education]
    certifications: list[str]
    cover_letter_notes: str
    search: SearchPreferences


SYSTEM_PROMPT = """You turn a person's resume(s) into a structured profile for a job-search tool. The tool later tailors resumes by selecting and rewording the bullets you record here, so accuracy matters more than polish.

Rules:
- Copy every resume bullet verbatim into `experience` / `projects`. Never invent, merge or improve bullets. If several resumes phrase the same achievement differently, keep each phrasing as its own bullet and tag it with the track(s) of the resume it came from.
- Give each bullet a short unique id like "acme-1"; give each role and project a short unique id.
- Create one track per resume (or per distinct career direction). Use each resume's own headline, summary and skills. If there is only one resume, create one track.
- Set each project's `kind`: "academic" for school or coursework projects, "independent" for personal or side projects. The resume's project heading is chosen from these.
- Section headings (skills_heading, projects_heading) must be short and plain, like "Skills", "Technical Skills" or "Projects". Never use filler like "Selected ... Projects".
- Leave a bullet's `tracks` empty when it appears on every resume.
- `search`: derive job-board keyword filters from the person's target roles and location.
  - title_include: 15-35 lowercase words or phrases that appear in titles of jobs they'd want (include common synonyms).
  - title_exclude: lowercase terms for clearly wrong titles (internships, roles far too senior or junior, unrelated functions).
  - location_terms: lowercase city, state and region names and abbreviations that should count as local.
  - location_summary: one sentence of location rules for a recruiter.
  - exclude_companies: their current and past employers.
  - preferred_track: the track they most want, or null.
- cover_letter_notes: 1-3 sentences on motivation and direction, only from what the resume or the person's notes say."""


def _to_profile(draft: DraftProfile) -> Profile:
    tracks: dict[str, TrackVariant] = {}
    for track in draft.tracks:
        name = re.sub(r"[^a-z0-9_]+", "_", track.name.lower()).strip("_") or "general"
        tracks[name] = TrackVariant(**track.model_dump(exclude={"name"}))
    valid = set(tracks)
    for item in [*draft.experience, *draft.projects]:
        for fact in item.bullets:
            fact.tracks = [t for t in fact.tracks if t in valid]
    for project in draft.projects:
        project.tracks = [t for t in project.tracks if t in valid]
    if draft.search.preferred_track not in valid:
        draft.search.preferred_track = None
    return Profile(
        contact=draft.contact, tracks=tracks, experience=draft.experience, projects=draft.projects,
        education=draft.education, certifications=draft.certifications,
        cover_letter_notes=draft.cover_letter_notes, search=draft.search,
    )


def profile_to_yaml(profile: Profile) -> str:
    header = (
        "# Drafted from your resume. Review everything, especially the `search` section,\n"
        "# which decides which jobs are collected. Bullets are copied from your resume:\n"
        "# the tailoring step can only reword and select these, so add any that are missing.\n\n"
    )
    body = yaml.safe_dump(profile.model_dump(), sort_keys=False, allow_unicode=True, width=120)
    return header + body


def build_profile(pdfs: list[tuple[str, bytes]], notes: str = "") -> tuple[str, dict[str, int]]:
    """Return (profile YAML, token usage) drafted from resume PDFs. `notes` are the person's
    own words about target roles, locations and preferences."""
    content: list[dict] = []
    for filename, data in pdfs:
        content.append({
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(data).decode()},
            "title": filename,
        })
    content.append({
        "type": "text",
        "text": "Build the profile from these resume(s).\n\n"
                f"<what_they_are_looking_for>\n{notes.strip() or '(not given; infer from the resumes)'}\n</what_they_are_looking_for>",
    })
    settings = get_settings()
    draft, usage = structured_call(
        model=settings.scoring_model,
        system=SYSTEM_PROMPT,
        cached_context="",
        prompt=content,
        output_type=DraftProfile,
        effort="medium",
        max_tokens=16000,
    )
    return profile_to_yaml(_to_profile(draft)), usage
