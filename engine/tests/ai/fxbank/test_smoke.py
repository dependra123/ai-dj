from pathlib import Path

import pytest

from dj.ai.fxbank import FxBank


def test_stub_names_its_job():
    with pytest.raises(NotImplementedError, match="job L"):
        FxBank(Path("bank")).build()
