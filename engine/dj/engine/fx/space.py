"""Reverb, backwards."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from dj.engine.fx.common import board, edge, fit, tilt

if TYPE_CHECKING:
    from dj.engine.transitions import FxContext


@dataclass(frozen=True)
class ReverseSwell:
    """A line's own reverb backwards, pulling into its first word. Give it the first beat of the line.

    The clip has to end exactly where that word starts.
    """

    level: float = 0.4

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        from pedalboard import Reverb

        frames = fx.frames_out
        padded = np.concatenate([audio[::-1], np.zeros((frames, 2), np.float32)])
        wet = board(padded, [Reverb(room_size=0.95, wet_level=1.0, dry_level=0.0)], fx.sample_rate)
        swell = tilt(fit(wet[len(audio) :], frames)[::-1], 300, True, fx.sample_rate)
        swell = swell / max(1e-6, float(np.abs(swell).max())) * self.level
        rise = np.linspace(0, 1, frames, dtype=np.float32)[:, None] ** 1.5
        return edge(swell * rise, fx.sample_rate)
