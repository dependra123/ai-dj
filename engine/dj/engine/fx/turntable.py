"""What hands do to a record: spin it back, or stop the platter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from dj.engine.fx.common import edge, read_at

if TYPE_CHECKING:
    from dj.engine.transitions import FxContext


@dataclass(frozen=True)
class Backspin:
    """Plays backwards from the end of what it is given, fast at first and falling in pitch.

    Give it at least `source_beats(beats)` beats that end where the spin starts.
    """

    fast: float = 3.2
    slow: float = 0.5
    end_gain: float = 1.0

    def source_beats(self, beats: float) -> float:
        return beats * (self.fast + self.slow) / 2 + 0.25

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        frames = fx.frames_out
        speed = np.linspace(self.fast, self.slow, frames)
        speed *= np.minimum(1, np.arange(frames) / (fx.sample_rate / 60))  # the hand takes 17 ms to grab it
        spun = edge(read_at(audio, len(audio) - 1 - np.cumsum(speed)), fx.sample_rate)
        return spun * np.linspace(1, self.end_gain, frames, dtype=np.float32)[:, None]


@dataclass(frozen=True)
class Brake:
    """The platter slows to a stop. Give it as many beats as it lasts."""

    curve: float = 0.8

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        speed = np.linspace(1, 0, fx.frames_out) ** self.curve
        # The first frame is the first one asked for, so it joins on from the untouched song.
        return edge(read_at(audio, np.cumsum(speed) - speed[0]), fx.sample_rate, start_ms=0, end_ms=20)
