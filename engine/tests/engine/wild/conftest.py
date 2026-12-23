import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1]))

from singers import save, singer  # noqa: E402

# Ids no other test uses: their lyrics would be found under it.
A = "5a" * 8
TEMPOS = {95.0: "5b" * 8, 124.0: "5c" * 8, 134.0: "5d" * 8}


@pytest.fixture(scope="session")
def data(tmp_path_factory):
    """A throwaway cache with four songs that have stems and words."""
    folder = tmp_path_factory.mktemp("wild")
    patch = pytest.MonkeyPatch()
    patch.setenv("DJ_DATA_DIR", str(folder))
    old = singer(A, 100.0, 0)
    new = {bpm: singer(tid, bpm, 1, first=0.731, prefix="n") for bpm, tid in TEMPOS.items()}
    # A remix: the same words as the old song, at another tempo.
    new[97.0] = singer("e" * 16, 97.0, 1, first=0.3)
    # Neither fits the old song: one says so in its key, the other only in what it really plays.
    new["key"] = singer("1" * 16, 95.0, 1, first=0.731, prefix="n", key="3A", tune=5)
    new["tune"] = singer("2" * 16, 95.0, 1, first=0.731, prefix="n", tune=6)
    for one in (old, *new.values()):
        save(one)
    yield old, new
    patch.undo()


@pytest.fixture(autouse=True)
def use_data(data, monkeypatch):
    """The session fixture's folder, whatever another test set."""
    return data
