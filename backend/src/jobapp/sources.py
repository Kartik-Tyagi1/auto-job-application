"""Job collection from the public job-board APIs of Greenhouse, Lever and Ashby.

All three publish a company's open roles as JSON without authentication:
  Greenhouse  https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true
  Lever       https://api.lever.co/v0/postings/{slug}?mode=json
  Ashby       https://api.ashbyhq.com/posting-api/job-board/{slug}
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

import httpx
import yaml

from .config import get_settings

USER_AGENT = "jobapp/0.1 (personal job search tool)"


@dataclass
class Company:
    name: str
    ats: str
    slug: str
    category: str = ""
    tags: list[str] = field(default_factory=list)


def load_companies(path: Path | None = None) -> list[Company]:
    path = path or get_settings().companies_path
    data = yaml.safe_load(path.read_text()) or {}
    return [Company(**entry) for entry in data.get("companies", [])]


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "li":
            self.parts.append("\n- ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    # Greenhouse double-escapes its HTML ("&lt;p&gt;"), so unescape before parsing.
    unescaped = html.unescape(raw) if "&lt;" in raw else raw
    parser = _TextExtractor()
    parser.feed(unescaped)
    text = html.unescape("".join(parser.parts)).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def _iso_from_ms(value: Any) -> str | None:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat(timespec="seconds")
    return None


def _is_remote(*texts: str | None) -> bool:
    return any(t and "remote" in t.lower() for t in texts)


def parse_greenhouse(company: Company, payload: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = []
    for item in payload.get("jobs", []):
        location = (item.get("location") or {}).get("name") or ""
        offices = ", ".join(o.get("name", "") for o in item.get("offices") or [] if o.get("name"))
        if offices and offices not in location:
            location = f"{location} ({offices})" if location else offices
        jobs.append({
            "source_key": f"greenhouse:{company.slug}:{item['id']}",
            "company": company.name,
            "category": company.category,
            "ats": "greenhouse",
            "title": item.get("title", "").strip(),
            "location": location,
            "remote": _is_remote(location),
            "url": item.get("absolute_url"),
            "apply_url": item.get("absolute_url"),
            "description": html_to_text(item.get("content")),
            "posted_at": item.get("first_published") or item.get("updated_at"),
        })
    return jobs


def parse_lever(company: Company, payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
    jobs = []
    for item in payload:
        categories = item.get("categories") or {}
        locations = categories.get("allLocations") or [categories.get("location") or ""]
        location = "; ".join(loc for loc in locations if loc)
        workplace = item.get("workplaceType") or ""
        sections = [item.get("descriptionPlain") or html_to_text(item.get("description"))]
        for block in item.get("lists") or []:
            sections.append(f"{block.get('text', '')}\n{html_to_text(block.get('content'))}")
        sections.append(item.get("additionalPlain") or html_to_text(item.get("additional")))
        jobs.append({
            "source_key": f"lever:{company.slug}:{item['id']}",
            "company": company.name,
            "category": company.category,
            "ats": "lever",
            "title": (item.get("text") or "").strip(),
            "location": f"{location} [{workplace}]" if workplace and workplace != "unspecified" else location,
            "remote": workplace == "remote" or _is_remote(location),
            "url": item.get("hostedUrl"),
            "apply_url": item.get("applyUrl") or item.get("hostedUrl"),
            "description": "\n\n".join(s.strip() for s in sections if s and s.strip()),
            "posted_at": _iso_from_ms(item.get("createdAt")),
        })
    return jobs


def parse_ashby(company: Company, payload: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = []
    for item in payload.get("jobs", []):
        if item.get("isListed") is False:
            continue
        locations = [item.get("location") or ""]
        for secondary in item.get("secondaryLocations") or []:
            locations.append(secondary.get("location") or "")
        location = "; ".join(loc for loc in locations if loc)
        workplace = item.get("workplaceType") or ""
        # Ashby's isRemote is unreliable (it's set on some hybrid roles), so trust workplaceType first.
        remote = workplace.lower() == "remote" or (not workplace and bool(item.get("isRemote"))) or _is_remote(location)
        native_id = item.get("id") or item.get("jobUrl")
        jobs.append({
            "source_key": f"ashby:{company.slug}:{native_id}",
            "company": company.name,
            "category": company.category,
            "ats": "ashby",
            "title": (item.get("title") or "").strip(),
            "location": f"{location} [{workplace}]" if workplace else location,
            "remote": remote,
            "url": item.get("jobUrl"),
            "apply_url": item.get("applyUrl") or item.get("jobUrl"),
            "description": item.get("descriptionPlain") or html_to_text(item.get("descriptionHtml")),
            "posted_at": item.get("publishedAt"),
        })
    return jobs


ENDPOINTS: dict[str, tuple[str, Callable[[Company, Any], list[dict[str, Any]]]]] = {
    "greenhouse": ("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", parse_greenhouse),
    "lever": ("https://api.lever.co/v0/postings/{slug}?mode=json", parse_lever),
    "ashby": ("https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", parse_ashby),
}


class SourceError(Exception):
    pass


def fetch_company_jobs(company: Company, client: httpx.Client) -> list[dict[str, Any]]:
    if company.ats not in ENDPOINTS:
        raise SourceError(f"{company.name}: unsupported ATS '{company.ats}'")
    url_template, parser = ENDPOINTS[company.ats]
    url = url_template.format(slug=company.slug)
    response = client.get(url)
    if response.status_code == 404:
        raise SourceError(f"{company.name}: no {company.ats} board named '{company.slug}' (404)")
    response.raise_for_status()
    return parser(company, response.json())


def make_client() -> httpx.Client:
    return httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
