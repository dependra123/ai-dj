import os
from pathlib import Path

from dj.config import load_config


def test_no_data_dir_under_pytest_never_means_the_real_one(tmp_path, monkeypatch):
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delenv("DJ_DATA_DIR", raising=False)
    first = load_config().data_dir
    assert first != Path(tmp_path / "local" / "ai-dj")
    assert load_config().data_dir == first == Path(os.environ["DJ_DATA_DIR"])
