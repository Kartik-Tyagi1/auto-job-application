"""Your candidate profile: the "facts bank" every tailored resume is built from.

The real profile lives in data/profile.yaml, which is gitignored. See
data/profile.example.yaml for the format.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from .config import get_settings

Track = Literal["cybersecurity", "software_engineering"]
TRACKS: tuple[Track, ...] = ("cybersecurity", "software_engineering")


class Contact(BaseModel):
    name: str
    email: str
    phone: str = ""
    location: str = ""
    links: list[str] = Field(default_factory=list)


class Fact(BaseModel):
    """One resume bullet you have actually written, tagged with the tracks it suits."""

    id: str
    text: str
    tracks: list[Track] = Field(default_factory=lambda: list(TRACKS))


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
    context: str = ""
    tracks: list[Track] = Field(default_factory=lambda: list(TRACKS))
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
    headline: str
    summary: str
    skills: list[SkillGroup]


class SearchPreferences(BaseModel):
    title_include: list[str]
    title_exclude: list[str] = Field(default_factory=list)
    location_terms: list[str]
    allow_remote_us: bool = True
    exclude_companies: list[str] = Field(default_factory=list)
    preferred_track: Track = "cybersecurity"
    notes: str = ""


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
        """Profile as YAML for prompts, without the search settings or contact details."""
        data = self.model_dump(exclude={"search": True, "contact": {"email", "phone"}})
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000)


def load_profile(path: Path | None = None) -> Profile:
    path = path or get_settings().profile_path
    if not path.exists():
        raise FileNotFoundError(
            f"No profile at {path}. Copy data/profile.example.yaml to data/profile.yaml and fill it in."
        )
    return Profile.model_validate(yaml.safe_load(path.read_text()))


@lru_cache
def cached_profile() -> Profile:
    return load_profile()
