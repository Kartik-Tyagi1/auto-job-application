"""A user's candidate profile: the "facts bank" every tailored resume is built from.

Each user's profile lives in data/users/<id>/profile.yaml (gitignored). See
data/profile.example.yaml for the format.

A profile has one or more *tracks*: named versions of the resume (for example
"cybersecurity" and "software_engineering", or "marketing" and "product"). Each track has
its own headline, summary and skills; bullets can be tagged with the tracks they suit.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from .config import get_settings

Track = str


class Contact(BaseModel):
    name: str
    email: str
    phone: str = ""
    location: str = ""
    links: list[str] = Field(default_factory=list)


class Fact(BaseModel):
    """One resume bullet you have actually written. Empty `tracks` means it suits every track."""

    id: str
    text: str
    tracks: list[Track] = Field(default_factory=list)


class Role(BaseModel):
    id: str
    company: str
    title: str
    dates: str
    subtitle: str = ""
    bullets: list[Fact]


class Project(BaseModel):
    id: str
    name: str
    kind: Literal["academic", "independent", ""] = Field(
        default="", description="'academic' for school/coursework projects, 'independent' for personal projects."
    )
    context: str = ""
    tracks: list[Track] = Field(default_factory=list)
    bullets: list[Fact]


class SkillGroup(BaseModel):
    label: str
    items: list[str]


class Education(BaseModel):
    school: str
    degree: str
    dates: str
    details: list[str] = Field(default_factory=list)


class TrackVariant(BaseModel):
    label: str = ""                       # short display name, e.g. "Cyber"
    description: str = ""                 # what kinds of roles this resume is for
    headline: str
    summary: str
    skills: list[SkillGroup]
    skills_heading: str = "Skills"
    projects_heading: str = "Projects"   # used when projects aren't tagged academic/independent


class SearchPreferences(BaseModel):
    title_include: list[str]
    title_exclude: list[str] = Field(default_factory=list)
    location_terms: list[str]
    allow_remote_us: bool = True
    exclude_companies: list[str] = Field(default_factory=list)
    preferred_track: Track | None = None
    location_summary: str = Field(
        default="",
        description="Plain-English location rules for the scorer, e.g. 'Lives in NJ; on-site/hybrid in NY or NJ, or US remote'.",
    )
    notes: str = Field(default="", description="Anything else the scorer should know about what you want.")


class Profile(BaseModel):
    contact: Contact
    tracks: dict[Track, TrackVariant]
    experience: list[Role]
    projects: list[Project] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    work_authorization: str = ""
    cover_letter_notes: str = ""
    search: SearchPreferences

    @model_validator(mode="after")
    def _check(self) -> "Profile":
        if not self.tracks:
            raise ValueError("A profile needs at least one track under `tracks`.")
        if self.search.preferred_track and self.search.preferred_track not in self.tracks:
            raise ValueError(
                f"search.preferred_track '{self.search.preferred_track}' is not one of the tracks: {', '.join(self.tracks)}"
            )
        ids = [f.id for r in self.experience for f in r.bullets] + [f.id for p in self.projects for f in p.bullets]
        duplicates = {i for i in ids if ids.count(i) > 1}
        if duplicates:
            raise ValueError(f"Bullet ids must be unique; duplicated: {', '.join(sorted(duplicates))}")
        return self

    @property
    def track_names(self) -> list[str]:
        return list(self.tracks)

    def track_label(self, track: str) -> str:
        variant = self.tracks.get(track)
        return (variant.label if variant and variant.label else track.replace("_", " ").title())

    def default_track(self) -> str:
        return self.search.preferred_track or next(iter(self.tracks))

    def fact_index(self) -> dict[str, str]:
        facts: dict[str, str] = {}
        for role in self.experience:
            for fact in role.bullets:
                facts[fact.id] = fact.text
        for project in self.projects:
            for fact in project.bullets:
                facts[fact.id] = fact.text
        return facts

    def all_skills(self) -> set[str]:
        return {
            item.strip().lower()
            for variant in self.tracks.values()
            for group in variant.skills
            for item in group.items
        }

    def to_prompt_yaml(self) -> str:
        """Profile as YAML for prompts, without the keyword filters or contact details."""
        data = self.model_dump(
            exclude={
                "search": {"title_include", "title_exclude", "location_terms", "exclude_companies"},
                "contact": {"email", "phone"},
            }
        )
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000)


def parse_profile(text: str) -> Profile:
    return Profile.model_validate(yaml.safe_load(text))


def load_profile(path: Path | None = None) -> Profile:
    path = path or get_settings().profile_path
    if not path.exists():
        raise FileNotFoundError(
            f"No profile at {path}. Create one in the dashboard (Profile tab), or copy data/profile.example.yaml there."
        )
    return parse_profile(path.read_text())
