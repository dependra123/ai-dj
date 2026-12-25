"""Renders stop before the disk is full."""

from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import pytest

from dj.engine.fx import moves

Usage = namedtuple("Usage", "total used free")


def free(monkeypatch, *gb):
    left = list(gb)
    monkeypatch.setattr(moves.shutil, "disk_usage", lambda _: Usage(0, 0, 1e9 * left.pop(0)))


def test_a_render_does_not_start_under_30_gb(monkeypatch, tmp_path):
    from dj.engine import offline

    def never(path: Path):
        raise AssertionError("opened a song")

    monkeypatch.setattr(offline, "open_song", never)
    free(monkeypatch, 29.9)
    with pytest.raises(SystemExit, match="30 GB"):
        moves.render_moves(Path("a.mp3"), Path("b.mp3"), tmp_path)


def test_a_folder_that_does_not_exist_yet_is_fine(monkeypatch, tmp_path):
    free(monkeypatch, 31)
    moves.disk_room(tmp_path / "new" / "deeper")


def test_a_running_render_stops_between_two_files(monkeypatch, tmp_path):
    from dj.analysis import lyrics
    from dj.engine.transitions import wild

    tried = []

    class Trick:
        name, enabled = "trick", True

    class Store:
        def __init__(self, _):
            pass

        def names(self, _):
            return "drums", "bass", "other", "vocals"

    def no_spot(*_):
        tried.append(1)
        return []

    named = SimpleNamespace(title="x")
    song = SimpleNamespace(
        id="x", gain=1.0, track=named,
        analysis=SimpleNamespace(bpm=90.0, key=SimpleNamespace(camelot="1A")),
    )  # fmt: skip
    monkeypatch.setattr(wild, "MOVES", [Trick(), Trick(), Trick()])
    monkeypatch.setattr(lyrics, "load", lambda _: True)
    monkeypatch.setattr(moves, "StemStore", Store)
    monkeypatch.setattr(moves, "contexts", no_spot)
    free(monkeypatch, 31, 30, 29)
    with pytest.raises(SystemExit, match="29 GB"):
        moves._render_moves(song, song, tmp_path)
    assert len(tried) == 2
