"""Sample-level kernels. Compiled by numba and run without the GIL, so they never stall the audio."""

from __future__ import annotations

import math

import numpy as np
from numba import njit

SR = 48_000
CONTROL = 32  # samples between filter coefficient updates
LOOKAHEAD = 240  # 5 ms

LOW_HZ, MID_HZ, HIGH_HZ = 180.0, 1_000.0, 4_500.0


@njit(cache=True, nogil=True)
def _shelf(db: float, hz: float, high: bool) -> tuple[float, float, float, float, float]:
    """RBJ shelf, slope 1. At 0 dB the coefficients cancel and the filter is an exact pass-through."""
    a = 10.0 ** (db / 40.0)
    w = 2 * math.pi * hz / SR
    cos, alpha = math.cos(w), math.sin(w) / 2 * math.sqrt(2.0)
    root = 2 * math.sqrt(a) * alpha
    s = -1.0 if high else 1.0
    b0 = a * ((a + 1) - s * (a - 1) * cos + root)
    b1 = s * 2 * a * ((a - 1) - s * (a + 1) * cos)
    b2 = a * ((a + 1) - s * (a - 1) * cos - root)
    a0 = (a + 1) + s * (a - 1) * cos + root
    a1 = -s * 2 * ((a - 1) + s * (a + 1) * cos)
    a2 = (a + 1) + s * (a - 1) * cos - root
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


@njit(cache=True, nogil=True)
def _peak(db: float, hz: float, q: float) -> tuple[float, float, float, float, float]:
    a = 10.0 ** (db / 40.0)
    w = 2 * math.pi * hz / SR
    cos, alpha = math.cos(w), math.sin(w) / (2 * q)
    a0 = 1 + alpha / a
    return (1 + alpha * a) / a0, -2 * cos / a0, (1 - alpha * a) / a0, -2 * cos / a0, (1 - alpha / a) / a0


@njit(cache=True, nogil=True)
def eq_band(x: np.ndarray, db: np.ndarray, band: int) -> None:
    """In-place EQ. band 0 low shelf, 1 mid peak, 2 high shelf. db has one value per CONTROL samples.

    Shelves are two cascaded halves, so a full cut is steep enough to swap basslines.
    """
    frames = x.shape[0]
    stages = 1 if band == 1 else 2
    z = np.zeros((2, stages, 2))
    for block in range((frames + CONTROL - 1) // CONTROL):
        level = db[block] / stages
        if band == 1:
            b0, b1, b2, a1, a2 = _peak(level, MID_HZ, 0.5)
        else:
            b0, b1, b2, a1, a2 = _shelf(level, LOW_HZ if band == 0 else HIGH_HZ, band == 2)
        for i in range(block * CONTROL, min(frames, (block + 1) * CONTROL)):
            for c in range(2):
                v = float(x[i, c])
                for s in range(stages):
                    y = b0 * v + z[c, s, 0]
                    z[c, s, 0] = b1 * v - a1 * y + z[c, s, 1]
                    z[c, s, 1] = b2 * v - a2 * y
                    v = y
                x[i, c] = v


@njit(cache=True, nogil=True)
def sweep(x: np.ndarray, hz: np.ndarray, wet: np.ndarray, high_pass: bool, q: float) -> None:
    """In-place 24 dB/oct sweepable filter (two trapezoidal state-variable stages)."""
    frames = x.shape[0]
    z = np.zeros((2, 2, 2))
    ks = (1.0 / 0.54, 1.0 / q)
    for block in range((frames + CONTROL - 1) // CONTROL):
        g = math.tan(math.pi * min(max(hz[block], 10.0), SR * 0.45) / SR)
        mix = wet[block]
        for i in range(block * CONTROL, min(frames, (block + 1) * CONTROL)):
            for c in range(2):
                dry = float(x[i, c])
                v = dry
                for s in range(2):
                    k = ks[s]
                    hp = (v - (k + g) * z[c, s, 0] - z[c, s, 1]) / (1 + g * (g + k))
                    bp = g * hp + z[c, s, 0]
                    lp = g * bp + z[c, s, 1]
                    z[c, s, 0] = g * hp + bp
                    z[c, s, 1] = g * bp + lp
                    v = hp if high_pass else lp
                x[i, c] = dry + mix * (v - dry)


@njit(cache=True, nogil=True)
def echo(send: np.ndarray, delay: int, feedback: np.ndarray, damp: float) -> np.ndarray:
    """Wet signal only: the first repeat lands exactly `delay` frames after the send."""
    frames = send.shape[0]
    wet = np.zeros_like(send)
    line = np.zeros((delay, 2), dtype=np.float32)
    low = np.zeros(2)
    for i in range(frames):
        at = i % delay
        fb = feedback[i // CONTROL]
        for c in range(2):
            out = float(line[at, c])
            wet[i, c] = out
            low[c] += (1.0 - damp) * (out - low[c])
            line[at, c] = send[i, c] + fb * low[c]
    return wet


@njit(cache=True, nogil=True)
def _limit(
    x: np.ndarray, out: np.ndarray, delay: np.ndarray, need: np.ndarray, hold: np.ndarray,
    state: np.ndarray, ceiling: float, release: float,
) -> None:  # fmt: skip
    """Look-ahead limiter. out[i] is the input LOOKAHEAD frames ago. Bit-exact while nothing is over."""
    size = LOOKAHEAD
    at, total, level = int(state[0]), state[1], state[2]
    for i in range(x.shape[0]):
        peak = max(abs(x[i, 0]), abs(x[i, 1]))
        need[at % (size + 1)] = 1.0 if peak <= ceiling else ceiling / peak
        lowest = 1.0
        if state[3] > 0 or peak > ceiling:
            if peak > ceiling:
                state[3] = size + 1
            for j in range(size + 1):
                lowest = min(lowest, need[j])
            state[3] -= 1
        level = min(lowest, level + (1.0 - level) * release)
        if level > 0.99999 and lowest == 1.0:
            level = 1.0
        slot = at % size
        total += level - hold[slot]
        hold[slot] = level
        gain = 1.0 if level == 1.0 and total > size - 1e-6 else total / size
        for c in range(2):
            out[i, c] = delay[slot, c] * gain
            delay[slot, c] = x[i, c]
        at += 1
    state[0], state[1], state[2] = at, total, level


class Limiter:
    """Catches the peaks where two tracks overlap. Output runs LOOKAHEAD frames behind the input."""

    def __init__(self, ceiling_db: float = -1.0, release_s: float = 0.12) -> None:
        self.ceiling = 10 ** (ceiling_db / 20)
        self.release = 1 - math.exp(-1 / (release_s * SR))
        self.delay = np.zeros((LOOKAHEAD, 2), dtype=np.float32)
        self.need = np.ones(LOOKAHEAD + 1)
        self.hold = np.ones(LOOKAHEAD)
        self.state = np.array([0.0, LOOKAHEAD, 1.0, 0.0])

    def process(self, x: np.ndarray, out: np.ndarray) -> None:
        _limit(x, out, self.delay, self.need, self.hold, self.state, self.ceiling, self.release)

    def run(self, x: np.ndarray) -> np.ndarray:
        """A whole signal at once, with the look-ahead delay taken out."""
        padded = np.concatenate([x, np.zeros((LOOKAHEAD, 2), np.float32)]).astype(np.float32)
        out = np.empty_like(padded)
        self.process(padded, out)
        return out[LOOKAHEAD:]
