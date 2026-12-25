"""A beat map picked by hand goes over the measured one and comes off again without a trace."""

import json

import numpy as np
import pytest

from dj.analysis import analyze, cache, load_cached, override, pipeline, set_grid_override
from dj.analysis.features import Frames
from dj.config import load_config
from dj.files import track_id

FAST = [round(0.25 + i * 0.4, 4) for i in range(96)]  # 150 BPM where the measured map says 120


@pytest.fixture
def songs(tmp_path, monkeypatch):
    frames = Frames(np.ones(400), np.zeros(400), np.ones((12, 400)), np.ones((13, 400)), np.zeros(400), 10)
    m = pipeline.Measurements(40, np.arange(0.1, 40, 0.5), np.tile([1, 0, 0, 0], 20), 0, 120, 1, frames, -16)
    monkeypatch.setattr(pipeline, "measure", lambda p: (m, np.ones(4000)))
    paths = []
    for name in ("one.wav", "two.wav"):
        path = tmp_path / name
        path.write_bytes(name.encode())
        analyze(path)
        paths.append(path)
    return paths


def files(tid):
    where = cache.folder(tid)
    return {p.name: p.read_bytes() for p in where.iterdir() if p.suffix != ".lock"}


def wanted(tmp_path, **change):
    path = tmp_path / "map.json"
    given = {"id": "x", "bpm": 150, "beats": FAST, "downbeats": FAST[2::4], "segments": []} | change
    path.write_text(json.dumps(given), encoding="utf-8")
    return path


def test_override_replaces_the_grid_and_leaves_stored_files(songs, tmp_path):
    tid, other = (track_id(p) for p in songs)
    before, stored, neighbour = load_cached(tid), files(tid), files(other)
    data = load_config().data_dir
    assert override.main(["install", tid, str(wanted(tmp_path)), "--data", str(data)]) == 0

    found = load_cached(tid)
    assert found.bpm == 150 and found.beats == FAST and found.downbeats == FAST[2::4]
    assert found.bpm_confidence == 1.0 and len(found.energy_per_bar) == len(found.downbeats)
    assert all(0 <= p < len(found.downbeats) for p in found.phrases)
    assert found.sections[-1].end == before.sections[-1].end
    after = files(tid)
    assert after.pop(override.FILE) and after == stored
    assert files(other) == neighbour and load_cached(other).bpm == 120

    # Analysing again and nudging the grid still give the picked map, and store the measured one.
    assert analyze(songs[0], force=True).beats == FAST
    assert set_grid_override(tid, 0.01, 0).beats == FAST
    assert cache.read_model(cache.folder(tid) / "analysis.json", type(before)).bpm == 120

    assert override.main(["remove", tid, "--data", str(data)]) == 0
    assert set_grid_override(tid, 0.0, 0).beats == before.beats


def test_removing_restores_the_old_result(songs, tmp_path):
    tid = track_id(songs[0])
    before, stored = load_cached(tid), files(tid)
    data = load_config().data_dir
    override.install(data, tid, wanted(tmp_path))
    assert load_cached(tid) != before
    assert override.remove(data, tid) and not override.remove(data, tid)
    assert load_cached(tid) == before and files(tid) == stored


def test_downbeats_need_not_be_every_fourth_beat(songs, tmp_path):
    tid = track_id(songs[0])
    uneven = [FAST[i] for i in (1, 5, 7, 11, 15, 19, 23, 27)]
    override.install(load_config().data_dir, tid, wanted(tmp_path, downbeats=uneven))
    assert load_cached(tid).downbeats == uneven


@pytest.mark.parametrize("change", [{"downbeats": [0.3, 0.7]}, {"beats": FAST[::-1]}, {"bpm": 0}])
def test_a_bad_map_is_not_installed(songs, tmp_path, change):
    tid = track_id(songs[0])
    data = load_config().data_dir
    assert override.main(["install", tid, str(wanted(tmp_path, **change)), "--data", str(data)]) == 1
    assert not (cache.folder(tid) / override.FILE).exists()


def test_a_damaged_override_keeps_the_measured_map(songs):
    tid = track_id(songs[0])
    before = load_cached(tid)
    (cache.folder(tid) / override.FILE).write_text("{", encoding="utf-8")
    assert load_cached(tid) == before


def test_only_analysed_songs_and_real_ids(tmp_path):
    with pytest.raises(LookupError):
        override.install(tmp_path, "0" * 16, tmp_path / "map.json")
    with pytest.raises(ValueError):
        override.remove(tmp_path, "..")
