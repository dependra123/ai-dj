import pytest

from dj.brain import import_playlist


def test_stub_names_its_job():
    with pytest.raises(NotImplementedError, match="job C"):
        import_playlist("x")
