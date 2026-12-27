"""Multiple users: isolation, add/remove, migration, profile editing and drafting."""

import sqlite3

import pytest
import yaml
from fastapi.testclient import TestClient

from jobapp import api, config, db, users
from jobapp.profile_builder import DraftProfile, _to_profile, profile_to_yaml
from jobapp.profile import parse_profile

from .conftest import EXAMPLE_PROFILE


def client_for(user_id=None):
    headers = {"X-Jobapp-User": user_id} if user_id else {}
    return TestClient(api.app, headers=headers)


def test_requests_need_a_valid_user(data_root):
    assert client_for().get("/api/jobs").status_code == 400
    assert client_for("nobody").get("/api/jobs").status_code == 400


def test_users_have_separate_jobs(data_root):
    anon = client_for()
    a = anon.post("/api/users", json={"name": "Kartik"}).json()
    b = anon.post("/api/users", json={"name": "Partner Name"}).json()
    assert [u["id"] for u in anon.get("/api/users").json()] == ["kartik", "partner-name"]

    token = config.current_user.set(a["id"])
    with db.connect() as conn:
        db.upsert_job(conn, {"source_key": "gh:x:1", "company": "Acme", "ats": "greenhouse", "title": "SWE"})
    config.current_user.reset(token)

    assert len(client_for(a["id"]).get("/api/jobs").json()) == 1
    assert client_for(b["id"]).get("/api/jobs").json() == []
    assert (data_root / "users" / "kartik" / "jobapp.db").exists()


def test_duplicate_names_get_unique_ids(data_root):
    assert users.create_user("Sam")["id"] == "sam"
    assert users.create_user("Sam")["id"] == "sam-2"


def test_delete_user_removes_their_folder(data_root):
    user = users.create_user("Temp")
    assert client_for().delete(f"/api/users/{user['id']}").json() == {"deleted": True}
    assert not (data_root / "users" / user["id"]).exists()
    assert client_for().delete("/api/users/temp").status_code == 404


def test_invalid_user_ids_are_rejected(data_root):
    assert not users.user_exists("../etc")
    with pytest.raises(ValueError):
        users.delete_user("../etc")


def test_profile_save_validates(temp_db):
    client = client_for(temp_db.user)
    good = client.get("/api/profile").json()
    assert good["exists"] and good["error"] is None
    bad = client.put("/api/profile", json={"yaml": "contact: {name: x}"})
    assert bad.status_code == 400 and "Not saved" in bad.json()["detail"]
    assert client.put("/api/profile", json={"yaml": good["yaml"]}).status_code == 200


def test_new_user_without_profile_gets_example_and_clear_errors(data_root):
    user = users.create_user("New Person")
    client = client_for(user["id"])
    profile = client.get("/api/profile").json()
    assert profile["exists"] is False and "contact:" in profile["yaml"]
    run = client.post("/api/pipeline/run", json={"stages": ["collect"]})
    assert run.status_code == 400 and "no profile" in run.json()["detail"]
    assert client.get("/api/config").json()["tracks"] == {}


def test_config_reports_tracks_from_profile(temp_db):
    cfg = client_for(temp_db.user).get("/api/config").json()
    assert cfg["tracks"] == {"cybersecurity": "Cyber", "software_engineering": "SWE"}
    assert cfg["preferred_track"] == "cybersecurity"


def test_migrates_single_user_layout(data_root):
    (data_root / "profile.yaml").write_text(EXAMPLE_PROFILE.read_text())
    output = data_root / "output" / "00001-acme"
    output.mkdir(parents=True)
    (output / "resume.pdf").write_bytes(b"%PDF")
    with sqlite3.connect(data_root / "jobapp.db") as conn:
        conn.executescript(db.SCHEMA)
        conn.execute(
            "INSERT INTO jobs (source_key, company, ats, title, first_seen, last_seen, updated_at, resume_pdf) "
            "VALUES ('k', 'Acme', 'greenhouse', 'SWE', 'x', 'x', 'x', ?)",
            (str(output / "resume.pdf"),),
        )

    assert users.migrate_single_user_layout() == "alex-rivera"
    folder = data_root / "users" / "alex-rivera"
    assert (folder / "profile.yaml").exists() and (folder / "output" / "00001-acme" / "resume.pdf").exists()
    with sqlite3.connect(folder / "jobapp.db") as conn:
        assert conn.execute("SELECT resume_pdf FROM jobs").fetchone()[0] == str(folder / "output" / "00001-acme" / "resume.pdf")
    assert (data_root / "profile.yaml").exists(), "originals are kept so the old version still works"
    assert users.migrate_single_user_layout() is None, "runs only once"


def test_profile_builder_output_round_trips(profile):
    data = profile.model_dump()
    tracks = [{"name": "Cyber Security", **v} for v in data.pop("tracks").values()][:1]
    data["experience"][0]["bullets"][0]["tracks"] = ["not-a-track"]
    data["search"]["preferred_track"] = "missing"
    draft = DraftProfile(**{k: v for k, v in data.items() if k != "work_authorization"}, tracks=tracks)
    built = _to_profile(draft)
    assert list(built.tracks) == ["cyber_security"]
    assert built.experience[0].bullets[0].tracks == []
    assert built.search.preferred_track is None
    reparsed = parse_profile(profile_to_yaml(built))
    assert reparsed.fact_index() == profile.fact_index()
    assert yaml.safe_load(profile_to_yaml(built))["contact"]["name"] == "Alex Rivera"


def test_draft_profile_is_a_valid_structured_output_schema():
    from anthropic.lib._parse._transform import to_json_output_format

    assert to_json_output_format(DraftProfile)["type"] == "json_schema"


def test_draft_profile_from_resume_endpoint(temp_db, monkeypatch):
    import jobapp.profile_builder as builder

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    seen = {}

    def fake_build(pdfs, notes):
        seen["pdfs"], seen["notes"] = pdfs, notes
        return EXAMPLE_PROFILE.read_text(), {"output_tokens": 1}

    monkeypatch.setattr(builder, "build_profile", fake_build)
    client = client_for(temp_db.user)
    files = [("files", ("cv.pdf", b"%PDF-1.4 fake", "application/pdf"))]
    response = client.post("/api/profile/from-resume", files=files, data={"notes": "Marketing in NYC"})
    assert response.status_code == 200, response.text
    assert "contact:" in response.json()["yaml"]
    assert seen["notes"] == "Marketing in NYC" and seen["pdfs"][0][0] == "cv.pdf"
    assert (temp_db.user_dir / "resumes" / "cv.pdf").exists()
    not_pdf = client.post("/api/profile/from-resume", files=[("files", ("cv.txt", b"hello", "text/plain"))])
    assert not_pdf.status_code == 400


def test_serve_starts_before_anyone_is_added(data_root, monkeypatch):
    """A fresh install has no users: you add the first one in the dashboard."""
    import uvicorn
    from typer.testing import CliRunner

    from jobapp.cli import app as cli

    started = []
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: started.append(args))
    result = CliRunner().invoke(cli, ["serve"])
    assert result.exit_code == 0, result.output
    assert started
