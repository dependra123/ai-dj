"""Job V can publish better stems between any two file reads, including on a mixdown thread."""

import json
import math
import shutil
import threading

import numpy as np
import pytest
import soundfile as sf
from scipy.signal import resample_poly

from dj.analysis import lyrics, voices
from dj.config import load_config
from dj.engine import audio, mixdown
from dj.engine.dsp import SR
from dj.mixplan import best, plan, recipe, store


@pytest.fixture
def publish(world):
    """The real thing on disk: a whole new set beside the old one, half as loud so it can be heard."""
    made = []

    def put(one, gain=0.5):
        base = load_config().track_cache(one.song.id)
        folder = base / voices.VERSION
        made.append(folder)
        shutil.rmtree(folder, ignore_errors=True)
        (folder / "stems").mkdir(parents=True)
        common = math.gcd(SR, voices.RATE)
        for name, stem in one.stems.items():
            stem = resample_poly(stem * gain, voices.RATE // common, SR // common, axis=0)
            sf.write(folder / "stems" / f"{name}.flac", stem, voices.RATE, subtype="PCM_24")
        text = (base / "lyrics.json").read_text(encoding="utf-8")
        (folder / "lyrics.json").write_text(text.replace("synthetic", "better"), encoding="utf-8")
        (folder / "models.json").write_text(json.dumps({"frames": len(stem)}))
        voices._stamp(folder, folder / "models.json")
        assert voices._set_id(folder)  # generation() would answer from a pin
        return folder

    yield put
    for folder in made:
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def shelf(world, tmp_path, monkeypatch):
    monkeypatch.setattr(store, "folder", lambda _: tmp_path / "mixplan")
    monkeypatch.setattr(plan, "moves", lambda: ["vocal_handover"])
    return plan.Shelf(load_config(), {s.song.id: s.song.track for s in world.singers})


@pytest.fixture
def read(monkeypatch):
    """(thread, folder of the set) of every stem that is decoded."""
    seen, real = [], audio.read_audio

    def spy(path):
        if path.parent.name == "stems":
            seen.append((threading.get_ident(), path.parents[1]))
        return real(path)

    monkeypatch.setattr(audio, "read_audio", spy)
    return seen


def held():
    return set(voices._pinned.get() or {})


def test_hash_and_decode_use_the_published_set(shelf, world, publish, read):
    tid = world.old.song.id
    before, quiet = shelf.measured(tid), shelf.stems(tid, "drums")
    newer = publish(world.old)
    after = shelf.measured(tid)
    assert after["analysis"] == before["analysis"] and after["audio"] == before["audio"]
    assert after["lyrics"] != before["lyrics"] and after["stems"] != before["stems"]
    assert np.abs(shelf.stems(tid, "drums")).max() == pytest.approx(np.abs(quiet).max() / 2, rel=0.1)
    assert [folder for _, folder in read] == [newer.parent, newer]


def test_a_rebuilt_set_is_read_again_and_a_cut_stem_refused(shelf, world, publish):
    tid = world.old.song.id
    publish(world.old)
    first = np.abs(shelf.stems(tid, "drums")).max()
    folder = publish(world.old, gain=0.25)
    assert np.abs(shelf.stems(tid, "drums")).max() == pytest.approx(first / 2, rel=0.1)
    bass = folder / "stems" / "bass.flac"
    with voices.pin(tid):
        sf.write(bass, sf.read(bass)[0][: voices.RATE], voices.RATE, subtype="PCM_24")
        with pytest.raises(ValueError, match="full length"):
            shelf.stems(tid, "bass")


@pytest.mark.parametrize("operation", ["measured", "measured_songs"])
def test_measuring_pins_before_reading_lyrics(operation, shelf, world, monkeypatch):
    song = world.old.song
    original = lyrics.load
    calls = []

    def load(tid):
        calls.append(tid)
        assert tid in held()
        return original(tid)

    monkeypatch.setattr(lyrics, "load", load)
    if operation == "measured":
        assert shelf.measured(song.id)
    else:
        assert plan.measured_songs(shelf.config, [song.track])[0]
    assert calls and not held()


def test_both_songs_pinned_until_plan_is_saved(shelf, world, publish, monkeypatch):
    pair = world.old.song.id, world.new.song.id
    observed = []

    def meanwhile(name, key, *_):
        if not observed:
            publish(world.old)
        observed.append(voices.generation(pair[0]).name)
        assert held() == set(pair)
        return store.Tried(move=name, key=key, passed=[], failed=["test"])

    monkeypatch.setattr(plan, "try_move", meanwhile)
    assert plan.plan_pair(shelf, *pair)[1] == 1
    assert observed == [pair[0]] and not held()  # the base folder, though the new set was there
    assert not plan.up_to_date(shelf, pair, [])
    assert plan.plan_pair(shelf, *pair)[1] == 1
    assert observed[-1] == voices.VERSION
    assert plan.plan_pair(shelf, *pair)[1] == 0


def test_replay_keeps_an_old_pin_and_a_publish_makes_the_recipe_stale(
    shelf, world, publish, read, monkeypatch
):
    pair = world.old.song.id, world.new.song.id
    one = plan.plan_pair(shelf, *pair)[0].kept[0]
    monkeypatch.setattr(best, "_book", None)
    best.refresh()
    assert best.candidates(*pair, []).tricks == [one]
    fresh = plan.Shelf(shelf.config, shelf.tracks)
    songs = [fresh.song(tid) for tid in pair]
    read.clear()
    with voices.pin(*pair):  # as Engine._prepare holds it around a whole line-up
        publish(world.old)
        assert recipe.replay(one, *songs, fresh.stems)
    assert read and {folder.name for _, folder in read} == set(pair)
    assert all(thread != threading.get_ident() for thread, _ in read)
    with pytest.raises(recipe.DoesNotFit):
        recipe.replay(one, *songs, fresh.stems)
    best.refresh()
    assert best.candidates(*pair, []) == (None, [])


def test_a_publish_in_the_middle_of_a_replay_is_not_heard(shelf, world, publish, monkeypatch):
    """--verify and other callers hold no pin of their own."""
    pair = world.old.song.id, world.new.song.id
    one = plan.plan_pair(shelf, *pair)[0].kept[0]
    fresh = plan.Shelf(shelf.config, shelf.tracks)
    songs = [fresh.song(tid) for tid in pair]
    real, folders = audio.read_audio, []

    def spy(path):
        if path.parent.name == "stems":
            if not folders:
                publish(world.new)  # none of its stems were read yet
            folders.append(path.parents[1].name)
        return real(path)

    monkeypatch.setattr(audio, "read_audio", spy)
    monkeypatch.setattr(mixdown, "WORKERS", 1)  # so every later clip looks its set up after the publish
    assert recipe.replay(one, *songs, fresh.stems)
    assert folders[0] == pair[0] and pair[1] in folders and voices.VERSION not in folders
