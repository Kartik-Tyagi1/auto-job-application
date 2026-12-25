"""Read one job posting from a link you paste in.

Greenhouse, Lever and Ashby links use the same public APIs as collection, so the job gets the
same source_key and isn't added twice. Any other page is read once, from its schema.org
JobPosting data or LinkedIn's public (signed-out) job page. When a page can't be read, callers
ask for the details to be pasted in instead.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
from html.parser import HTMLParser
from typing import Any, Iterator
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from .sources import (
    Company, SourceError, _is_remote, fetch_company_jobs, html_to_text, load_companies, make_client, parse_greenhouse,
    parse_lever,
)

TRACKING = re.compile(r"^(utm_.*|trk|trackingId|refId|gclid|fbclid|gh_src|lever-source.*)$", re.I)
ATS_LINKS = {
    "greenhouse": re.compile(r"^(?:job-boards|boards)\.greenhouse\.io/(?P<slug>[^/]+)/jobs/(?P<id>\d+)", re.I),
    "lever": re.compile(r"^jobs\.lever\.co/(?P<slug>[^/]+)/(?P<id>[0-9a-f-]{36})", re.I),
    "ashby": re.compile(r"^jobs\.ashbyhq\.com/(?P<slug>[^/]+)/(?P<id>[0-9a-f-]{36})", re.I),
}


def _is_linkedin(host: str) -> bool:
    return host == "linkedin.com" or host.endswith(".linkedin.com")


def normalize_url(url: str) -> str:
    """Tidy a pasted link: add https, drop tracking parameters, and find the job in LinkedIn links."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        host = ""
    if not host or parts.scheme not in ("http", "https"):
        raise SourceError("That doesn't look like a web link.")
    if _is_linkedin(host):
        # /jobs/view/123, /jobs/view/some-title-at-company-123, or a search page with ?currentJobId=123
        match = re.search(r"/jobs/view/(?:[^/]*-)?(\d+)/?$", parts.path)
        job_id = match.group(1) if match else parse_qs(parts.query).get("currentJobId", [""])[0]
        if job_id.isdigit():
            return f"https://www.linkedin.com/jobs/view/{job_id}"
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING.match(k)])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def source_for(url: str) -> tuple[str, str]:
    """(ats, source_key) for a normalized link that isn't on a supported job board."""
    parts = urlsplit(url)
    if _is_linkedin(parts.hostname or "") and (match := re.fullmatch(r"/jobs/view/(\d+)", parts.path)):
        return "linkedin", f"linkedin:{match.group(1)}"
    return "link", f"link:{hashlib.sha256(url.encode()).hexdigest()[:20]}"


def _public_hosts_only(request: httpx.Request) -> None:
    """Refuse links (and redirects) into this machine or its private network."""
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(request.url.host, None)}
    except OSError as exc:
        raise SourceError(f"Couldn't find the site {request.url.host}.") from exc
    if not all(ipaddress.ip_address(address.split("%")[0]).is_global for address in addresses):
        raise SourceError("That link points to a private address.")


def _from_job_board(url: str, client: httpx.Client) -> dict[str, Any] | None:
    """The posting from a Greenhouse, Lever or Ashby API, or None if the link isn't one of theirs."""
    parts = urlsplit(url)
    for ats, pattern in ATS_LINKS.items():
        match = pattern.match(f"{parts.netloc}{parts.path}")
        if not match:
            continue
        slug, native_id = match["slug"], match["id"]
        known = next((c for c in load_companies() if c.ats == ats and c.slug.lower() == slug.lower()), None)
        company = known or Company(name=slug.replace("-", " ").title(), ats=ats, slug=slug)
        if ats == "ashby":  # no single-posting endpoint
            jobs = fetch_company_jobs(company, client)
        else:
            api = {
                "greenhouse": f"https://boards-api.greenhouse.io/v1/boards/{company.slug}/jobs/{native_id}",
                "lever": f"https://api.lever.co/v0/postings/{company.slug}/{native_id}",
            }[ats]
            response = client.get(api)
            if response.status_code == 404:
                return None
            response.raise_for_status()
            item = response.json()
            if ats == "greenhouse":
                if not known and item.get("company_name"):
                    company.name = item["company_name"]
                jobs = parse_greenhouse(company, {"jobs": [item]})
            else:
                jobs = parse_lever(company, [item])
        return next((j for j in jobs if j["source_key"].lower().endswith(f":{native_id.lower()}")), None)
    return None


class _Grab(HTMLParser):
    """Collects the inner HTML of the first element matching each wanted class, and all ld+json scripts."""

    def __init__(self, classes: tuple[str, ...] = ()) -> None:
        super().__init__(convert_charrefs=False)
        self.wanted = set(classes)
        self.found: dict[str, str] = {}
        self.ld_json: list[str] = []
        self._name: str | None = None
        self._tag, self._depth, self._parts = "", 0, []
        self._in_ld = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "script" and (values.get("type") or "").lower().startswith("application/ld+json"):
            self._in_ld = True
            self.ld_json.append("")
        if self._name:
            self._parts.append(self.get_starttag_text() or "")
            self._depth += tag == self._tag
            return
        for name in (values.get("class") or "").split():
            if name in self.wanted and name not in self.found:
                self._name, self._tag, self._depth, self._parts = name, tag, 1, []
                return

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_ld = False
        if not self._name:
            return
        self._depth -= tag == self._tag
        if self._depth == 0:
            self.found[self._name] = "".join(self._parts)
            self._name = None
        else:
            self._parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._in_ld:
            self.ld_json[-1] += data
        elif self._name:
            self._parts.append(data)

    def handle_entityref(self, name: str) -> None:
        self.handle_data(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.handle_data(f"&#{name};")


def _walk(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from _walk(child)


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value] if value else []


def _name(value: Any) -> str:
    value = value.get("name") if isinstance(value, dict) else value
    return html_to_text(value) if isinstance(value, str) else ""


def _from_json_ld(scripts: list[str]) -> dict[str, Any] | None:
    for script in scripts:
        try:
            data = json.loads(script, strict=False)
        except ValueError:
            continue
        for node in _walk(data):
            if "JobPosting" not in _as_list(node.get("@type")):
                continue
            places = []
            for place in _as_list(node.get("jobLocation")):
                address = place.get("address") if isinstance(place, dict) else place
                if isinstance(address, dict):
                    keys = ("addressLocality", "addressRegion", "addressCountry")
                    address = ", ".join(filter(None, (_name(address.get(k)) for k in keys)))
                if isinstance(address, str) and address:
                    places.append(address)
            remote = "TELECOMMUTE" in _as_list(node.get("jobLocationType"))
            if remote:
                places.append("Remote")
            description = node.get("description")
            return {
                "title": _name(node.get("title")),
                "company": _name(node.get("hiringOrganization")),
                "location": "; ".join(dict.fromkeys(places)),
                "remote": remote,
                "description": html_to_text(description) if isinstance(description, str) else "",
                "posted_at": node.get("datePosted") if isinstance(node.get("datePosted"), str) else None,
            }
    return None


LINKEDIN_CLASSES = {
    "title": "topcard__title",
    "company": "topcard__org-name-link",
    "location": "topcard__flavor--bullet",
    "description": "show-more-less-html__markup",
}


def parse_page(page: str, linkedin: bool = False) -> dict[str, Any] | None:
    """Title, company, location and description from a posting's HTML, or None if any key part is missing."""
    grab = _Grab(tuple(LINKEDIN_CLASSES.values()) if linkedin else ())
    grab.feed(page)
    job = _from_json_ld(grab.ld_json)
    if not job and linkedin:
        job = {key: html_to_text(grab.found.get(name)) for key, name in LINKEDIN_CLASSES.items()}
        job["remote"] = _is_remote(job["location"], job["title"])
    return job if job and job["title"] and job["company"] and job["description"] else None


def fetch_job(url: str, client: httpx.Client | None = None) -> dict[str, Any]:
    """Read the posting at a normalized link. Raises SourceError when it can't be read."""
    if client is None:
        with make_client() as client:
            client.event_hooks["request"].append(_public_hosts_only)
            return fetch_job(url, client)
    host = urlsplit(url).hostname or ""
    try:
        if job := _from_job_board(url, client):
            return job
        response = client.get(url, headers={"Accept": "text/html"})
    except httpx.HTTPError as exc:
        raise SourceError(f"Couldn't open {host}.") from exc
    if response.status_code in (404, 410):
        raise SourceError("That posting wasn't found. It may have been taken down.")
    if response.is_error:
        raise SourceError(f"{host} wouldn't let the app read that page (HTTP {response.status_code}).")
    job = parse_page(response.text, _is_linkedin(host))
    if not job:
        raise SourceError(f"Couldn't find the job details on that {host} page.")
    ats, source_key = source_for(url)
    return {**job, "ats": ats, "source_key": source_key, "url": url, "apply_url": url}
