"""The readers of the better stems (dj.analysis.voices): one mix hears one set, even if a new one appears."""

import json
import math
import os
import shutil
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from click_songs import click_song
from scipy.signal import resample_poly
from test_live import IDS, named, rig, wait_for  # noqa: F401  (rig is a fixture)

from dj.analysis import lyrics, stems, voices
from dj.brain.library import Library
from dj.config import load_config
from dj.engine import audio as audio_module
from dj.engine import mixdown as mixdown_module
from dj.engine import planner
from dj.engine.dsp import SR
from dj.engine.tracks import StemStore
from dj.engine.transitions import REGISTRY

A, B = "a" * 16, "b" * 16
NAMES = stems.NAMES


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / "test.env"))
    return tmp_path


def at_stem_rate(audio: np.ndarray) -> np.ndarray:
    """Stems are kept at 44.1 kHz, whatever the engine plays at."""
    common = math.gcd(SR, voices.RATE)
    return resample_poly(audio, voices.RATE // common, SR // common, axis=0)


def split(tid: str, song: np.ndarray, folder: str, gain: float) -> None:
    out = load_config().track_cache(tid) / folder / "stems"
    out.mkdir(parents=True, exist_ok=True)
    for name in NAMES:
        sf.write(out / f"{name}.flac", at_stem_rate(song * gain), voices.RATE, subtype="PCM_16")


class Publisher:
    """Stands in for the worker, and notes which set every stem came from."""

    def __init__(self, monkeypatch, songs: dict[str, np.ndarray]):
        for tid, song in songs.items():
            split(tid, song, ".", 0.25)
            split(tid, song, "staged", 0.125)  # a different voice, so it can be heard
            staged = load_config().track_cache(tid) / "staged"
            (staged / "models.json").write_text(json.dumps(dict(frames=len(at_stem_rate(song)))))
            voices._stamp(staged, staged / "models.json")
        self.songs, self.read, self.armed = list(songs), [], True
        real = audio_module.read_audio

        def read_audio(path, *args, **kwargs):
            path = Path(path)
            if path.parent.name == "stems":
                self.read.append((path.parents[1].name == voices.VERSION, path))
                if self.armed:
                    self.publish()
            return real(path, *args, **kwargs)

        monkeypatch.setattr(audio_module, "read_audio", read_audio)

    def publish(self) -> None:
        self.armed = False
        for tid in self.songs:
            base = load_config().track_cache(tid)
            os.rename(base / "staged", base / voices.VERSION)

    def sets(self, since: int = 0) -> set[bool]:
        """False: the old set was read. True: the new one."""
        return {new for new, _ in self.read[since:]}


def a_mix():
    old, new = click_song(100, 60, tid=A), click_song(120, 60, tid=B)
    ctx = planner.context_for(
        old, new, old.analysis.downbeats[8], new.analysis.downbeats[0], 4,
        (frozenset(NAMES), frozenset(NAMES)), 1,
    )  # fmt: skip
    plan = next(
        p
        for p in (REGISTRY[n].render(ctx) for n in ("echo_out", "filter_fade", "last_line", "drop_on_1"))
        if len({(c.deck, c.source) for c in p.clips if c.source != "mix"}) > 1
    )
    return old, new, ctx, plan


@pytest.mark.parametrize("workers", [1, mixdown_module.WORKERS])
def test_clips_made_on_other_threads_keep_to_one_set(monkeypatch, workers):
    old, new, ctx, plan = a_mix()
    published = Publisher(monkeypatch, {A: old.audio, B: new.audio})
    # One worker makes the order certain: every clip after the first looks its set up after the publish.
    monkeypatch.setattr(mixdown_module, "WORKERS", workers)

    def render():
        store = StemStore(load_config())
        with voices.pin(A, B):
            return mixdown_module.mixdown(plan, ctx, old.audio, new.audio, store).audio

    published.armed = False
    before = render()
    published.armed, begun = True, len(published.read)
    during = render()
    assert published.sets(begun) == {False} and len(published.read) - begun > 1
    assert np.array_equal(before, during)
    begun = len(published.read)
    after = render()
    assert published.sets(begun) == {True}
    assert not np.array_equal(before, after)


def test_a_publish_between_two_clips_is_not_heard(monkeypatch):
    """The publish lands after the names were looked up and before the pool starts."""
    old, new, ctx, plan = a_mix()
    published = Publisher(monkeypatch, {A: old.audio, B: new.audio})
    published.armed = False
    store = StemStore(load_config())
    with voices.pin(A, B):
        published.publish()
        mixdown_module.mixdown(plan, ctx, old.audio, new.audio, store)
    assert published.sets() == {False}


def test_neither_stored_nor_stretched_audio_of_the_old_set_is_served_as_new(monkeypatch):
    old, new = click_song(100, 60, tid=A), click_song(98, 60, tid=B)
    published = Publisher(monkeypatch, {A: old.audio, B: new.audio})
    published.armed = False
    stretched = mixdown_module._Stretched()
    monkeypatch.setattr(mixdown_module, "STRETCHED", stretched)
    real, made = mixdown_module.stretch_span, []
    monkeypatch.setattr(mixdown_module, "stretch_span", lambda *a: made.append(a[0]) or real(*a))
    store = StemStore(load_config())
    first = store(B, "other")
    wanted = SR // 2 + np.arange(0, 3 * mixdown_module.MAP_STEP, mixdown_module.MAP_STEP) * 1.02  # on a click
    one = stretched(first, wanted, 2000, 0)
    assert store(B, "other") is first
    published.publish()
    second = store(B, "other")
    assert second is not first  # the folder is part of the store's key
    two = stretched(second, wanted, 2000, 0)
    assert len(made) == 2 and made[1] is second and not np.array_equal(one, two)


def test_readers_follow_the_new_set_and_demucs_does_not_replace_it(monkeypatch):
    song = click_song(100, 20, tid=A)
    published = Publisher(monkeypatch, {A: song.audio})
    base = load_config().track_cache(A)
    assert Path(stems.load_stems(A).vocals) == base / "stems" / "vocals.flac"
    assert lyrics.path_of(A) == base / "lyrics.json"
    published.publish()
    newer = base / voices.VERSION
    assert Path(stems.load_stems(A).vocals) == newer / "stems" / "vocals.flac"
    assert lyrics.path_of(A) == newer / "lyrics.json"
    assert StemStore(load_config()).names(A) == set(NAMES)
    stems.stem_levels(A)
    assert (newer / "stems" / "levels.json").is_file() and not (base / "stems" / "levels.json").exists()
    monkeypatch.setattr(stems, "_split", lambda audio: pytest.fail("split an upgraded song again"))
    stems.separate(Path("gone.wav"), A, force=True)


def test_a_set_published_during_a_line_up_is_used_from_the_next_one(rig, monkeypatch):  # noqa: F811
    engine, device, events = rig
    ids = [IDS[100], IDS[120], IDS[90]]
    published = Publisher(monkeypatch, {tid: engine.tracks.songs[tid].audio for tid in ids})
    for tid in ids:
        engine.queue(tid, "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "next_up"))
    first = list(published.read)
    assert first and published.sets() == {False}
    for tid in ids[:2]:  # nothing measured the new set for the mix that was being made
        assert not (load_config().track_cache(tid) / voices.VERSION / "stems" / "levels.json").exists()
    device.pull(named(events, "next_up")[0].transition.out_at_s + 25)
    wait_for(lambda: len(named(events, "next_up")) > 1)
    assert published.sets(len(first)) == {True}


def test_a_set_rebuilt_in_the_same_place_is_not_served_from_memory(monkeypatch):
    song = click_song(100, 20, tid=A)
    published = Publisher(monkeypatch, {A: song.audio})
    published.publish()
    newer = load_config().track_cache(A) / voices.VERSION
    store = StemStore(load_config())
    first = store(A, "vocals")
    shutil.rmtree(newer)
    split(A, song.audio, voices.VERSION, 0.5)
    (newer / "models.json").write_text(json.dumps(dict(frames=len(at_stem_rate(song.audio)))))
    voices._stamp(newer, newer / "models.json")
    second = store(A, "vocals")
    np.testing.assert_allclose(second.max(), 4 * first.max(), rtol=0.01)


def test_a_pin_holds_for_readers_that_look_elsewhere(monkeypatch, data, tmp_path):
    song = click_song(100, 20, tid=A)
    published = Publisher(monkeypatch, {A: song.audio})
    published.publish()
    config = load_config()
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path / "somewhere else"))
    newer = config.track_cache(A) / voices.VERSION
    with voices.pin(A, config=config):
        assert lyrics.path_of(A) == newer / "lyrics.json"
        assert stems.stems_folder(A) == newer / "stems"
    assert lyrics.path_of(A) != newer / "lyrics.json"


def test_the_library_sees_the_new_set_alone(monkeypatch):
    song = click_song(100, 20, tid=A)
    published = Publisher(monkeypatch, {A: song.audio})
    published.publish()
    shutil.rmtree(load_config().track_cache(A) / "stems")
    assert Library(load_config().db_path).stems_ready(A)


def test_a_stem_cut_after_the_set_was_picked_is_not_played(monkeypatch):
    song = click_song(100, 20, tid=A)
    published = Publisher(monkeypatch, {A: song.audio})
    published.publish()
    vocals = load_config().track_cache(A) / voices.VERSION / "stems" / "vocals.flac"
    with voices.pin(A):
        data = vocals.read_bytes()
        vocals.write_bytes(data[: len(data) // 2])
        with pytest.raises((ValueError, RuntimeError)):
            StemStore(load_config())(A, "vocals")
