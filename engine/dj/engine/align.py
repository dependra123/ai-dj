"""Line up the drums, not just the beat grids.

A detected grid can sit several ms off the kicks, by a different amount in each song. Before a beatmatched
overlap this compares where the hits really fall inside the beat and moves the incoming cue to match.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from scipy.signal import butter, sosfilt

from dj.engine.dsp import SR
from dj.engine.stretch import slice_padded
from dj.engine.transitions import Side, TransitionContext

HOP = 48  # 1 ms
REACH_MS = 20
BAND = (1_500, 8_000)  # kick click, snare and hats: sharp enough to time. Bass onsets are too soft
SURE = 0.4  # correlation the two drum patterns need before we trust the answer
BETTER = 0.05  # and how much it must beat leaving things alone


def _hits(audio: np.ndarray, side: Side, beats: int, bins: int) -> np.ndarray:
    """Average onset strength over one plan beat, `bins` wide, starting on the grid, mean removed."""
    beat_frames = side.fold * 60 / side.bpm * SR
    lead = SR // 4
    start = round(side.cue_s * SR) - lead
    mono = slice_padded(audio, start, lead + round((beats + 1) * beat_frames)).mean(axis=1)
    band = np.abs(sosfilt(butter(2, BAND, "band", fs=SR, output="sos"), mono))
    level = np.convolve(band[: len(band) // HOP * HOP].reshape(-1, HOP).mean(axis=1), np.ones(4) / 4)
    rise = np.maximum(np.diff(np.log(level + 1e-3)), 0)
    at = (lead + (np.arange(beats * bins) / bins) * beat_frames) / HOP
    beat = np.interp(at, np.arange(len(rise)), rise).reshape(beats, bins).mean(axis=0)
    return np.asarray(beat - beat.mean())


def drum_lag_ms(ctx: TransitionContext, audio_a: np.ndarray, audio_b: np.ndarray, beats: int = 64) -> float:
    """How late the incoming drums would be if both grids were trusted. 0 when the patterns don't agree."""
    bins = round(60 / ctx.out.bpm * 1000)
    a, b = _hits(audio_a, ctx.out, beats, bins), _hits(audio_b, ctx.in_, beats, bins)
    size = float(np.sqrt((a**2).sum() * (b**2).sum())) + 1e-9
    lags = np.arange(-REACH_MS, REACH_MS + 1)
    score = np.array([(a * np.roll(b, -lag)).sum() / size for lag in lags])
    best = int(np.argmax(score))
    if score[best] < SURE or score[best] < score[REACH_MS] + BETTER or best in (0, len(lags) - 1):
        return 0.0
    return float(lags[best])


def lock_drums(
    ctx: TransitionContext, audio_a: np.ndarray, audio_b: np.ndarray
) -> tuple[TransitionContext, str]:
    """ctx with the incoming cue moved so the drums hit together, and a note saying so."""
    lag = drum_lag_ms(ctx, audio_a, audio_b)
    if lag == 0:
        return ctx, ""
    cue = max(0.0, ctx.in_.cue_s + lag / 1000 * ctx.out.bpm / ctx.in_bpm)
    return replace(ctx, in_=replace(ctx.in_, cue_s=cue)), f"moved {lag:+.0f} ms to line up the drums"
