"""Exercise real cache files, including overlapping readers, writers and nudges."""

import os
import subprocess
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor

import numpy as np
import pytest

from dj.analysis import analyze, analyze_many, batch, cache, load_cached, pipeline, set_grid_override
from dj.analysis.features import Frames
from dj.files import track_id


@pytest.fixture
def song(tmp_path, monkeypatch):
    path = tmp_path / "song.wav"
    path.write_bytes(b"stub")
    frames = Frames(np.ones(400), np.zeros(400), np.ones((12, 400)), np.ones((13, 400)), np.zeros(400), 10)
    m = pipeline.Measurements(40, np.arange(0.1, 40, 0.5), np.tile([1, 0, 0, 0], 20), 0, 120, 1, frames, -16)
    monkeypatch.setattr(pipeline, "measure", lambda p: (m, np.ones(4000)))
    analyze(path)
    return path


@pytest.mark.parametrize("field,value", [("track_id", "b" * 16), ("downbeats", []), ("phrases", [999])])
def test_bad_cache_is_miss(song, field, value):
    tid = track_id(song)
    a = load_cached(tid)
    setattr(a, field, value)
    cache.write_model(cache.folder(tid) / "analysis.json", a)
    result, = analyze_many([song])
    assert not result.cached and result.analysis.track_id == tid


@pytest.mark.parametrize("index", [2, 999])
def test_version_upgrade(song, index):
    tid = track_id(song)
    a = set_grid_override(tid, 0.01, 2)
    a.version = 1
    a.grid_override.downbeat_index = index
    cache.write_model(cache.folder(tid) / "analysis.json", a)
    updated = analyze(song)
    assert updated.version > 1
    assert updated.grid_override == (a.grid_override if index == 2 else None)


def test_invalid_override(song):
    tid = track_id(song)
    with pytest.raises(ValueError):
        set_grid_override(tid, 0, 999)
    assert load_cached(tid).grid_override is None


def test_nudge_past_zero_keeps_beat_indexes(song):
    """The UI sends back an index into the beats it was given, or the one it saved."""
    tid = track_id(song)
    detected = load_cached(tid).beats
    first = set_grid_override(tid, -0.2, 1)
    assert len(first.beats) == len(detected) and first.beats[0] == 0
    assert first.downbeats[0] == first.beats[1] == 0.4
    saved = first.grid_override
    assert set_grid_override(tid, saved.offset_s, saved.downbeat_index) == first
    # More than half a beat past the start does remove one; the index still counts detected beats.
    further = set_grid_override(tid, -0.7, 3)
    assert len(further.beats) == len(detected) - 1
    assert further.downbeats[0] == pytest.approx(detected[3] - 0.7)


def test_override_picks_the_phrase_start(song):
    """Same bar lines, but the 8-bar phrases can start on any bar the user names."""
    tid = track_id(song)
    for bar in (0, 1, 5, 9):
        fixed = set_grid_override(tid, 0, 4 * bar)
        assert fixed.downbeats == load_cached(tid).downbeats
        assert fixed.phrases[0] == bar % 8 and bar in fixed.phrases


def test_table_without_downbeats(song):
    found = load_cached(track_id(song))
    found.downbeats = []
    assert "nan" in batch.table([batch.Result(song, found)])


def test_force_keeps_concurrent_nudge(song, monkeypatch):
    tid = track_id(song)
    original = pipeline.measure

    def measure(path):
        subprocess.run([sys.executable, "-c",
            f"from dj.analysis import set_grid_override; set_grid_override('{tid}', 0.05, 2)"],
            check=True, timeout=15)
        return original(path)

    monkeypatch.setattr(pipeline, "measure", measure)
    analyze(song, force=True)
    saved = load_cached(tid).grid_override
    assert saved and (saved.offset_s, saved.downbeat_index) == (0.05, 2)


def test_temp_names_unique(tmp_path):
    barrier = threading.Barrier(2)
    names = []

    def writer(i):
        def save(file):
            names.append(file.name)
            file.write(bytes([i]))
            barrier.wait(timeout=3)
        cache._write(tmp_path / "same.json", save)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(writer, [1, 2]))
    assert len(set(names)) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing rules")
def test_replace_during_read(tmp_path):
    path = tmp_path / "a.json"
    path.write_bytes(b"old")
    with path.open("rb") as reader, ThreadPoolExecutor(1) as pool:
        release = pool.submit(threading.Event().wait, 0.05)
        release.add_done_callback(lambda _: reader.close())
        cache._write(path, lambda f: f.write(b"new"))
    assert path.read_bytes() == b"new"


def test_reader_retries(song, monkeypatch):
    tid = track_id(song)
    real = open

    def busy_once(*args, **kwargs):
        monkeypatch.setattr(cache, "open", real)
        raise PermissionError("transient sharing violation")

    monkeypatch.setattr(cache, "open", busy_once, raising=False)
    assert load_cached(tid) is not None


def test_lock_timeout_and_owner_exit(tmp_path):
    with cache.track_lock(tmp_path):
        with pytest.raises(TimeoutError):
            with cache.track_lock(tmp_path, timeout=0.05):
                pytest.fail("lock acquired twice")
    subprocess.run([sys.executable, "-c",
        "import os; from pathlib import Path; from dj.analysis.cache import track_lock; "
        f"lock = track_lock(Path({str(tmp_path)!r})); lock.__enter__(); os._exit(0)"],
        check=True, timeout=10)
    with cache.track_lock(tmp_path, timeout=1):
        pass


def test_pool_limits_stay_in_workers(monkeypatch, tmp_path):
    for name in batch._THREAD_SETTINGS:
        monkeypatch.delenv(name, raising=False)

    open_pools = []

    class Pool:
        def __init__(self, workers, **kwargs):
            self.workers = workers

        def __enter__(self):
            open_pools.append(self)
            assert len(open_pools) == 1  # overlapping calls must not add up to more than 4 workers
            threading.Event().wait(0.05)
            return self

        def __exit__(self, *args):
            open_pools.remove(self)

        def submit(self, *args):
            assert all(name not in os.environ for name in batch._THREAD_SETTINGS)
            assert self.workers <= 4
            future = Future()
            future.set_result("stub")
            return future

    monkeypatch.setattr(batch, "ProcessPoolExecutor", Pool)
    jobs = [(str(i), tmp_path) for i in range(6)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda w: list(batch._run(jobs, False, w)), [2, 6]))
    assert all(len(r) == 6 for r in results)
