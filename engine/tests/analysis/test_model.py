"""With the real beat_this model. Takes about 30 s: set DJ_TEST_MODELS=1 to run."""

import json
import os
import shutil

import numpy as np
import pytest

from dj.analysis import analyze, analyze_many
from dj.config import REPO_DIR

pytestmark = pytest.mark.skipif(not os.environ.get("DJ_TEST_MODELS"), reason="set DJ_TEST_MODELS=1")
CLICK = REPO_DIR / "test_audio" / "_click120.wav"


def test_click_fixture():
    expected = json.loads((REPO_DIR / "contracts" / "fixtures" / "analysis_click120.json").read_text("utf-8"))
    result = analyze(CLICK)
    assert result.bpm == 120.0
    assert len(result.downbeats) == len(expected["downbeats"])
    assert np.abs(np.subtract(result.downbeats, expected["downbeats"])).max() < 0.01


def test_worker_processes(tmp_path):
    other = tmp_path / "other.wav"
    shutil.copy(CLICK, other)
    with open(other, "ab") as file:
        file.write(b"\0\0")  # another track id, same audio
    results = analyze_many([CLICK, other], workers=2, quiet=True)
    assert [r.analysis.bpm for r in results if r.analysis] == [120.0, 120.0]
