from pathlib import Path

import pytest

from dj.analysis import analyze


def test_stub_names_its_job():
    with pytest.raises(NotImplementedError, match="job A"):
        analyze(Path("x.mp3"))
