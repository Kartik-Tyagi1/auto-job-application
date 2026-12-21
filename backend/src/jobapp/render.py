"""Render tailored resumes and cover letters to HTML, then to PDF with headless Chromium."""

from __future__ import annotations

import base64
import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import get_settings
from .profile import Profile
from .tailoring import TailoredApplication

TEMPLATES = Path(__file__).parent / "templates"
_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))


@lru_cache
def _css() -> str:
    """Stylesheet with the bundled Carlito font (metric-compatible with Calibri) inlined."""
    faces = []
    for weight, filename in ((400, "Carlito-Regular.ttf"), (700, "Carlito-Bold.ttf")):
        data = base64.b64encode((TEMPLATES / "fonts" / filename).read_bytes()).decode()
        faces.append(
            f"@font-face {{ font-family: Carlito; font-weight: {weight}; "
            f"src: url(data:font/ttf;base64,{data}) format('truetype'); }}"
        )
    return "\n".join(faces) + "\n" + (TEMPLATES / "base.css").read_text()


def projects_heading(projects: list, fallback: str) -> str:
    """Name the section after the projects on this resume: academic, independent, or both."""
    kinds = {project.kind for project in projects}
    if kinds == {"academic", "independent"}:
        return "Independent & Academic Projects"
    if kinds == {"academic"}:
        return "Academic Projects"
    if kinds == {"independent"}:
        return "Independent Projects"
    return fallback


def resume_html(tailored: TailoredApplication, profile: Profile, track: str) -> str:
    roles = {r.id: r for r in profile.experience}
    projects = {p.id: p for p in profile.projects}
    variant = profile.tracks.get(track) or profile.tracks[profile.default_track()]
    included = [p for p in tailored.projects if p.project_id in projects]
    return _env.get_template("resume.html.j2").render(
        css=_css(),
        contact=profile.contact,
        resume=tailored,
        skills_heading=variant.skills_heading,
        projects_heading=projects_heading([projects[p.project_id] for p in included], variant.projects_heading),
        experience=[{"role": roles[r.role_id], "bullets": r.bullets} for r in tailored.experience if r.role_id in roles],
        projects=[{"project": projects[p.project_id], "bullets": p.bullets} for p in included],
        education=profile.education,
        certifications=profile.certifications,
    )


def cover_letter_html(tailored: TailoredApplication, profile: Profile, job: dict[str, Any]) -> str:
    return _env.get_template("cover_letter.html.j2").render(
        css=_css(),
        contact=profile.contact,
        letter=tailored.cover_letter,
        company=job["company"],
        title=job["title"],
        date=date.today().strftime("%B %-d, %Y"),
    )


def html_to_pdf(pages: list[tuple[str, Path]]) -> None:
    """Print each (html, output path) pair to PDF with one browser launch."""
    from playwright.sync_api import sync_playwright

    channel = get_settings().browser_channel
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel=channel) if channel else p.chromium.launch()
        except Exception:
            # Fall back to an installed Google Chrome if Playwright's Chromium isn't downloaded.
            browser = p.chromium.launch(channel="chrome")
        try:
            page = browser.new_page()
            for html, out in pages:
                out.parent.mkdir(parents=True, exist_ok=True)
                page.set_content(html, wait_until="load")
                page.pdf(path=str(out), format="Letter", print_background=True, prefer_css_page_size=True)
        finally:
            browser.close()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def output_paths(job: dict[str, Any], profile: Profile) -> tuple[Path, Path]:
    folder = get_settings().output_dir / f"{job['id']:05d}-{_slug(job['company'])}-{_slug(job['title'])}"
    name = profile.contact.name.replace(" ", "_")
    company = re.sub(r"[^A-Za-z0-9]+", "", job["company"])
    return folder / f"{name}_Resume_{company}.pdf", folder / f"{name}_Cover_Letter_{company}.pdf"


def render_application(job: dict[str, Any], tailored: TailoredApplication, profile: Profile, track: str) -> tuple[Path, Path]:
    resume_pdf, cover_pdf = output_paths(job, profile)
    html_to_pdf([
        (resume_html(tailored, profile, track), resume_pdf),
        (cover_letter_html(tailored, profile, job), cover_pdf),
    ])
    return resume_pdf, cover_pdf
