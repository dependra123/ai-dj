"""The beat grid: tempo fit, octave folding, bar position and timing against the audio. Pure numpy."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MIN_BPM = 70.0
MAX_BPM = 180.0
BPM_SLACK = 0.005  # half a unit at the two-decimal output precision
BEATS_PER_BAR = 4
FIT_TOLERANCE_S = 0.04
CONSTANT_SHARE = 0.85  # beats that must sit on one tempo before the song counts as constant


@dataclass
class Grid:
    beats: np.ndarray
    bpm: float
    confidence: float
    constant: bool


def build_grid(raw: np.ndarray, start_s: float, end_s: float) -> Grid:
    """Turn detected beats into a clean grid covering the audible part, start_s to end_s.

    A produced song holds one tempo, so fit it and lay the beats out evenly. That beats the model's
    20 ms frames and fills breakdowns. If one tempo doesn't explain the beats, keep them as detected
    and only patch the gaps.
    """
    raw = np.asarray(raw, dtype=float)
    if len(raw) < 8:
        raise ValueError("Too few beats found to build a grid")
    period, origin, share = _fit_constant(raw)
    if share >= CONSTANT_SHARE:
        first = int(np.ceil((start_s - origin - FIT_TOLERANCE_S) / period))
        last = int(np.floor((end_s - origin + FIT_TOLERANCE_S) / period))
        beats = origin + period * np.arange(first, last + 1)
        # A beat at zero can fit slightly early. Trim only after onset correction.
        return Grid(beats, 60.0 / period, share, True)
    beats = _patch(raw)
    period = float(np.median(np.diff(beats)))
    steady = float(np.mean(np.abs(np.diff(beats) - period) <= FIT_TOLERANCE_S))
    return Grid(beats, 60.0 / period, 0.4 * steady, False)


def _fit_constant(raw: np.ndarray) -> tuple[float, float, float]:
    """Least-squares period and origin, plus the share of beats within tolerance of them."""
    gaps = np.diff(raw)
    typical = float(np.median(gaps))
    near = gaps[np.abs(gaps - typical) <= 0.1 * typical]
    if not len(near):  # median lies between two tempo clusters
        return typical, float(raw[0]), 0.0
    period = float(np.mean(near))
    index = np.concatenate([[0], np.cumsum(np.round(gaps / period))])
    keep = np.ones(len(raw), dtype=bool)
    origin = float(np.median(raw - index * period))
    for _ in range(5):
        period, origin = (float(v) for v in np.polyfit(index[keep], raw[keep], 1))
        index = np.round((raw - origin) / period)
        inliers = np.abs(raw - origin - index * period) <= FIT_TOLERANCE_S
        if inliers.sum() < 8:
            break
        keep = inliers
    share = float(np.mean(np.abs(raw - origin - index * period) <= FIT_TOLERANCE_S))
    return period, origin, share


def _patch(raw: np.ndarray) -> np.ndarray:
    """Only fill isolated missing beats between two runs at the same tempo."""
    gaps = np.diff(raw)
    beats = [float(raw[0])]
    for i, gap in enumerate(gaps):
        if 2 <= i < len(gaps) - 2:
            nearby = gaps[[i - 2, i - 1, i + 1, i + 2]]
            period = float(nearby.mean())
            steps = round(gap / period)
            if (2 <= steps <= 4 and np.ptp(nearby) <= FIT_TOLERANCE_S
                    and abs(gap - steps * period) <= FIT_TOLERANCE_S):
                beats.extend(raw[i] + gap / steps * np.arange(1, steps))
        beats.append(raw[i + 1])
    return np.array(beats)


def fold_tempo(grid: Grid, downbeat_strength: np.ndarray) -> Grid:
    """Bring the BPM into 70..180. downbeat_strength has one value per beat in grid.beats."""
    beats, bpm, strength = grid.beats, grid.bpm, np.asarray(downbeat_strength, dtype=float)
    while bpm > MAX_BPM + BPM_SLACK:
        # Of the two ways to drop every other beat, keep the one that holds the downbeats.
        start = int(strength[1::2].sum() > strength[0::2].sum())
        beats, strength, bpm = beats[start::2], strength[start::2], bpm / 2
    while bpm < MIN_BPM - BPM_SLACK:
        doubled = np.empty(2 * len(beats) - 1)
        doubled[0::2] = beats
        doubled[1::2] = (beats[:-1] + beats[1:]) / 2
        wider = np.zeros(len(doubled))
        wider[0::2] = strength
        beats, strength, bpm = doubled, wider, bpm * 2
    return Grid(beats, min(MAX_BPM, max(MIN_BPM, bpm)), grid.confidence, grid.constant)


def vote_bar_phase(downbeat_strength: np.ndarray) -> tuple[int, float]:
    """Which beat (0..3) starts the bar, by vote over the whole track.

    Also returns the margin, 0..1: how far the winner is ahead of the runner-up.
    """
    votes = np.array([downbeat_strength[p::BEATS_PER_BAR].sum() for p in range(BEATS_PER_BAR)], float)
    order = np.argsort(votes)[::-1]
    if votes[order[0]] <= 0:
        return 0, 0.0
    return int(order[0]), float((votes[order[0]] - votes[order[1]]) / votes[order[0]])


def onset_offset(audio: np.ndarray, rate: int, beats: np.ndarray, reach_s: float = 0.035) -> float:
    """Seconds to add to the grid so it lands on the attacks in the audio.

    Looks for the sharpest rise near each beat. Returns 0 unless the beats agree with each other.
    """
    block = max(1, rate // 1000)
    count = len(audio) // block
    level = np.abs(audio[: count * block]).reshape(count, block).max(axis=1)
    rise = np.maximum(np.diff(level, prepend=0.0), 0.0)
    block_s = block / rate
    reach = round(reach_s / block_s)
    floor = 0.02 * float(level.max(initial=0.0))
    offsets = []
    for beat in beats:
        centre = round(float(beat) / block_s)
        low, high = max(0, centre - reach), min(count, centre + reach + 1)
        if high - low < 2:
            continue
        peak = low + int(np.argmax(rise[low:high]))
        if rise[peak] > floor:
            offsets.append(peak * block_s - float(beat))
    if len(offsets) < max(8, len(beats) // 4):
        return 0.0
    values = np.array(offsets)
    median = float(np.median(values))
    agreeing = float(np.mean(np.abs(values - median) <= 0.008))
    return median if agreeing >= 0.4 else 0.0
