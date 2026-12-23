import json
import os
import wave
from pathlib import Path

import pytest
from mutagen.id3 import TALB, TIT2, TPE1
from mutagen.wave import WAVE

from dj.analysis import ANALYSIS_VERSION
from dj.brain import Library
from dj.contracts import Analysis
from dj.files import os_path, track_id


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Never touch the real database, settings or library."""
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / "test.env"))
    monkeypatch.delenv("DJ_LIBRARY", raising=False)


def _write_song(path: Path, title: str = "", artist: str = "", seconds: float = 1, seed: str = "") -> Path:
    """A tiny WAV whose header claims `seconds` of audio, with ID3 tags."""
    os.makedirs(os_path(path.parent), exist_ok=True)
    rate = 1000
    noise = (f"{seed}|{artist}|{title}|{path.name}".encode() * 200)[:400]
    with wave.open(os_path(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(noise + b"\0" * (int(seconds * rate) * 2 - len(noise)))
    if title or artist:
        tagged = WAVE(os_path(path))
        tagged.add_tags()
        for frame, text in ((TIT2, title), (TPE1, artist), (TALB, "Album")):
            if text:
                tagged.tags.add(frame(encoding=3, text=text))
        tagged.save()
    return path


def _make_analysis(
    key: str, bpm: float = 90, camelot: str = "8A", energy: float = 0.5, lufs: float = -10,
    vocals: list[tuple[float, float]] | None = None, confidence: float = 0.3,
) -> Analysis:
    """A steady grid: intro 8 bars, then verse 16 / hook 8 twice, outro 8."""
    beat = 60 / bpm
    bar = beat * 4
    bars = 64
    layout = [("intro", 8), ("verse", 16), ("hook", 8), ("verse", 16), ("hook", 8), ("outro", 8)]
    sections, at = [], 0
    for label, length in layout:
        sections.append({"start": at * bar, "end": (at + length) * bar, "label": label})
        at += length
    # Vocals over verses and hooks, with a breath at every section join.
    rapped = [(s["start"] + 0.1, s["end"] - 0.3) for s in sections if s["label"] in ("verse", "hook")]
    spans = vocals if vocals is not None else rapped
    return Analysis(
        track_id=key,
        version=ANALYSIS_VERSION,
        bpm=bpm,
        bpm_confidence=1,
        beats=[i * beat for i in range(bars * 4)],
        downbeats=[i * bar for i in range(bars)],
        phrases=list(range(0, bars, 8)),
        sections=sections,
        energy_per_bar=[energy] * bars,
        vocal_spans=[{"start": a, "end": b} for a, b in spans],
        vocal_free=[],
        vocal_confidence=confidence,
        key={"camelot": camelot, "name": "test", "confidence": 1},
        loudness_lufs=lufs,
        gain_db_to_target=-14 - lufs,
    )


class Crate:
    """A music folder plus its database, built up by a test."""

    def __init__(self, root: Path) -> None:
        self.folder = root / "My Music (test) & more"
        self.folder.mkdir()
        self.library = Library(root / "data" / "dj.db")

    write_song = staticmethod(_write_song)
    make_analysis = staticmethod(_make_analysis)

    def add(self, title: str, artist: str, seconds: float = 200, **analysis: object) -> str:
        name = f"{artist} - {title}.wav".replace("/", "_").replace("?", "_")
        path = _write_song(self.folder / name, title, artist, seconds)
        key = track_id(path)
        if analysis:
            self.cache(key, _make_analysis(key, **analysis))
        return key

    def cache(self, key: str, analysis: Analysis) -> None:
        folder = self.library.cache_dir / key
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "analysis.json").write_text(analysis.model_dump_json(), encoding="utf-8")

    def stems(self, key: str) -> None:
        folder = self.library.cache_dir / key / "stems"
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("drums", "bass", "vocals", "other"):
            (folder / f"{name}.flac").write_bytes(b"x")

    def scan(self):
        return self.library.scan(self.folder)


class SampleClient:
    """Stands in for ytmusicapi with the saved playlist: tests never go online."""

    data = json.loads((Path(__file__).parent / "data" / "playlist_sample.json").read_text(encoding="utf-8"))

    def get_playlist(self, playlistId, limit=100):
        assert limit is None, "must ask for the whole playlist"
        return self.data


@pytest.fixture
def crate(tmp_path):
    return Crate(tmp_path)


@pytest.fixture
def sample_client():
    return SampleClient()
