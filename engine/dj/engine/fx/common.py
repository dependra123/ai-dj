"""Small helpers the effects share. Everything is (frames, 2) float32 at 48 kHz."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from dj.engine.transitions import FxContext

Audio = np.ndarray


def fit(audio: Audio, frames: int) -> Audio:
    """Cut or pad with silence to exactly this many frames."""
    out = np.zeros((frames, 2), dtype=np.float32)
    size = min(frames, len(audio))
    out[:size] = audio[:size]
    return out


def edge(audio: Audio, sample_rate: int, start_ms: float = 4.0, end_ms: float = 4.0) -> Audio:
    """Fade both ends so nothing clicks. Returns a copy."""
    out = np.array(audio, dtype=np.float32)
    for ms, back in ((start_ms, False), (end_ms, True)):
        size = min(len(out) // 2, round(ms / 1000 * sample_rate))
        if size:
            ramp = np.linspace(0, 1, size, dtype=np.float32)[:, None]
            if back:
                out[-size:] *= ramp[::-1]
            else:
                out[:size] *= ramp
    return out


def read_at(audio: Audio, position: np.ndarray) -> Audio:
    """The audio at fractional frame positions, silence outside it."""
    index = np.arange(len(audio))
    return np.stack(
        [np.interp(position, index, audio[:, c], left=0, right=0) for c in range(2)], axis=1
    ).astype(np.float32)


def add(out: Audio, piece: Audio, at: int, gain: float = 1.0) -> None:
    """Mix a piece in at a frame, dropping whatever falls outside."""
    first, last = max(0, at), min(len(out), at + len(piece))
    if last > first:
        out[first:last] += piece[first - at : last - at] * np.float32(gain)


def tilt(audio: Audio, hz: float, high: bool, sample_rate: int) -> Audio:
    """12 dB/oct high- or low-pass."""
    from scipy.signal import butter, sosfilt

    sos = butter(2, hz, "highpass" if high else "lowpass", fs=sample_rate, output="sos")
    return np.asarray(sosfilt(sos, audio, axis=0), dtype=np.float32)


def board(audio: Audio, effects: list[Any], sample_rate: int) -> Audio:
    """Run pedalboard effects."""
    from pedalboard import Pedalboard

    made = Pedalboard(effects)(np.ascontiguousarray(audio.T, dtype=np.float32), sample_rate)
    return np.asarray(made, dtype=np.float32).T


def loudness(audio: Audio) -> float:
    return float(np.sqrt(np.square(audio, dtype=np.float64).mean())) if len(audio) else 0.0


@dataclass(frozen=True)
class Late:
    """An effect joined after it began: made in full, then the first `skipped_s` seconds are left out."""

    fn: Callable[[Audio, FxContext], Audio]
    skipped_s: float

    def __call__(self, audio: Audio, fx: FxContext) -> Audio:
        skipped = round(self.skipped_s * fx.sample_rate)
        return self.fn(audio, replace(fx, frames_out=fx.frames_out + skipped))[skipped:]
