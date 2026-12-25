"""Audio to Measurements (slow, cached), and Measurements to Analysis (instant).

Splitting them means a grid nudge re-derives bars, phrases and sections without running a model again.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from dj.analysis import beats as detector
from dj.analysis import features, grid, structure
from dj.analysis.decode import ANALYSIS_SR, integrated_lufs, read_audio, side_signal, to_mono
from dj.contracts import Analysis, GridOverride, MusicalKey, Section, TimeSpan, Waveform

TARGET_LUFS = -14.0
SILENCE = 10 ** (-50 / 20)
WAVEFORM_BINS = 2000


@dataclass
class Measurements:
    duration_s: float
    beats: np.ndarray
    strength: np.ndarray  # downbeat probability per beat
    phase: int  # voted index of the first downbeat, 0..3
    bpm: float
    bpm_confidence: float
    frames: features.Frames
    loudness_lufs: float


def measure(path: Path) -> tuple[Measurements, np.ndarray]:
    """Everything that needs the audio. Also returns the mono signal for the waveform."""
    audio, rate = read_audio(path)
    lufs = integrated_lufs(audio, rate)
    mono = to_mono(audio, rate)
    side = side_signal(audio, rate)
    duration = len(audio) / rate
    del audio

    loud = np.flatnonzero(np.abs(mono) > SILENCE)
    if len(loud) == 0:
        raise ValueError(f"{path} is silent")
    raw, probability = detector.detect(mono, ANALYSIS_SR)
    fitted = grid.build_grid(raw, loud[0] / ANALYSIS_SR, loud[-1] / ANALYSIS_SR)
    fitted = grid.fold_tempo(fitted, detector.strength_at(probability, fitted.beats))
    strength = detector.strength_at(probability, fitted.beats)
    times = fitted.beats + grid.onset_offset(mono, ANALYSIS_SR, fitted.beats)
    # Allow 5 ms of fitting error at the start; a beat in the last 5 ms has nothing left to play.
    inside = (times >= -0.005) & (times < duration - 0.005)
    times, strength = np.clip(times[inside], 0, None), strength[inside]
    phase, margin = grid.vote_bar_phase(strength)
    measured = Measurements(
        duration_s=duration,
        beats=times,
        strength=strength,
        phase=phase,
        bpm=fitted.bpm,
        # A close bar-position vote means the grid may be a beat or two out. A near tie means 4/4
        # doesn't fit at all (3/4, say), so that falls away steeply.
        bpm_confidence=fitted.confidence * min(1.0, 0.5 + margin, 0.2 + 4 * margin),
        frames=features.extract(mono, side, ANALYSIS_SR),
        loudness_lufs=lufs,
    )
    return measured, mono


def assemble(
    track_id: str,
    version: int,
    m: Measurements,
    override: GridOverride | None,
    ones: np.ndarray | None = None,
) -> Analysis:
    """`ones` are the indexes of the beats that start a bar, where they are given (override.py) and not
    every fourth beat from `m.phase`."""
    times, strength, phase = m.beats, m.strength, m.phase
    chosen: int | None = None  # the bar the user says starts a phrase
    if override is not None:
        if not 0 <= override.downbeat_index < len(times):
            raise ValueError("Downbeat index outside detected grid")
        times = times + override.offset_s
        # A beat nudged just before zero is clamped, not dropped, so beat indexes don't move.
        first = int(np.sum(times < -30.0 / m.bpm))
        while first + 1 < len(times) and times[first + 1] <= 0:
            first += 1
        chosen, phase = divmod(override.downbeat_index - first, grid.BEATS_PER_BAR)
        inside = times[first:] < m.duration_s
        times, strength = np.maximum(times[first:][inside], 0), strength[first:][inside]
    bar_beats = np.arange(phase, len(times), grid.BEATS_PER_BAR) if ones is None else ones
    downbeats = times[bar_beats]
    if len(downbeats) == 0:
        raise ValueError("The grid has no downbeats")
    bar = grid.BEATS_PER_BAR * 60.0 / m.bpm
    edges = np.append(downbeats, min(m.duration_s, downbeats[-1] + bar))
    bars = len(downbeats)

    energy = structure.energy_per_bar(m.frames, edges)
    descriptions = structure.bar_features(m.frames, edges)
    loud = structure.per_bar(m.frames.rms, m.frames.rate, edges)
    present = loud >= 0.3 * np.median(loud)
    marked = present & (strength[bar_beats] >= 0.3)
    if chosen is None:
        anchor = int(np.argmax(marked if marked.any() else present))
    else:
        anchor = chosen
    changes = structure.boundaries(descriptions, anchor)

    starts = [0, *changes]
    labels = structure.label_sections(descriptions, energy, starts)
    times_at = [0.0, *(float(downbeats[i]) for i in changes), m.duration_s]
    sections = [
        Section(start=round(a, 4), end=round(b, 4), label=label)
        for a, b, label in zip(times_at[:-1], times_at[1:], labels, strict=True)
    ]

    spans = features.vocal_spans(m.frames.vocal, m.frames.rate, m.duration_s)
    spans = [(a, b) for a, b in ((round(x, 4), round(y, 4)) for x, y in spans) if a < b]
    gain = 0.0 if m.loudness_lufs <= -70 else min(12.0, TARGET_LUFS - m.loudness_lufs)
    camelot, name, confidence = features.estimate_key(m.frames.chroma.mean(axis=1))
    return Analysis(
        track_id=track_id,
        version=version,
        bpm=round(m.bpm, 2),
        bpm_confidence=round(float(np.clip(m.bpm_confidence, 0, 1)), 3),
        beats=[round(float(t), 4) for t in times],
        downbeats=[round(float(t), 4) for t in downbeats],
        phrases=structure.phrases(bars, anchor, changes),
        sections=sections,
        energy_per_bar=[round(float(e), 3) for e in energy],
        vocal_spans=_spans(spans),
        vocal_free=_spans(features.gaps_between(spans, round(m.duration_s, 4))),
        vocal_confidence=features.VOCAL_CONFIDENCE,
        key=MusicalKey(camelot=camelot, name=name, confidence=round(confidence, 3)),
        loudness_lufs=round(m.loudness_lufs, 2),
        gain_db_to_target=round(gain, 2),
        grid_override=override,
    )


def _spans(spans: list[tuple[float, float]]) -> list[TimeSpan]:
    return [TimeSpan(start=a, end=b) for a, b in spans]


def make_waveform(track_id: str, version: int, mono: np.ndarray, bins: int) -> Waveform:
    """Peak per equal time slice, and the same for what's left under 200 Hz, on one scale."""
    from scipy.signal import butter, sosfiltfilt

    low = sosfiltfilt(butter(4, 200, fs=ANALYSIS_SR, output="sos"), mono)
    edges = np.linspace(0, len(mono), bins + 1).astype(int)

    def peaks(signal: np.ndarray) -> np.ndarray:
        level = np.abs(signal)
        return np.array(
            [level[a : max(b, a + 1)].max(initial=0.0) for a, b in zip(edges[:-1], edges[1:], strict=True)]
        )

    full = peaks(mono)
    top = max(float(full.max()), 1e-9)
    return Waveform(
        track_id=track_id,
        version=version,
        duration_s=round(len(mono) / ANALYSIS_SR, 4),
        peaks=[round(float(v), 4) for v in np.clip(full / top, 0, 1)],
        low=[round(float(v), 4) for v in np.clip(peaks(low) / top, 0, 1)],
    )
