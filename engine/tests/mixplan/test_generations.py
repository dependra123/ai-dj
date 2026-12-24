"""A publish can happen between any two file reads, including on a mixdown thread."""

import sys
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from types import ModuleType

import numpy as np
import pytest
from singers import context

from dj.analysis import lyrics
from dj.config import load_config
from dj.engine import audio, planner
from dj.mixplan import plan, recipe, store, versions


@pytest.fixture
def voices(monkeypatch):
    module = ModuleType("dj.analysis.voices")
    selected = ContextVar("held", default=None)
    module.published = {}
    module.held = lambda: selected.get() or {}

    def generation(tid, config):
        return module.held().get(tid, module.published.get(tid, config.track_cache(tid)))

    @contextmanager
    def pin(*tids, config):
        token = selected.set({**module.held(), **{t: generation(t, config) for t in tids}})
        try:
            yield
        finally:
            selected.reset(token)

    module.generation, module.pin = generation, pin
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module


@pytest.fixture
def shelf(world, tmp_path, monkeypatch):
    monkeypatch.setattr(store, "folder", lambda _: tmp_path / "mixplan")
    return plan.Shelf(load_config(), {s.song.id: s.song.track for s in world.singers})


def publish_files(newer):
    (newer / "stems").mkdir(parents=True)
    for part in ("stems", "lyrics"):
        for name in versions.SONG_FILES[part]:
            (newer / name).write_bytes(b"new")


def test_hash_and_decode_use_selected_generation(shelf, world, voices, tmp_path, monkeypatch):
    tid = world.old.song.id
    original = shelf.measured(tid)
    newer = tmp_path / "voices-v1"
    voices.published[tid] = newer
    assert shelf.version(tid) is None  # never fill missing files from the old set
    publish_files(newer)
    updated = shelf.version(tid)
    assert updated["analysis"] == original["analysis"]
    assert updated["lyrics"] != original["lyrics"] and updated["stems"] != original["stems"]
    (newer / "stems/chroma.json").write_bytes(b"revised")
    assert shelf.version(tid)["stems"] != updated["stems"]
    read = []
    monkeypatch.setattr(audio, "read_audio", lambda path: read.append(path) or np.zeros((1, 2)))
    shelf.stems(tid, "drums")
    assert read == [newer / "stems/drums.flac"]


@pytest.mark.parametrize("operation", ["measured", "measured_songs"])
def test_measuring_pins_before_reading_lyrics(operation, shelf, world, voices, monkeypatch):
    song = world.old.song
    original = lyrics.load
    calls = []

    def load(tid):
        calls.append(tid)
        assert tid in voices.held()
        return original(tid)

    monkeypatch.setattr(lyrics, "load", load)
    if operation == "measured":
        assert shelf.measured(song.id)
    else:
        assert plan.measured_songs(shelf.config, [song.track])[0]
    assert calls and not voices.held()


def test_both_songs_pinned_until_plan_is_saved(shelf, world, voices, tmp_path, monkeypatch):
    pair = world.old.song.id, world.new.song.id
    monkeypatch.setattr(plan, "moves", lambda: ["filter_fade"])
    observed, newer = [], tmp_path / "voices-v1"
    publish_files(newer)

    def publish(name, key, *_):
        voices.published[pair[0]] = newer
        observed.append(voices.held())
        return store.Tried(move=name, key=key, passed=[], failed=["test"])

    monkeypatch.setattr(plan, "try_move", publish)
    assert plan.plan_pair(shelf, *pair)[1] == 1
    assert observed == [{tid: shelf.config.track_cache(tid) for tid in pair}] and not voices.held()
    assert not plan.up_to_date(shelf, pair, [])
    assert plan.plan_pair(shelf, *pair)[1] == 1
    assert observed[-1][pair[0]] == newer
    assert plan.plan_pair(shelf, *pair)[1] == 0


def test_replay_pin_reaches_loader_threads(shelf, world, voices, tmp_path, monkeypatch):
    a, b = world.old.song, world.new.song
    ctx = context(world.old, world.new, 2)
    choice = planner.Choice("filter_fade", ctx, False, "test")
    settings = recipe.settings_of(choice, a, b, ctx.in_.cue_s, [])
    played = recipe.render(choice.name, settings, a, b, world.stems())
    one = recipe.to_recipe(choice, settings, played, {})
    render, read = recipe.render, audio.read_audio
    seen = []

    def publish(*args):
        assert set(voices.held()) == {a.id, b.id}
        voices.published[a.id] = tmp_path / "voices-v1"
        return render(*args)

    def load(path):
        seen.append((threading.get_ident(), set(voices.held())))
        return read(path)

    monkeypatch.setattr(recipe, "render", publish)
    monkeypatch.setattr(audio, "read_audio", load)
    recipe.replay(one, a, b, shelf.stems)
    assert seen and all(t != threading.get_ident() and ids == {a.id, b.id} for t, ids in seen)
    assert not voices.held()
