import subprocess
from pathlib import Path

import numpy as np
import pytest
from click_songs import click_song

from dj import analysis as job_a
from dj.config import load_config
from dj.engine import tracks

TID = "a" * 16


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / "none.env"))
    config = load_config()
    config.track_cache(TID).mkdir(parents=True)

    def write(version: int) -> None:
        found = click_song(100, 20, tid=TID).analysis.model_copy(update={"version": version})
        (config.track_cache(TID) / "analysis.json").write_text(found.model_dump_json(), encoding="utf-8")

    return config, write


def test_only_a_current_analysis_is_used(cache):
    config, write = cache
    assert tracks.cached_analysis(config, TID) is None
    write(job_a.ANALYSIS_VERSION - 1)
    assert tracks.cached_analysis(config, TID) is None
    write(job_a.ANALYSIS_VERSION)
    assert tracks.cached_analysis(config, TID).bpm == 100
    (config.track_cache(TID) / "analysis.json").write_text("{", encoding="utf-8")
    assert tracks.cached_analysis(config, TID) is None


def test_an_outdated_analysis_is_redone_in_its_own_process(cache, monkeypatch):
    config, write = cache
    write(job_a.ANALYSIS_VERSION - 1)
    commands = []

    def run(command, **_):
        commands.append(command)
        write(job_a.ANALYSIS_VERSION)
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(tracks.subprocess, "run", run)
    assert tracks.get_analysis(config, TID, Path("song.opus")).version == job_a.ANALYSIS_VERSION
    assert len(commands) == 1 and commands[0][-2:] == ["analyze", "song.opus"]


def test_stem_cache_keeps_the_pair_within_budget(cache, monkeypatch):
    calls = []

    def decode(path):
        calls.append(path)
        return np.ones((10, 2), dtype=np.float32)

    monkeypatch.setattr("dj.engine.audio.read_audio", decode)
    store = tracks.StemStore(cache[0], limit=160)
    for _ in range(27):
        assert not store("a", "drums").flags.writeable
        store("b", "bass")
    assert len(calls) == 2
    store("c", "drums")
    assert store.held_bytes == 160
    store.keep("a", "c")
    assert store.held_bytes == 80
    store("a", "drums")
    assert len(calls) == 4
