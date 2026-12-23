import sys
from pathlib import Path

import pytest

# pytest runs with --import-mode=importlib, so the helpers next door need their folder on the path.
sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """Never touch the real cache or engine/.env."""
    folder = tmp_path / "data"
    monkeypatch.setenv("DJ_DATA_DIR", str(folder))
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / "no.env"))
    return folder


@pytest.fixture
def library(tmp_path):
    folder = tmp_path / "library"
    folder.mkdir()
    return folder
