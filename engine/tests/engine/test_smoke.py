from pathlib import Path

import pytest

from dj.engine import render_offline


def test_stub_names_its_job():
    with pytest.raises(NotImplementedError, match="job B"):
        render_offline(Path("a"), Path("b"), "bass_swap", Path("o.wav"))
