from pathlib import Path

import pytest

from jobapp.profile import load_profile

EXAMPLE_PROFILE = Path(__file__).resolve().parents[2] / "data" / "profile.example.yaml"


@pytest.fixture
def profile():
    """Tests use the committed example profile, never your private one."""
    return load_profile(EXAMPLE_PROFILE)
