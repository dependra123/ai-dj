"""New drum patterns for a song: Jersey club, dembow and house, and the snare build into a drop."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import numpy as np

from dj.engine.fx.common import add, edge, loudness, tilt

if TYPE_CHECKING:
    from dj.engine.transitions import FxContext

# Sixteenths of a bar.
KICKS = {"jersey": (0, 4, 8, 11, 14), "dembow": (0, 4, 8, 12), "house": (0, 4, 8, 12)}
CLAPS = {"jersey": (4, 12), "dembow": (3, 6, 11, 14), "house": (4, 12)}


def kick(hz: float, rate: int, seconds: float = 0.24) -> np.ndarray:
    """A round club kick that settles on `hz`, so it can sit on the song's root note."""
    t = np.arange(round(seconds * rate)) / rate
    turn = 2 * np.pi * np.cumsum(hz + 170 * np.exp(-t * 45)) / rate
    body = np.tanh(1.6 * np.sin(turn)) * np.exp(-9 * t)
    return edge(np.repeat(body[:, None], 2, axis=1), rate, 0.5, 8)


def hat(rate: int, dice: np.random.Generator, seconds: float) -> np.ndarray:
    noise = dice.normal(0, 0.25, (round(seconds * 4 * rate), 2)).astype(np.float32)
    decay = np.exp(-np.arange(len(noise)) / rate / seconds)[:, None].astype(np.float32)
    return edge(tilt(noise, 8000, True, rate) * decay, rate, 0.5, 4)


def clap(rate: int, dice: np.random.Generator) -> np.ndarray:
    noise = dice.normal(0, 0.5, (round(0.18 * rate), 2)).astype(np.float32)
    t = np.arange(len(noise)) / rate
    shape = np.exp(-28 * t) + sum(0.7 * np.exp(-400 * np.abs(t - at)) for at in (0.0, 0.011, 0.022))
    return edge(tilt(tilt(noise, 900, True, rate), 6000, False, rate) * shape[:, None], rate, 0.5, 6)


def find_snare(drums: np.ndarray, beat: float, rate: int) -> np.ndarray | None:
    """The song's own snare or clap: the brightest hit that lands on a beat, cut to a third of a beat."""
    if len(drums) < 2 * beat:
        return None
    bright = tilt(drums, 1500, True, rate)
    length = round(min(0.33 * beat, 0.2 * rate))
    best: tuple[float, int] | None = None
    for i in range(int(len(drums) / beat)):
        middle = round(i * beat)
        first, last = max(0, middle - round(0.03 * rate)), middle + round(0.05 * rate)
        near = np.abs(bright[first:last]).max(axis=1, initial=0)
        if not len(near) or near.max() < 0.02:
            continue
        begin = max(0, first + int(np.argmax(near > 0.3 * near.max())) - round(0.001 * rate))
        level = loudness(bright[begin : begin + length])
        if begin + length <= len(drums) and (best is None or level > best[0]):
            best = level, begin
    if best is None:
        return None
    hit = drums[best[1] : best[1] + length]
    return edge(hit / max(1e-6, float(np.abs(hit).max())) * 0.6, rate, 0.5, 20)


@dataclass(frozen=True)
class Groove:
    """A whole new drum track. Give it a few beats of the song's drums and it borrows their snare."""

    kind: Literal["jersey", "dembow", "house"]
    root_hz: float = 55.0
    double: bool = False  # the song counts at half the club tempo, so play the pattern twice as fast
    fill: bool = True  # a snare roll on the last beat

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        rate = fx.sample_rate
        dice = np.random.default_rng(fx.seed)
        out = np.zeros((fx.frames_out, 2), dtype=np.float32)
        step = fx.beat_frames / (8 if self.double else 4)
        steps = round(fx.frames_out / step)
        thump = kick(self.root_hz, rate)
        found = find_snare(audio, fx.beat_frames, rate)
        snare = clap(rate, dice) if found is None else found
        for i in range(steps):
            at, place = round(i * step), i % 16
            if place in KICKS[self.kind]:
                add(out, thump, at, 0.62)
            if self.fill and i >= steps - 4:
                add(out, snare, at, 0.3 + 0.07 * (i - steps + 4))
            elif place in CLAPS[self.kind]:
                add(out, snare, at, 0.55)
            if self.kind == "dembow":
                add(out, hat(rate, dice, 0.02 if i % 4 else 0.035), at, 0.3 if i % 2 else 0.45)
            elif self.kind == "house":
                off = place % 4 == 2
                add(out, hat(rate, dice, 0.06 if off else 0.018), at, 0.6 if off else 0.3)
        return edge(out, rate, 0, 4)


@dataclass(frozen=True)
class SnareBuild:
    """The next song's snare, quarter notes to sixteenths, getting louder up to the drop."""

    top: float = 0.55

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        rate = fx.sample_rate
        out = np.zeros((fx.frames_out, 2), dtype=np.float32)
        found = find_snare(audio, fx.beat_frames, rate)
        snare = clap(rate, np.random.default_rng(fx.seed)) if found is None else found
        snare = tilt(snare, 250, True, rate)
        beats = fx.frames_out / fx.beat_frames
        at = 0.0
        while at < beats - 1e-6:
            left = beats - at
            add(out, snare, round(at * fx.beat_frames), self.top * (0.35 + 0.65 * at / beats))
            at += 1.0 if left > 4 + 1e-6 else 0.5 if left > 1 + 1e-6 else 0.25
        return edge(out, rate, 0, 4)
