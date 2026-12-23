"""Fakes for the parts other jobs build (engine, library), and throwaway settings."""

from __future__ import annotations

import pytest

import dj.brain
from dj.config import load_config
from dj.contracts import NowPlayingEvent, RequestItem, Track
from dj.engine import Engine

SECRET_DIR = r"C:\Users\someone\Secret Music"


@pytest.fixture(autouse=True)
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / ".env"))
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("DJ_LIBRARY", raising=False)


class FakeEngine(Engine):
    """Records what the server asks for instead of raising."""

    def __init__(self) -> None:
        super().__init__(load_config())
        self.calls: list[tuple] = []
        self.items: list = []

    def state(self):
        return super().state().model_copy(update={"queue": list(self.items)})

    def play(self):
        self.calls.append(("play",))

    def pause(self):
        self.calls.append(("pause",))

    def skip(self):
        self.calls.append(("skip",))

    def go_crazy(self):
        self.calls.append(("go_crazy",))

    def lock(self, locked):
        self.calls.append(("lock", locked))

    def set_chaos(self, level):
        self.calls.append(("chaos", level))

    def queue(self, track_id, at, *, source="auto", votes=0):
        self.calls.append(("queue", track_id, at))

    def set_votes(self, track_id, votes):
        self.calls.append(("votes", track_id, votes))

    def nudge_grid(self, track_id, offset_s, downbeat_index):
        self.calls.append(("grid", track_id, offset_s, downbeat_index))

    def emit(self, event):
        for callback in list(self._subscribers):
            callback(event)


class UnbuiltEngine(FakeEngine):
    """An engine whose controls aren't written yet. Never opens a sound device."""

    def _missing(self, *args, **kwargs):
        raise NotImplementedError("job B")

    play = pause = skip = go_crazy = queue = _missing


class Songs(list):
    requests: list[RequestItem]


def make_track(number: int, title: str | None = None, artist: str = "Artist") -> Track:
    title = title or f"Song {number}"
    return Track(
        id=f"{number:016x}",
        path=rf"{SECRET_DIR}\{number}.opus",
        title=title,
        artist=artist,
        album="",
        duration_s=180,
        sample_rate=48000,
        added_at="2026-12-22T00:00:00Z",
    )


@pytest.fixture
def engine() -> FakeEngine:
    return FakeEngine()


@pytest.fixture
def unbuilt() -> UnbuiltEngine:
    return UnbuiltEngine()


@pytest.fixture
def now_playing():
    def make(track: Track) -> NowPlayingEvent:
        colors = [
            {"hex": "#000000", "oklab": [0, 0, 0], "weight": 0.2, "role": role}
            for role in ("core", "edge", "glow", "accent", "shadow")
        ]
        return NowPlayingEvent.model_validate(
            {
                "type": "now_playing", "deck": "a", "track": track.model_dump(), "cover_url": None,
                "analysis_summary": {
                    "bpm": 90, "camelot": "5A", "key_name": "C minor",
                    "energy": 0.5, "duration_s": 180, "bars": 60,
                },
                "palette": {"track_id": track.id, "version": 1, "is_monochrome": False, "colors": colors},
                "vibe": {k: 0 for k in ("brightness", "saturation", "warmth", "contrast", "texture")},
            }
        )  # fmt: skip

    return make


@pytest.fixture
def track_factory():
    return make_track


@pytest.fixture
def songs(monkeypatch) -> Songs:
    """A library with the methods the server needs from job C. `songs.requests` is its requests table."""
    tracks = Songs(make_track(n) for n in range(1, 13))
    stored = tracks.requests = []
    tracks[0] = make_track(1, '<img src=x onerror=alert(1)> "Quoted" __WAITING__', "<script>x</script>")

    class FakeLibrary:
        def __init__(self, db_path):
            pass

        def tracks(self, q=""):
            return [t for t in tracks if q.lower() in f"{t.artist} {t.title}".lower()]

        def track(self, track_id):
            return next((t for t in tracks if t.id == track_id), None)

        def add_request(self, track_id, name):
            item = RequestItem(
                id=f"r{len(stored)}", track_id=track_id, requested_by=name, votes=0, hype=False,
                status="queued", created_at="2026-12-22T00:00:00Z",
            )  # fmt: skip
            stored.append(item)
            return item

        def requests(self):
            waiting = [r for r in stored if r.status in ("queued", "scheduled")]
            return sorted(waiting, key=lambda r: -r.votes)

        def _change(self, request_id, **fields):
            for i, item in enumerate(stored):
                if item.id == request_id:
                    stored[i] = item.model_copy(update=fields)
                    return stored[i]
            raise LookupError(request_id)

        def vote(self, request_id):
            votes = next((r.votes for r in stored if r.id == request_id), 0)
            return self._change(request_id, votes=votes + 1)

        def set_request_status(self, request_id, status):
            self._change(request_id, status=status)

    monkeypatch.setattr(dj.brain, "Library", FakeLibrary)
    return tracks
