"""Runs score -> tailor against a temporary database with the model calls stubbed out."""

import pytest

from jobapp import config, db, pipeline, scoring, tailoring
from jobapp.scoring import FitAssessment

from .test_tailoring import make


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    settings = config.get_settings()
    patched = config.Settings(**{**settings.__dict__, "db_path": tmp_path / "t.db", "output_dir": tmp_path / "out"})
    for module in (config, db, pipeline, scoring, tailoring):
        monkeypatch.setattr(module, "get_settings", lambda: patched)
    return patched


def assessment(score):
    return FitAssessment(
        score=score, track="cybersecurity", recommendation="apply" if score >= 80 else "maybe",
        location_ok=True, location_note="NYC", seniority_fit="good", dealbreakers=[], summary="s",
        matched_strengths=[], gaps=[], requirements=[], keywords=[], angle="a",
    )


def test_score_then_tailor_only_above_threshold(temp_db, profile, monkeypatch):
    with db.connect() as conn:
        for i, title in enumerate(["AppSec Engineer", "Backend Engineer"]):
            db.upsert_job(conn, {"source_key": f"gh:acme:{i}", "company": "Acme", "ats": "greenhouse",
                                 "title": title, "location": "New York, NY", "description": "..."})

    scores = {"AppSec Engineer": 88, "Backend Engineer": 70}
    monkeypatch.setattr(pipeline, "score_job", lambda job, p: (assessment(scores[job["title"]]), {"input_tokens": 10}))
    monkeypatch.setattr(pipeline, "tailor_job", lambda job, a, p: (make(p), [], {"output_tokens": 5}))
    rendered = []
    monkeypatch.setattr(pipeline, "render_application",
                        lambda job, t, p, track: rendered.append(job["title"]) or ("r.pdf", "c.pdf"))

    state = pipeline.RunState()
    assert pipeline.score(state, profile) == 2
    assert pipeline.tailor(state, profile) == 1
    assert rendered == ["AppSec Engineer"]
    assert state.usage == {"input_tokens": 20, "output_tokens": 5}

    with db.connect() as conn:
        statuses = dict(conn.execute("SELECT title, status FROM jobs").fetchall())
    assert statuses == {"AppSec Engineer": "tailored", "Backend Engineer": "scored"}


def test_closed_posting_that_returns_keeps_its_score(temp_db):
    job = {"source_key": "gh:acme:1", "company": "Acme", "ats": "greenhouse", "title": "SWE"}
    with db.connect() as conn:
        db.upsert_job(conn, job)
        db.update_job(conn, 1, score=90, status="scored")
        assert db.mark_closed(conn, "Acme", set()) == 1
        assert db.upsert_job(conn, job) is False
        assert db.get_job(conn, 1)["status"] == "scored"


def test_score_range_filter_and_buckets(temp_db):
    from fastapi.testclient import TestClient

    from jobapp import api

    with db.connect() as conn:
        for i, score in enumerate([5, 10, 11, 20, 85, 100, None]):
            db.upsert_job(conn, {"source_key": f"gh:acme:{i}", "company": "Acme", "ats": "greenhouse", "title": f"Job {i}"})
            db.update_job(conn, i + 1, score=score)
    client = TestClient(api.app)
    scores = lambda params: sorted(j["score"] for j in client.get("/api/jobs", params=params).json())  # noqa: E731
    assert scores({"min_score": 11, "max_score": 20}) == [11, 20]
    assert scores({"min_score": 0, "max_score": 10}) == [5, 10]
    assert len(client.get("/api/jobs", params={"scored": "false"}).json()) == 1
    stats = client.get("/api/stats").json()
    assert stats["unscored"] == 1
    assert stats["score_ranges"]["0"] == 2 and stats["score_ranges"]["11"] == 2 and stats["score_ranges"]["91"] == 1
    assert stats["score_ranges"]["81"] == 1


def test_quick_copy_returns_full_urls(monkeypatch, profile):
    from fastapi.testclient import TestClient

    from jobapp import api

    monkeypatch.setattr(api, "load_profile", lambda: profile)
    items = TestClient(api.app).get("/api/quick-copy").json()
    assert {"label": "Email", "value": "alex@example.com"} in items
    assert {"label": "LinkedIn", "value": "https://linkedin.com/in/example"} in items
    assert {"label": "GitHub (example)", "value": "https://github.com/example"} in items
