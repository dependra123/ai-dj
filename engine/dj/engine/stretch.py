"""Rubber Band time-stretch that lands on the sample grid we asked for.

pedalboard has two Rubber Band engines. The standard one mangles bass (a 60 Hz tone came out at 64 Hz with
noise 8 dB down), so this uses high_quality. That one sounds clean but moves in whole-sample hops, so the
speed you get is the nearest ratio of two whole numbers: up to 2 ms off per second, 40 ms over a blend.
The fix here is to ask only for speeds it can really do, and switch between neighbours every STEP frames so
the total never drifts from the requested beat line. tests/engine/test_dsp.py checks this with a click track.
"""

from __future__ import annotations

import numpy as np

from dj.engine.dsp import SR

STEP = 4096  # input frames per ratio change; Rubber Band ignores anything finer than 1024
PAD = SR // 2  # real audio either side, so the stretcher is settled where we listen
LAG = 1900  # frames: a new ratio already applies to audio this far back, and the start comes out as late
REACH = round(0.003 * SR)  # how far a join may slide to line waveforms up

# Hop pairs (in, out) for speeding up, measured with pedalboard 0.9.26. Slowing down: n in, 256 out.
_FAST = (
    (256, 255), (256, 254), (257, 254), (257, 253), (258, 253), (258, 252), (258, 251), (259, 251),
    (259, 250), (260, 250), (260, 249), (261, 249), (261, 248), (261, 247), (262, 247), (262, 246),
    (262, 245), (263, 245), (263, 244), (264, 244), (264, 243), (265, 243), (265, 242), (265, 241),
    (266, 241), (266, 240), (267, 240), (267, 239), (268, 238), (268, 237), (269, 237), (269, 236),
    (262, 229), (271, 235), (271, 234), (271, 233), (272, 233), (272, 232), (273, 232),
)  # fmt: skip
SPEEDS = np.array([n / 256 for n in range(214, 257)] + [a / b for a, b in _FAST])


def slice_padded(audio: np.ndarray, start: int, frames: int) -> np.ndarray:
    """audio[start : start + frames], with silence where that runs off either end."""
    out = np.zeros((max(0, frames), 2), dtype=np.float32)
    first, last = max(0, start), min(len(audio), start + frames)
    if last > first:
        out[first - start : last - start] = audio[first:last]
    return out


def stretch_span(
    audio: np.ndarray, source_at_out: np.ndarray, out_step: int, frames: int, semitones: float = 0.0
) -> np.ndarray:
    """Play `audio` so that output frame i * out_step is source frame source_at_out[i].

    source_at_out must be increasing and cover `frames` output frames.
    """
    from pedalboard import time_stretch

    knots = np.arange(len(source_at_out)) * float(out_step)
    speed_in = (source_at_out[1] - source_at_out[0]) / out_step
    speed_out = (source_at_out[-1] - source_at_out[-2]) / out_step
    low, high = float(SPEEDS.min()), float(SPEEDS.max())
    if not low <= min(speed_in, speed_out) <= max(speed_in, speed_out) <= high:
        raise ValueError(f"Can't stretch by {speed_in:.3f}; the range is {low:.2f} to {high:.2f}")

    first, last = int(source_at_out[0]) - PAD, int(np.ceil(source_at_out[-1])) + PAD
    edges = np.arange(first, last + STEP, STEP, dtype=np.float64) - LAG
    wanted = np.interp(edges, source_at_out, knots)
    wanted = np.where(edges < source_at_out[0], (edges - source_at_out[0]) / speed_in, wanted)
    wanted = np.where(edges > source_at_out[-1], knots[-1] + (edges - source_at_out[-1]) / speed_out, wanted)

    ratios = np.empty(len(edges) - 1)
    made = float(wanted[0])
    for i in range(len(ratios)):
        ratios[i] = SPEEDS[np.abs(made + STEP / SPEEDS - wanted[i + 1]).argmin()]
        made += STEP / ratios[i]

    source = slice_padded(audio, first, len(ratios) * STEP)
    out = time_stretch(
        np.ascontiguousarray(source.T), SR,
        stretch_factor=np.repeat(ratios, STEP), pitch_shift_in_semitones=semitones,
    )  # fmt: skip
    begin = (first - source_at_out[0]) / speed_in  # where the first input frame belongs
    late = LAG * (1 - 1 / ratios[0])
    return slice_padded(np.asarray(out, dtype=np.float32).T, round(late - begin), frames)


def best_lag(a: np.ndarray, b: np.ndarray, reach: int) -> int:
    """Shift d in -reach..reach where b[reach + d :] matches a best. b is a plus reach frames each side.

    Small shifts win ties, so repeating waveforms don't jump a whole cycle.
    """
    x = a.sum(axis=1, dtype=np.float64)
    y = b.sum(axis=1, dtype=np.float64)
    size = len(x) + len(y)
    match = np.fft.irfft(np.fft.rfft(y, size) * np.conj(np.fft.rfft(x, size)), size)[: 2 * reach + 1]
    power = np.cumsum(np.concatenate([[0.0], y * y]))
    level = np.sqrt(power[len(x) : len(x) + 2 * reach + 1] - power[: 2 * reach + 1]) + 1e-9
    score = match / level * (1 - 0.1 * np.abs(np.arange(-reach, reach + 1)) / reach)
    return int(np.argmax(score)) - reach if score.max() > 0 else 0
