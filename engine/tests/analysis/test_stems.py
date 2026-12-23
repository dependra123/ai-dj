"""The stem pass around the model: resuming, atomic writes, levels and hit times. The model is faked."""

import os
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
import soundfile as sf

from dj.analysis import stems

SR = stems.STEM_SR
TID = "5" * 16


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path / "data"))


def parts(seconds=8.0):
    t = np.arange(round(seconds * SR)) / SR
    drums = np.zeros(len(t), np.float32)
    for beat in np.arange(0.5, seconds - 0.1, 0.5):
        i = round((beat - 0.012) * SR)  # 12 ms ahead of the grid
        n = np.arange(2000) / SR
        drums[i : i + 2000] += 0.6 * np.exp(-n * 150) * np.cos(2 * np.pi * 2500 * n)
    tone = 0.2 * np.sin(2 * np.pi * 110 * t)
    gone = np.where(t < seconds / 2, tone, 0)
    made = {"drums": drums, "bass": gone, "vocals": 0 * tone, "other": tone}
    return {name: np.stack([x, x]).astype(np.float32) for name, x in made.items()}


def test_split_is_cached_and_not_repeated(tmp_path, monkeypatch):
    song = tmp_path / "song.wav"
    sf.write(song, np.random.default_rng(1).normal(0, 0.1, (48_000, 2)), 48_000)
    calls = []

    def fake(audio):
        calls.append(audio.shape)
        return {name: audio / 4 for name in stems.NAMES}

    monkeypatch.setattr(stems, "_split", fake)
    first = stems.separate(song)
    assert calls == [(2, SR)]  # resampled to the model's rate
    assert first.vocals and sf.info(first.vocals).samplerate == SR
    assert stems.separate(song) == first and len(calls) == 1


def test_a_killed_run_leaves_nothing_half_done(tmp_path, monkeypatch):
    real = sf.write

    def dies(path, *args, **kwargs):
        if "vocals" in str(path):
            raise KeyboardInterrupt
        return real(path, *args, **kwargs)

    monkeypatch.setattr(sf, "write", dies)
    with pytest.raises(KeyboardInterrupt):
        stems._write(TID, parts())
    assert not stems.stems_ready(TID)
    assert stems.load_stems(TID).drums is None
    assert list(stems.stems_folder(TID).parent.iterdir()) == []
    monkeypatch.setattr(sf, "write", real)
    stems._write(TID, parts())
    assert stems.stems_ready(TID)


def test_levels_say_where_a_stem_plays():
    stems._write(TID, parts())
    levels = stems.stem_levels(TID)
    half = 4 * stems.LEVEL_RATE
    assert np.mean(levels["bass"][: half - 5]) == pytest.approx(100, abs=10)
    assert max(levels["bass"][half + 5 :]) == 0 and max(levels["vocals"]) == 0
    assert np.mean(levels["other"]) == pytest.approx(100, abs=8)
    assert stems.stem_levels(TID) == levels
    assert stems.stem_levels("0" * 16) == {}


def test_hits_are_timed_to_a_few_ms():
    hits = np.array(stems.hit_times_ms(parts()["drums"].T, SR))
    off = hits - np.round(hits / 500) * 500
    assert len(hits) == 15
    assert stems.usual_offset_ms(off) == pytest.approx(-12, abs=3)
    assert stems.usual_offset_ms(off[:4]) is None


def test_the_library_is_told(tmp_path):
    from dj.config import load_config

    path = load_config().db_path
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE tracks (id TEXT PRIMARY KEY, stems_ready INTEGER)")
        db.execute("INSERT INTO tracks VALUES (?, 0)", (TID,))
    db.close()
    stems._mark_ready(TID)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT stems_ready FROM tracks").fetchone() == (1,)
    db.close()


def test_pitch_rank_finds_the_shift_that_fits():
    """Heard in sample 7: voices moved up or down to fit sounded forced. So it asks how well no shift does."""
    seconds = 8.0
    t = np.arange(round(seconds * SR)) / SR

    def chord(*midi):
        return sum(0.1 * np.sin(2 * np.pi * 440 * 2 ** ((m - 69) / 12) * t) for m in midi).astype(np.float32)

    made = parts(seconds)
    made["other"] = np.stack([chord(57, 60, 64)] * 2)  # A minor
    ranks = {}
    for shift in (0, 1, 6):
        made["vocals"] = np.stack([chord(69 + shift, 72 + shift, 76 + shift)] * 2)
        tid = f"{shift}" * 16
        stems._write(tid, made)
        notes = stems.pitch_classes(tid)
        ranks[shift] = stems.pitch_rank(*(np.sum(notes[x], axis=0) for x in ("voice", "backing")))
    assert ranks[0] == 1 and ranks[1] > 3 and ranks[6] > 3
    assert stems.pitch_classes("0" * 16) == stems.pitch_classes("0" * 16)
    assert stems.pitch_rank(np.zeros(12), np.arange(12)) == 12  # nothing to go by is a no


def die_on_bad(path, tid, words, threads):
    if "bad" in path.name:
        os._exit(3)
    return "fine"


def test_a_dead_worker_only_loses_its_own_song(tmp_path, monkeypatch, capsys):
    for i, name in enumerate(["a", "bad", "c", "d"]):
        sf.write(tmp_path / f"{name}.wav", np.full((4800, 2), i / 10), 48_000)
    monkeypatch.setattr(stems, "_one", die_on_bad)
    stems.separate_folder(tmp_path, workers=2, threads=1)
    said = capsys.readouterr().out
    assert said.count("fine") == 3 and "bad.wav: FAILED: BrokenProcessPool" in said


def test_two_passes_split_a_song_once(tmp_path, monkeypatch):
    song = tmp_path / "song.wav"
    sf.write(song, np.zeros((48_000, 2)) + 0.1, 48_000)
    calls = []

    def slow(audio):
        calls.append(1)
        time.sleep(0.5)
        return {name: audio / 4 for name in stems.NAMES}

    monkeypatch.setattr(stems, "_split", slow)
    with ThreadPoolExecutor(3) as pool:
        made = list(pool.map(stems.separate, [song] * 3))
    assert len(calls) == 1 and made[0] == made[1] == made[2] and made[0].drums


def test_a_killed_owner_lets_go_of_the_lock():
    code = (
        "import os; from dj.analysis.stems import song_lock\n"
        f"with song_lock('{TID}', 'stems'):\n    print('got it', flush=True); os._exit(1)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert "got it" in done.stdout
    begun = time.perf_counter()
    with stems.song_lock(TID, "stems"):
        assert time.perf_counter() - begun < 2


def test_a_pass_that_knows_no_lock_finished_first(monkeypatch):
    """The older version may write the same song. What it finished is left alone."""
    stems._write(TID, parts())
    before = os.stat(stems.stems_folder(TID) / "drums.flac").st_mtime_ns
    monkeypatch.setattr(sf, "write", lambda *_a, **_kw: pytest.fail("already finished"))
    stems._write(TID, parts())
    assert os.stat(stems.stems_folder(TID) / "drums.flac").st_mtime_ns == before


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows holds on to open files")
def test_finished_stems_survive_while_one_is_open(monkeypatch, capsys):
    monkeypatch.setattr(stems, "HELD_TRIES", 2)
    stems._write(TID, parts())
    with open(stems.stems_folder(TID) / "bass.flac", "rb"):
        stems._write(TID, parts(), force=True)
        assert stems.stems_ready(TID)
    assert "Kept the old stems" in capsys.readouterr().err
    assert [p.name for p in stems.stems_folder(TID).parent.iterdir()] == ["stems"]


def test_a_failed_swap_puts_the_old_stems_back(monkeypatch):
    stems._write(TID, parts())
    real = stems._rename
    monkeypatch.setattr(stems, "_rename", lambda old, new: ".tmp" not in old.name and real(old, new))
    with pytest.raises(PermissionError):
        stems._write(TID, parts(), force=True)
    assert stems.stems_ready(TID)


def test_leftovers_go_only_when_nobody_can_own_them():
    stems._write(TID, parts())
    home = stems.stems_folder(TID).parent
    dead = home / "stems.2147483647.ab.tmp"
    old_style, live = home / "stems.ab.tmp", home / f"stems.{os.getpid()}.cd.tmp"
    for folder in (dead, old_style, live):
        folder.mkdir()
        os.utime(folder, (time.time() - 2 * 86400,) * 2)
    stems._sweep(TID)
    assert not dead.exists() and live.exists()
    assert old_style.exists()  # may belong to a running older pass
    os.rename(stems.stems_folder(TID), dead.with_suffix(".old"))  # killed between the two renames
    stems._sweep(TID)
    assert stems.stems_ready(TID)


def test_a_held_backup_survives_recovery(monkeypatch):
    stems._write(TID, parts())
    final = stems.stems_folder(TID)
    backup = final.with_name("stems.2147483647.ab.old")
    final.rename(backup)
    monkeypatch.setattr(stems, "_rename", lambda *_: False)
    stems._sweep(TID)
    assert (backup / "bass.flac").exists()
