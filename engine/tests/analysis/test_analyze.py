"""The whole path on a short click track, with a stand-in for the beat model."""

import shutil
import subprocess

import numpy as np
import pytest

from dj.analysis import analyze, analyze_many, load_cached, loudness, set_grid_override, waveform
from dj.config import load_config
from dj.contracts import Analysis
from dj.files import track_id


def test_analysis_is_complete_and_cached(tmp_path, click_track, fake_model):
    song = click_track(tmp_path / "click.wav")
    result = analyze(song)
    assert result.track_id == track_id(song)
    assert result.bpm == pytest.approx(120.0, abs=0.01)
    assert np.abs(np.array(result.downbeats) - (0.5 + 2.0 * np.arange(len(result.downbeats)))).max() < 0.01
    assert result.phrases == [0, 8, 16]
    assert len(result.energy_per_bar) == len(result.downbeats)
    assert result.sections[0].start == 0 and result.sections[-1].end == pytest.approx(40.0)
    assert result.vocal_spans == [] and result.vocal_confidence < 0.5
    assert result.gain_db_to_target == pytest.approx(min(12, -14 - result.loudness_lufs), abs=0.01)
    folder = load_config().track_cache(result.track_id)
    assert {p.name for p in folder.iterdir()} == {
        "analysis.json", "waveform.json", "measurements.npz", "analysis.lock"
    }

    assert analyze(song) == result
    assert waveform(song).track_id == result.track_id
    assert len(fake_model) == 1
    assert analyze(song, force=True) == result
    assert len(fake_model) == 2


def test_waveform(tmp_path, click_track, fake_model):
    song = click_track(tmp_path / "click.wav")
    wave = waveform(song)
    assert len(wave.peaks) == len(wave.low) == 2000
    assert wave.duration_s == pytest.approx(40.0)
    assert max(wave.peaks) == 1.0 and 0 <= max(wave.low) <= 1.0
    assert len(waveform(song, bins=100).peaks) == 100
    assert len(waveform(song).peaks) == 2000
    assert not fake_model  # drawing a track needs no model


def test_grid_override_survives_reanalysis(tmp_path, click_track, fake_model):
    song = click_track(tmp_path / "click.wav")
    before = analyze(song)
    after = set_grid_override(before.track_id, 0.1, 2)
    assert after.grid_override is not None and after.grid_override.offset_s == 0.1
    assert after.beats[0] == pytest.approx(before.beats[0] + 0.1, abs=1e-3)
    assert after.downbeats[0] == pytest.approx(before.beats[2] + 0.1, abs=1e-3)
    assert len(fake_model) == 1
    assert analyze(song, force=True) == after
    # A second nudge replaces the first instead of adding to it.
    assert set_grid_override(before.track_id, 0.0, 0).downbeats == before.downbeats
    with pytest.raises(LookupError):
        set_grid_override("0" * 16, 0.0, 0)


def test_broken_cache_is_redone(tmp_path, click_track, fake_model):
    song = click_track(tmp_path / "click.wav")
    result = analyze(song)
    (load_config().track_cache(result.track_id) / "analysis.json").write_text("{", encoding="utf-8")
    assert load_cached(result.track_id) is None
    assert analyze(song) == result


def test_analyze_many_reports_bad_files_and_carries_on(tmp_path, click_track, fake_model, capsys):
    good = click_track(tmp_path / "one.wav")
    copy = tmp_path / "copy.wav"
    shutil.copy(good, copy)
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"not audio")
    results = analyze_many([good, copy, bad, tmp_path / "gone.wav"], workers=1)
    assert [r.analysis is not None for r in results] == [True, True, False, False]
    assert results[2].error and results[3].error
    assert len(fake_model) == 1
    out = capsys.readouterr()
    assert "4/4" in out.err and "one.wav" in out.out and "FAILED" in out.out
    again = analyze_many([good], workers=4, quiet=True)
    assert again[0].cached and len(fake_model) == 1


def test_loudness(tmp_path, click_track):
    assert -40 < loudness(click_track(tmp_path / "click.wav")) < -5


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_ffmpeg_fallback_reads_m4a(tmp_path, click_track, fake_model):
    wav = click_track(tmp_path / "click.wav", seconds=20)
    m4a = tmp_path / "click.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), str(m4a)], check=True)
    result = analyze(m4a)
    assert isinstance(result, Analysis)
    assert result.sections[-1].end == pytest.approx(20.0, abs=0.1)
