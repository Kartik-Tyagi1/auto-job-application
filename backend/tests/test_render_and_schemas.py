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
