from pathlib import Path

import pytest

from jobapp import config, users
from jobapp.profile import load_profile

EXAMPLE_PROFILE = Path(__file__).resolve().parents[2] / "data" / "profile.example.yaml"
COMPANIES = Path(__file__).resolve().parents[2] / "data" / "companies.yaml"


@pytest.fixture
def profile():
    """Tests use the committed example profile, never a real one."""
    return load_profile(EXAMPLE_PROFILE)


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    """An empty data/ folder in a temp dir, with the shared company list."""
    root = tmp_path / "data"
    root.mkdir()
    (root / "companies.yaml").write_text(COMPANIES.read_text())
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(root))
    monkeypatch.delenv("JOBAPP_USER", raising=False)
    config.clear_settings_cache()
    yield root
    config.clear_settings_cache()


@pytest.fixture
def temp_db(data_root):
    """One user ("Alex Rivera") with the example profile, set as the active user."""
    user = users.create_user("Alex Rivera", profile_text=EXAMPLE_PROFILE.read_text())
    token = config.current_user.set(user["id"])
    yield config.get_settings()
    config.current_user.reset(token)
