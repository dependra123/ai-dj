"""Every test here runs against a throwaway cache, so nothing touches the real one."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from dj.analysis import beats

SR = 44_100


@pytest.fixture(autouse=True)
def private_data(tmp_path, monkeypatch):
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / "no.env"))


def _write_clicks(path: Path, bpm: float = 120.0, seconds: float = 40.0, first: float = 0.5) -> Path:
    """A loud click on beat 1 and a quiet one on 2, 3 and 4."""
    audio = np.zeros(int(seconds * SR))
    t = np.arange(int(0.05 * SR)) / SR
    click = np.cos(2 * np.pi * 1000 * t) * np.exp(-t * 90)
    for i, at in enumerate(np.arange(first, seconds - 0.1, 60 / bpm)):
        start = round(at * SR)
        audio[start : start + len(click)] += click * (0.8 if i % 4 == 0 else 0.3)
    sf.write(path, audio, SR, subtype="PCM_16")
    return path


@pytest.fixture
def click_track():
    return _write_clicks


@pytest.fixture
def fake_model(monkeypatch):
    """Stands in for beat_this: 120 BPM from 0.5 s, read to the nearest 20 ms, downbeat every 4th."""
    calls: list[int] = []

    def detect(mono, rate):
        calls.append(1)
        times = np.arange(0.52, len(mono) / rate - 0.1, 0.5)
        probability = np.zeros(int(len(mono) / rate * beats.FRAMES_PER_S) + 1)
        probability[np.round(times[0::4] * beats.FRAMES_PER_S).astype(int)] = 0.9
        return times, probability

    monkeypatch.setattr(beats, "detect", detect)
    return calls
