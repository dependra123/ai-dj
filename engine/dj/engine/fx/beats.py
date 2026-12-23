"""Beat-by-beat edits: tempo changes too big for the stretcher, and pumping with the kick."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from dj.engine.fx.common import add, edge

if TYPE_CHECKING:
    from dj.engine.transitions import FxContext


@dataclass(frozen=True)
class ChopBeats:
    """Plays each beat at its own speed but starts it when the new tempo says so. For drums.

    `starts` are seconds into the source, `at` seconds into the result. Works at any tempo, unlike the
    stretcher (0.84x to 1.18x). A chop never runs into the next source beat, which would play its kick twice.
    """

    starts: tuple[float, ...]
    at: tuple[float, ...]
    lead_s: float = 0.025  # hits sit up to 20 ms ahead of their grid, so cut before them
    beat_s: float = 0.0  # length of a source beat, when `starts` repeats one and so can't say

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        rate = fx.sample_rate
        out = np.zeros((fx.frames_out, 2), dtype=np.float32)
        apart = float(np.median(np.diff(self.starts))) if len(self.starts) > 1 else 60 / fx.bpm
        source_beat = self.beat_s or apart
        for i, (start, at) in enumerate(zip(self.starts, self.at, strict=True)):
            until = self.at[i + 1] if i + 1 < len(self.at) else fx.frames_out / rate
            length = min(until - at, source_beat)
            lead = min(self.lead_s, start, at)
            first = round((start - lead) * rate)
            chop = audio[first : first + round(length * rate)]
            add(out, edge(chop, rate, 2, 8), round((at - lead) * rate))
        return out


@dataclass(frozen=True)
class Pump:
    """Ducks the sound on every beat, as if a kick were pushing it down. Keeps the source's own speed."""

    depth: float = 0.6
    per_beat: float = 1.0  # 2 = twice a beat
    early_s: float = 0.0  # duck this much ahead of the grid, where the song's own hits are

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        beat = fx.beat_frames / self.per_beat
        phase = ((np.arange(fx.frames_out) + self.early_s * fx.sample_rate) % beat) / beat
        out = np.zeros((fx.frames_out, 2), dtype=np.float32)
        size = min(len(audio), fx.frames_out)
        out[:size] = audio[:size]
        return edge(out * (1 - self.depth * np.exp(-5 * phase))[:, None].astype(np.float32), fx.sample_rate)
