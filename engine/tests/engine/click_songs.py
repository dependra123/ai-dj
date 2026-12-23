"""Click songs with a known grid. The channel says which song a click belongs to."""

from __future__ import annotations

import numpy as np
from scipy.signal import fftconvolve

from dj.contracts import Analysis, MusicalKey, Section, TimeSpan, Track
from dj.engine.dsp import SR
from dj.engine.tracks import Song, load_song


def click_song(
    bpm: float, seconds: float = 100.0, first: float = 0.5, channel: int | None = None, tid: str = "a" * 16,
    vocals: list[tuple[float, float]] | None = None, confidence: float = 1.0, tone: float | None = None,
) -> Song:  # fmt: skip
    beats = np.arange(first, seconds - 0.2, 60 / bpm)
    audio = np.zeros((round(seconds * SR), 2), dtype=np.float32)
    if tone is None:
        t = np.arange(1200) / SR
        click = (0.5 * np.cos(2 * np.pi * 1500 * t) * np.exp(-t * 200)).astype(np.float32)
        for beat in beats:
            at = round(beat * SR)
            audio[at : at + len(click)] += click[:, None]
    else:
        audio += (0.3 * np.sin(2 * np.pi * tone * np.arange(len(audio)) / SR)).astype(np.float32)[:, None]
    if channel is not None:
        audio[:, 1 - channel] = 0
    downbeats = beats[::4].tolist()
    analysis = Analysis(
        track_id=tid, version=1, bpm=bpm, bpm_confidence=1, beats=beats.tolist(), downbeats=downbeats,
        phrases=list(range(0, len(downbeats), 8)), sections=[Section(start=0, end=seconds, label="unknown")],
        energy_per_bar=[0.5] * len(downbeats),
        vocal_spans=[TimeSpan(start=s, end=e) for s, e in vocals or []], vocal_free=[],
        vocal_confidence=confidence, key=MusicalKey(camelot="8A", name="A minor", confidence=1),
        loudness_lufs=-14, gain_db_to_target=0,
    )  # fmt: skip
    track = Track(
        id=tid, path=f"{tid}.wav", title=f"Click {bpm}", artist="Test", album="", duration_s=seconds,
        sample_rate=SR, added_at="",
    )  # fmt: skip
    return load_song(track, analysis, audio)


def click_times(channel: np.ndarray, level: float = 0.1) -> np.ndarray:
    """Start of every click in seconds, by matched filter. level is relative to a click at full volume."""
    t = np.arange(1200) / SR
    template = np.exp(2j * np.pi * 1500 * t - t * 200)
    match = np.abs(fftconvolve(channel, np.conj(template)[::-1]))[len(template) - 1 :]
    match /= 0.25 * (np.abs(template) ** 2).sum()
    starts: list[float] = []
    reach = round(0.1 * SR)
    for i in range(0, len(match), reach):
        at = i + int(np.argmax(match[i : i + reach]))
        around = match[max(0, at - reach) : at + reach]
        if match[at] > level and match[at] == around.max() and at > 0:
            starts.append(at / SR)
    return np.array(starts)
