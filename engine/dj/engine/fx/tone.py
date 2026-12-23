"""A sung note played as an instrument."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from dj.engine.fx.common import add, board, edge, fit, loudness

if TYPE_CHECKING:
    from dj.engine.transitions import FxContext

LEVEL = 0.12  # RMS every note is brought to


def _notes(audio: np.ndarray, pitches: set[int], rate: int) -> dict[int, np.ndarray]:
    from pedalboard import PitchShift

    note = audio / max(1e-5, loudness(audio)) * LEVEL
    return {p: note if p == 0 else board(note, [PitchShift(p)], rate) for p in sorted(pitches)}


@dataclass(frozen=True)
class ToneLead:
    """Give it exactly the held note. `hits` are (seconds, length, semitones) in the result."""

    hits: tuple[tuple[float, float, int], ...]
    delay_s: float
    open_from_hz: float = 700.0  # a filter opens over the whole phrase
    open_to_hz: float = 9000.0

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        from pedalboard import Chorus, Delay, HighpassFilter, Reverb

        from dj.engine import dsp

        rate = fx.sample_rate
        notes = _notes(audio, {p for _, _, p in self.hits}, rate)
        out = np.zeros((fx.frames_out, 2), dtype=np.float32)
        for at, length, pitch in self.hits:
            tone = notes[pitch][: round(length * rate)]
            decay = np.exp(-1.2 * np.arange(len(tone)) / rate)[:, None].astype(np.float32)
            add(out, edge(tone * decay, rate, 14, 14), round(at * rate))
        out = board(
            out,
            [
                HighpassFilter(180), Chorus(rate_hz=0.8, depth=0.2, mix=0.4),
                Delay(self.delay_s, 0.3, 0.22), Reverb(room_size=0.7, wet_level=0.28, dry_level=0.8),
            ],
            rate,
        )  # fmt: skip
        out = np.ascontiguousarray(out)
        blocks = (len(out) + dsp.CONTROL - 1) // dsp.CONTROL
        hz = np.geomspace(self.open_from_hz, self.open_to_hz, blocks)
        dsp.sweep(out, hz, np.ones(blocks), False, 0.8)
        return edge(out, rate, 4, 30)


@dataclass(frozen=True)
class HeldNote:
    """The same note held as long as the clip lasts: overlapping windows taken from its steady middle."""

    pitches: tuple[int, ...] = (0, 7)
    fade_in_s: float = 0.4
    fade_out_s: float = 1.2

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        from pedalboard import Chorus, HighpassFilter, Reverb

        rate = fx.sample_rate
        dice = np.random.default_rng(fx.seed)
        window = min(round(0.24 * rate), len(audio) // 2)
        shape = np.hanning(window)[:, None].astype(np.float32)
        out = np.zeros((fx.frames_out + window, 2), dtype=np.float32)
        first = min(round(0.12 * rate), len(audio) // 5)
        last = max(first + 1, len(audio) - window)
        for i, (_, note) in enumerate(_notes(audio, set(self.pitches), rate).items()):
            note = fit(note, len(audio))
            for at in range(0, fx.frames_out, max(1, window // 2)):
                begin = int(dice.integers(first, last))
                add(out, note[begin : begin + window] * shape, at, 0.6 if i else 1.0)
        out = board(
            out[: fx.frames_out],
            [
                HighpassFilter(180), Chorus(rate_hz=0.6, depth=0.3, mix=0.5),
                Reverb(room_size=0.85, wet_level=0.4, dry_level=0.6),
            ],
            rate,
        )  # fmt: skip
        return edge(out, rate, self.fade_in_s * 1000, self.fade_out_s * 1000)
