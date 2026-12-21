from pydantic import BaseModel

from jobapp.render import cover_letter_html, resume_html
from jobapp.scoring import FitAssessment
from jobapp.tailoring import TailoredApplication

from .test_tailoring import make


def test_resume_html_renders_every_role(profile):
    html = resume_html(make(profile), profile, "cybersecurity")
    for role in profile.experience:
        assert role.company in html
    assert "@font-face" in html and "&#39;truetype&#39;" not in html


def test_cover_letter_html(profile):
    html = cover_letter_html(make(profile), profile, {"company": "Acme", "title": "AppSec Engineer"})
    assert "Acme Hiring Team" in html


def test_output_models_are_valid_structured_output_schemas():
    from anthropic.lib._parse._transform import to_json_output_format  # SDK helper used by messages.parse

    for model in (FitAssessment, TailoredApplication):
        assert issubclass(model, BaseModel)
        fmt = to_json_output_format(model)
        assert fmt["type"] == "json_schema"


def test_projects_heading_follows_project_kinds(profile):
    from jobapp.profile import Project
    from jobapp.render import projects_heading

    academic = Project(id="a", name="A", kind="academic", bullets=[])
    independent = Project(id="b", name="B", kind="independent", bullets=[])
    untagged = Project(id="c", name="C", bullets=[])
    assert projects_heading([academic, independent], "Projects") == "Independent & Academic Projects"
    assert projects_heading([academic], "Projects") == "Academic Projects"
    assert projects_heading([independent], "Projects") == "Independent Projects"
    assert projects_heading([untagged], "Projects") == "Projects"
    assert projects_heading([academic, untagged], "Projects") == "Projects"


def test_resume_uses_academic_heading_for_example_profile(profile):
    from jobapp.tailoring import TailoredBullet, TailoredProject

    draft = make(profile)
    draft.projects = [TailoredProject(project_id="honeypot", bullets=[TailoredBullet(text="x", source_fact_ids=["hp-1"], added_terms=[])])]
    assert "Academic Projects" in resume_html(draft, profile, "cybersecurity")
