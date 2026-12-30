from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from jobapp import api, db, outreach
from jobapp.outreach import Draft, NamedPerson, OutreachError, OutreachPlan

USAGE = {"input_tokens": 1, "output_tokens": 1}
SEARCH = f"{outreach.HUNTER_URL}/domain-search"
FINDER = f"{outreach.HUNTER_URL}/email-finder"


def person(first, position, **extra):
    return {"value": f"{first.lower()}@acme.com", "first_name": first, "last_name": "Lee", "position": position,
            "confidence": 90, "seniority": None, "linkedin": None, "verification": {"status": "valid"}, **extra}


@pytest.fixture
def client(temp_db, monkeypatch):
    monkeypatch.setenv("HUNTER_API_KEY", "test-key")
    return TestClient(api.app, headers={"X-Jobapp-User": temp_db.user})


@pytest.fixture
def job_id(temp_db):
    with db.connect() as conn:
        db.upsert_job(conn, {"source_key": "x:1", "company": "Acme", "ats": "link", "title": "Security Engineer",
                             "description": "Questions? Email Dana  Cruz at dana@acme.com."})
        db.update_job(conn, 1, status="applied")
    return 1


def test_plan_keeps_only_people_named_in_the_posting():
    plan = OutreachPlan(team="", manager_titles=[], department="it", people=[
        NamedPerson(name="Dana Cruz", position="Recruiter", email="dana@acme.com"),
        NamedPerson(name="Sam Poe", position="", email="invented@acme.com"),
        NamedPerson(name="Invented Person", position="", email=""),
    ])
    people = outreach.check_plan(plan, "Contact Dana\nCruz (dana@acme.com) or Sam Poe").people
    assert [(p.name, p.email) for p in people] == [("Dana Cruz", "dana@acme.com"), ("Sam Poe", "")]


def test_plan_is_saved_and_shapes_the_searches(client, job_id, monkeypatch):
    plan = OutreachPlan(people=[], team="AppSec", manager_titles=["Security Manager"], department="it")
    monkeypatch.setattr(outreach, "structured_call", lambda **_: (plan, USAGE))
    before = client.get(f"/api/jobs/{job_id}/outreach").json()
    assert before["plan"] is None and len(before["searches"]) == 2
    client.post(f"/api/jobs/{job_id}/outreach/plan")
    after = client.get(f"/api/jobs/{job_id}/outreach").json()
    assert after["plan"]["department"] == "it"
    assert after["searches"][-1]["url"].endswith("keywords=Acme+Security+Manager")


@respx.mock
def test_search_puts_recruiters_first_and_saves_nobody(client, job_id):
    route = respx.get(SEARCH).mock(return_value=httpx.Response(200, headers={"X-Credits-Used": "1"}, json={"data": {
        "organization": "Acme", "domain": "acme.com",
        "emails": [person("Ann", "Benefits Lead", confidence=99),
                   person("Bo", "Technical Recruiter", linkedin="https://evil.example/linkedin.com")],
    }}))
    found = client.post(f"/api/jobs/{job_id}/outreach/search", json={"department": "hr", "domain": "https://www.acme.com/x"}).json()
    assert [p["name"] for p in found["people"]] == ["Bo Lee", "Ann Lee"]
    assert found["people"][0]["linkedin"] is None and found["credits_used"] == "1"
    sent = route.calls.last.request
    assert sent.url.params["domain"] == "acme.com" and "test-key" not in str(sent.url)
    assert sent.headers["X-API-KEY"] == "test-key"
    assert client.get(f"/api/jobs/{job_id}/outreach").json()["contacts"] == []


@respx.mock
@pytest.mark.parametrize("status, text", [(401, "HUNTER_API_KEY"), (429, "credits"), (400, "bad company")])
def test_hunter_errors_are_explained(client, job_id, status, text):
    respx.get(SEARCH).mock(return_value=httpx.Response(status, json={"errors": [{"details": "bad company"}]}))
    response = client.post(f"/api/jobs/{job_id}/outreach/search", json={"department": "hr"})
    assert response.status_code == 422 and text in response.json()["detail"]


def test_lookup_without_a_key(monkeypatch):
    monkeypatch.setenv("HUNTER_API_KEY", " ")
    with pytest.raises(OutreachError, match="HUNTER_API_KEY"):
        outreach.find_people("Acme", "", "hr")


@respx.mock
def test_add_contact_with_email_lookup(client, job_id):
    route = respx.get(FINDER).mock(return_value=httpx.Response(200, json={"data": {
        "email": "kim@acme.com", "score": 88, "position": "CISO", "verification": None, "linkedin_url": None}}))
    added = client.post(f"/api/jobs/{job_id}/contacts", json={"name": " Kim Yu ", "find_email": True}).json()
    contact = added["contacts"][0]
    assert added["email_found"] and (contact["name"], contact["email"], contact["position"]) == ("Kim Yu", "kim@acme.com", "CISO")
    assert client.post(f"/api/jobs/{job_id}/contacts", json={"name": "kim yu"}).status_code == 409

    route.mock(return_value=httpx.Response(200, json={"data": {"email": None}}))
    missing = client.post(f"/api/jobs/{job_id}/contacts", json={"name": "No Body", "find_email": True}).json()
    assert not missing["email_found"] and missing["contacts"][1]["email"] == ""

    edited = client.patch(f"/api/contacts/{contact['id']}", json={"email": "k@acme.com"}).json()["contacts"][0]
    assert edited["email"] == "k@acme.com" and edited["confidence"] is None
    assert len(client.delete(f"/api/contacts/{contact['id']}").json()["contacts"]) == 1


def test_draft_is_signed_checked_and_saved(client, job_id, monkeypatch):
    asked = {}

    def fake(**kwargs):
        asked.update(kwargs)
        return Draft(subject="Security Engineer", email="Hi Kim, I cut triage by 95%.", linkedin_note="Hi", follow_up="Hi again"), USAGE

    monkeypatch.setattr(outreach, "structured_call", fake)
    contact = client.post(f"/api/jobs/{job_id}/contacts", json={"name": "Kim Yu"}).json()["contacts"][0]
    drafted = client.post(f"/api/contacts/{contact['id']}/draft").json()["contacts"][0]
    assert drafted["draft"]["email"].endswith("github.com/example") and "Alex Rivera" in drafted["draft"]["email"]
    assert "95%" in drafted["draft_warnings"][0]
    assert "alex@example.com" not in asked["cached_context"]


def test_follow_up_is_due_after_a_week_without_a_reply(client, job_id):
    contact = client.post(f"/api/jobs/{job_id}/contacts", json={"name": "Kim Yu"}).json()["contacts"][0]
    url = f"/api/contacts/{contact['id']}"

    def due():
        listed = [j["id"] for j in client.get("/api/jobs", params={"follow_up": True}).json()]
        assert client.get("/api/stats").json()["follow_ups_due"] == len(listed)
        return bool(listed)

    client.patch(url, json={"sent": True})
    assert not due()
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat(timespec="seconds")
    with db.connect() as conn:
        db.update_contact(conn, contact["id"], sent_at=old)
    assert due() and client.get(f"/api/jobs/{job_id}/outreach").json()["contacts"][0]["follow_up_due"]
    client.patch(url, json={"replied": True})
    assert not due()
    client.patch(url, json={"replied": False, "followed_up": True})
    assert not due()
