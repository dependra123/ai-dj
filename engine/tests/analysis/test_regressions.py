"""Boundary and timing regressions using known beat times, without model inference."""

import shutil
import subprocess

import numpy as np
import pytest
import soundfile as sf

from dj.analysis import analyze, beats, grid, loudness, pipeline
from dj.analysis.decode import integrated_lufs
from dj.analysis.features import Frames


@pytest.fixture
def measured():
    frames = Frames(np.ones(400), np.zeros(400), np.ones((12, 400)), np.ones((13, 400)), np.zeros(400), 10)
    return pipeline.Measurements(
        40, np.arange(0.1, 40, 0.5), np.tile([1, 0, 0, 0], 20), 0, 120, 1, frames, -16
    )


@pytest.mark.parametrize("meter", [4, 3])
def test_four_minute_grid(monkeypatch, measured, meter):
    raw = np.arange(0, 240, 0.5)
    probability = np.zeros(240 * 50)
    probability[::25 * meter] = 1
    audio = np.ones((240 * 22050, 1), dtype=np.float32)
    monkeypatch.setattr(pipeline, "read_audio", lambda path: (audio, 22050))
    monkeypatch.setattr(pipeline, "integrated_lufs", lambda *args: -14)
    monkeypatch.setattr(beats, "detect", lambda *args: (raw, probability))
    monkeypatch.setattr(pipeline.features, "extract", lambda *args: measured.frames)
    m, _ = pipeline.measure(None)
    if meter == 3:
        assert m.bpm_confidence < 0.3
    else:
        assert m.phase == 0
        assert m.beats == pytest.approx(raw, abs=0.001)


@pytest.mark.parametrize("split", [100, 320])
def test_tempo_switch(split):
    raw = np.r_[np.arange(split) * 0.5, split * 0.5 + np.arange(101) * 0.8]
    result = grid.build_grid(raw, 0, raw[-1])
    assert not result.constant and result.confidence < 0.5
    assert result.beats == pytest.approx(raw)


def test_isolated_gap_after_switch():
    raw = np.r_[np.arange(0, 160, 0.5), np.arange(160, 240, 0.8)]
    result = grid.build_grid(np.delete(raw, 350), 0, 240)
    assert result.beats == pytest.approx(raw)


def test_surround_loudness(tmp_path):
    path = tmp_path / "surround.wav"
    audio = np.zeros((48000, 6))
    audio[:, 5] = 0.5 * np.sin(np.arange(48000) * np.pi / 24)
    sf.write(path, audio, 48000, format="WAVEX")
    assert loudness(path) == pytest.approx(-7.57, abs=0.02)
    audio[:, 3] = audio[:, 5]  # LFE must not affect loudness
    sf.write(path, audio, 48000, format="WAVEX")
    assert loudness(path) == pytest.approx(-7.57, abs=0.02)


def test_short_loudness():
    audio = 0.5 * np.sin(np.arange(21600)[:, None] * np.pi / 24)
    assert integrated_lufs(audio, 48000) == pytest.approx(-9.07, abs=0.02)


@pytest.mark.parametrize(("lufs", "gain"), [(-70, 0), (-54, 12), (-9, -5)])
def test_safe_gain(measured, lufs, gain):
    measured.loudness_lufs = lufs
    assert pipeline.assemble("a" * 16, 1, measured, None).gain_db_to_target == gain


@pytest.mark.parametrize("duration", [217.9335, 181.5735])
def test_exact_vocal_partition(measured, duration):
    measured.duration_s = duration
    measured.frames.vocal[10:22] = 1
    result = pipeline.assemble("a" * 16, 1, measured, None)
    spans = sorted(result.vocal_free + result.vocal_spans, key=lambda s: s.start)
    assert spans[0].start == 0
    assert [s.end for s in spans] == [s.start for s in spans[1:]] + [duration]
    assert result.sections[-1].end == duration


@pytest.mark.parametrize(
    ("suffix", "surround", "lfe"), [("flac", 5, 3), ("ogg", 4, 5)]  # Vorbis order puts the LFE last
)
def test_surround_order(tmp_path, suffix, surround, lfe):
    path = tmp_path / f"surround.{suffix}"
    audio = np.zeros((48000, 6))
    audio[:, surround] = audio[:, lfe] = 0.5 * np.sin(np.arange(48000) * np.pi / 24)
    sf.write(path, audio, 48000)
    assert loudness(path) == pytest.approx(-7.57, abs=0.2)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_surround_through_ffmpeg(tmp_path):
    wav, m4a = tmp_path / "surround.wav", tmp_path / "surround.m4a"
    audio = np.zeros((48000, 6))
    audio[:, 5] = 0.5 * np.sin(np.arange(48000) * np.pi / 24)
    sf.write(wav, audio, 48000, format="WAVEX")
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), str(m4a)], check=True)
    assert loudness(m4a) == pytest.approx(-7.57, abs=0.3)


def test_silent_file(tmp_path):
    path = tmp_path / "silent.wav"
    sf.write(path, np.zeros(22050), 22050)
    assert loudness(path) == -70
    with pytest.raises(ValueError, match="silent"):
        analyze(path)
