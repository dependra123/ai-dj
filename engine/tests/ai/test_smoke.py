import pytest

from dj.ai.bridges import request


def test_stub_names_its_job():
    with pytest.raises(NotImplementedError, match="job J"):
        request(90, "8A", 4, 0.5, 60)
