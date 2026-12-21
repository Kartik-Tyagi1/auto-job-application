import pytest

from jobapp.filters import location_matches, prefilter, title_matches


@pytest.mark.parametrize("title,keep", [
    ("Senior Application Security Engineer", True),
    ("Software Engineer, Backend", True),
    ("Detection & Response Engineer", True),
    ("Security Engineering Manager", False),
    ("Software Engineering Intern", False),
    ("Account Executive, Security", False),
    ("Product Designer", False),
])
def test_titles(profile, title, keep):
    assert title_matches(title, profile.search).keep is keep


@pytest.mark.parametrize("location,remote,keep", [
    ("New York, NY", False, True),
    ("Jersey City, NJ [Hybrid]", False, True),
    ("San Francisco, CA | New York City, NY", False, True),
    ("San Francisco [Hybrid]", False, False),
    ("Remote - US", True, True),
    ("Remote (Canada)", True, False),
    ("Remote", True, True),
    ("London, UK", False, False),
])
def test_locations(profile, location, remote, keep):
    assert location_matches(location, remote, profile.search).keep is keep


def test_excluded_company(profile):
    job = {"company": "Former Employer Bank", "title": "Software Engineer", "location": "New York, NY"}
    assert prefilter(job, profile.search).reason == "excluded company"
