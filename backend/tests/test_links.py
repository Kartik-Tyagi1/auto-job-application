import json
import sqlite3

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from jobapp import api, db, links
from jobapp.llm import LLMError
from jobapp.sources import SourceError

LINKEDIN_PAGE = """<html><h1 class="top-card topcard__title">Security Engineer &amp; Builder</h1>
<a class="topcard__org-name-link x" href="#"> Acme </a><span class="topcard__flavor topcard__flavor--bullet"> New York, NY </span>
<div class="show-more-less-html__markup clamp"><div>About<br>us</div><ul><li>Python</li></ul></div><div>Similar jobs</div></html>"""


@pytest.fixture
def client(temp_db, monkeypatch):
    monkeypatch.setattr(links, "_public_hosts_only", lambda request: None)
    return TestClient(api.app, headers={"X-Jobapp-User": temp_db.user})


@pytest.mark.parametrize("url", [
    "https://www.linkedin.com/jobs/view/123/?trk=abc&refId=x",
    "linkedin.com/jobs/view/security-engineer-at-acme-123",
    "https://www.linkedin.com/jobs/search/?currentJobId=123&keywords=security",
])
def test_linkedin_links_all_point_to_the_same_job(url):
    normalized = links.normalize_url(url)
    assert normalized == "https://www.linkedin.com/jobs/view/123"
    assert links.source_for(normalized) == ("linkedin", "linkedin:123")


def test_normalize_drops_tracking_but_keeps_job_ids():
    assert links.normalize_url("https://x.com/jobs?gh_jid=5&utm_source=li#apply") == "https://x.com/jobs?gh_jid=5"
    for bad in ("", "ftp://x.com/a", "https://"):
        with pytest.raises(SourceError):
            links.normalize_url(bad)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/x", "http://192.168.1.1/", "http://100.100.1.1/", "http://[::1]/"])
def test_private_addresses_are_refused(url):
    with pytest.raises(SourceError, match="private"):
        links.fetch_job(url)


def test_parse_linkedin_page():
    job = links.parse_page(LINKEDIN_PAGE, linkedin=True)
    assert (job["title"], job["company"], job["location"]) == ("Security Engineer & Builder", "Acme", "New York, NY")
    assert "- Python" in job["description"] and "Similar jobs" not in job["description"]


def test_parse_json_ld():
    data = {"@graph": [{"@type": "JobPosting", "title": "SWE", "hiringOrganization": {"name": "Acme"},
                        "jobLocation": {"address": {"addressLocality": "New York", "addressRegion": "NY"}},
                        "jobLocationType": "TELECOMMUTE", "description": "<p>Build things</p>"}]}
    job = links.parse_page(f'<script type="application/ld+json">{json.dumps(data)}</script>')
    assert job["company"] == "Acme" and job["location"] == "New York, NY; Remote"
    assert job["remote"] is True and job["description"] == "Build things"
    assert links.parse_page("<h1>Careers</h1>") is None


@respx.mock
def test_add_job_board_link_matches_the_collected_job(client):
    respx.get("https://boards-api.greenhouse.io/v1/boards/newco/jobs/42").mock(return_value=httpx.Response(200, json={
        "id": 42, "title": "SWE", "company_name": "NewCo", "absolute_url": "https://x/42", "content": "Hi"}))
    with db.connect() as conn:
        db.upsert_job(conn, {"source_key": "greenhouse:newco:42", "company": "NewCo", "ats": "greenhouse", "title": "Old"})
    job = client.post("/api/jobs", json={"url": "https://job-boards.greenhouse.io/newco/jobs/42?gh_src=li"}).json()
    assert (job["title"], job["company"], job["status"], job["manual"]) == ("SWE", "NewCo", "new", 1)
    assert len(client.get("/api/jobs", params={"manual": True}).json()) == 1


@respx.mock
def test_blocked_page_can_be_pasted_instead(client):
    url = "https://www.linkedin.com/jobs/view/123"
    respx.get(url).mock(return_value=httpx.Response(429))
    failed = client.post("/api/jobs", json={"url": url})
    assert failed.status_code == 422 and "429" in failed.json()["detail"]

    details = {"url": url, "title": "SWE", "company": "Acme", "location": "Remote - US"}
    assert client.post("/api/jobs", json=details).status_code == 422  # no description
    job = client.post("/api/jobs", json={**details, "description": "Build things"}).json()
    assert job["remote"] is True and job["ats"] == "linkedin" and job["apply_url"] == url


def test_collecting_never_closes_jobs_you_added(temp_db):
    job = {"source_key": "linkedin:1", "company": "Acme", "ats": "linkedin", "title": "SWE"}
    with db.connect() as conn:
        db.upsert_job(conn, {**job, "manual": True})
        db.upsert_job(conn, job)  # seen again by a normal collect
        assert db.mark_closed(conn, "Acme", set()) == 0


def test_older_database_gets_the_new_column(tmp_path):
    path = tmp_path / "old.db"
    old_schema = db.SCHEMA.replace("updated_at    TEXT NOT NULL,\n", "updated_at    TEXT NOT NULL\n")
    old_schema = "\n".join(line for line in old_schema.splitlines() if not line.strip().startswith(("manual ", "outreach_plan ")))
    with sqlite3.connect(path) as conn:
        conn.executescript(old_schema)
        assert "manual" not in {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    for _ in range(2):
        with db.connect(path) as conn:
            db.upsert_job(conn, {"source_key": "a", "company": "A", "ats": "link", "title": "T", "manual": True})
            assert db.get_job(conn, 1)["manual"] == 1


def test_model_errors_reach_the_dashboard(client, monkeypatch):
    with db.connect() as conn:
        db.upsert_job(conn, {"source_key": "a", "company": "A", "ats": "link", "title": "T"})

    def fail(*_args):
        raise LLMError("Try again.")
    monkeypatch.setattr(api.pipeline, "score_one", fail)
    response = client.post("/api/jobs/1/tailor")
    assert response.status_code == 502 and response.json()["detail"] == "Try again."
