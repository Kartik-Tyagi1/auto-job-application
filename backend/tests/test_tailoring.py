from jobapp.scoring import FitAssessment
from jobapp.tailoring import (
    CoverLetter, TailoredApplication, TailoredBullet, TailoredProject, TailoredRole, build_prompt, review,
)


def make(profile, **overrides):
    track = profile.tracks["cybersecurity"]
    data = dict(
        headline=track.headline, summary=track.summary, skills=[g.model_copy(deep=True) for g in track.skills],
        experience=[TailoredRole(role_id=r.id, bullets=[TailoredBullet(text=r.bullets[0].text, source_fact_ids=[r.bullets[0].id], added_terms=[])]) for r in profile.experience],
        projects=[], cover_letter=CoverLetter(greeting="Hi,", paragraphs=["p"], sign_off="Thanks,"), notes_for_candidate=[],
    )
    data.update(overrides)
    return TailoredApplication(**data)


def test_clean_draft_has_no_flags(profile):
    _, flags = review(make(profile), profile)
    assert flags == []


def test_invented_number_is_flagged(profile):
    draft = make(profile)
    bullet = draft.experience[0].bullets[0]
    bullet.text = bullet.text + " Cut incidents by 73%."
    _, flags = review(draft, profile)
    assert any("73%" in f["message"] and f["level"] == "warn" for f in flags)


def test_added_terms_and_skills_are_allowed_but_flagged(profile):
    draft = make(profile)
    draft.experience[0].bullets[0].added_terms = ["least privilege"]
    draft.skills[0].items.append("Burp Suite")
    cleaned, flags = review(draft, profile)
    messages = " ".join(f["message"] for f in flags)
    assert "least privilege" in messages and "Burp Suite" in messages
    assert all(f["level"] == "info" for f in flags)
    assert "Burp Suite" in cleaned.skills[0].items


def test_missing_and_unknown_roles_are_repaired(profile):
    draft = make(profile, experience=[TailoredRole(role_id="made-up", bullets=[])],
                 projects=[TailoredProject(project_id="nope", bullets=[])])
    cleaned, flags = review(draft, profile)
    assert [r.role_id for r in cleaned.experience] == [r.id for r in profile.experience]
    assert cleaned.projects == []
    assert sum(f["level"] == "warn" for f in flags) == 2


def test_tailoring_prompt_uses_brief_not_raw_posting():
    assessment = FitAssessment(
        score=85, track="cybersecurity", recommendation="apply", location_ok=True, location_note="NYC",
        seniority_fit="good", dealbreakers=[], summary="Good fit.", matched_strengths=["RBAC"], gaps=[],
        requirements=[], keywords=["AppSec"], angle="Lead with authz work.",
    )
    prompt = build_prompt({"title": "AppSec Engineer", "company": "Acme", "description": "RAW POSTING"}, assessment)
    assert "RAW POSTING" not in prompt and "Lead with authz work." in prompt
