"""Three made-up songs in a library folder, measured, with stems and words. Never the user's own data."""

import sys
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
import soundfile as sf

sys.path.insert(0, str(Path(__file__).parents[1] / "engine" / "wild"))

from singers import Singer, save, singer  # noqa: E402

from dj.analysis.cache import write_model  # noqa: E402
from dj.config import load_config  # noqa: E402
from dj.engine.dsp import SR  # noqa: E402
from dj.engine.tracks import StemStore  # noqa: E402
from dj.files import track_id  # noqa: E402


@dataclass
class World:
    data: Path
    library: Path
    old: Singer
    new: Singer
    clash: Singer  # like new, in a key and at a pitch that don't fit

    @property
    def singers(self):
        return self.old, self.new, self.clash

    def stems(self):
        store = StemStore(load_config())
        store.gains = {one.song.id: one.song.gain for one in self.singers}
        return store


def shelve(library: Path, name: str, one: Singer) -> Singer:
    """Write the song as a file, and take the id its contents give it."""
    path = library / f"{name}.wav"
    sf.write(path, one.song.audio, SR, subtype="FLOAT")
    tid = track_id(path)
    analysis = one.song.analysis.model_copy(update={"track_id": tid})
    track = one.song.track.model_copy(update={"id": tid, "path": str(path)})
    words = one.words.model_copy(update={"track_id": tid})
    made = Singer(replace(one.song, track=track, analysis=analysis), one.stems, words)
    save(made)
    write_model(load_config().track_cache(tid) / "analysis.json", analysis)
    return made


@pytest.fixture(scope="session")
def _world(tmp_path_factory):
    data, library = tmp_path_factory.mktemp("mixplan"), tmp_path_factory.mktemp("songs")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DJ_DATA_DIR", str(data))
        patch.setenv("DJ_LIBRARY", str(library))
        songs = (
            singer("a" * 16, 100.0, 0),
            singer("b" * 16, 95.0, 1, first=0.731, prefix="n"),
            singer("c" * 16, 95.0, 1, first=0.731, prefix="n", key="3A", tune=5),
        )
        old, new, clash = (shelve(library, f"song {i}", one) for i, one in enumerate(songs))
    return World(data, library, old, new, clash)


@pytest.fixture
def jumper(world):
    return shelve(world.library, "jump", singer("d"*16, 90, 1, first=0.731, prefix="n", early_s=0.015))


@pytest.fixture(autouse=True)
def world(_world, monkeypatch):
    monkeypatch.setenv("DJ_DATA_DIR", str(_world.data))
    monkeypatch.setenv("DJ_LIBRARY", str(_world.library))
    return _world
