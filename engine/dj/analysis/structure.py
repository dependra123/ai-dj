"""Bars, energy, sections and phrases, all worked out on the bar grid."""

from __future__ import annotations

from typing import Literal

import numpy as np

from dj.analysis.features import Frames

Label = Literal["intro", "verse", "hook", "bridge", "outro", "unknown"]
PHRASE_BARS = 8
MIN_SECTION_BARS = 4
MIN_CHANGE = 1.3


def per_bar(values: np.ndarray, frame_rate: float, edges: np.ndarray) -> np.ndarray:
    """Average a (n,) or (k, n) frame feature between consecutive bar edges (seconds)."""
    n = values.shape[-1]
    index = np.clip(np.round(edges * frame_rate).astype(int), 0, n - 1)
    return np.stack(
        [values[..., a : max(b, a + 1)].mean(axis=-1) for a, b in zip(index[:-1], index[1:], strict=True)],
        axis=-1,
    )


def _scale(values: np.ndarray) -> np.ndarray:
    """0..1 between the 5th and 95th percentile of this track."""
    low, high = np.percentile(values, [5, 95])
    if high - low <= 1e-6 * max(abs(high), 1e-9):
        return np.full(len(values), 0.5)
    return np.clip((values - low) / (high - low), 0, 1)


def energy_per_bar(frames: Frames, edges: np.ndarray) -> np.ndarray:
    loud = per_bar(frames.rms, frames.rate, edges)
    busy = per_bar(frames.onset, frames.rate, edges)
    return 0.6 * _scale(loud) + 0.4 * _scale(busy)


def bar_features(frames: Frames, edges: np.ndarray) -> np.ndarray:
    """(bars, k) description of each bar: harmony, timbre, loudness and voice."""

    def standard(values: np.ndarray, floor: np.ndarray | float) -> np.ndarray:
        block = per_bar(values, frames.rate, edges)
        # The floor stops a track that never changes from having its noise blown up into structure.
        spread = np.maximum(block.std(axis=1, keepdims=True), np.maximum(floor, 1e-9))
        return (block - block.mean(axis=1, keepdims=True)) / spread / np.sqrt(len(block))

    blocks = [
        standard(frames.chroma, 0.05),
        standard(frames.mfcc, 3.0),
        standard(frames.rms[None], 0.1 * float(frames.rms.mean())),
        standard(frames.vocal[None], 0.1),
    ]
    return np.concatenate(blocks).T


def boundaries(features: np.ndarray, anchor: int = 0, half: int = 4) -> list[int]:
    """Bars where something changes: peaks of the difference between the 4 bars before and after."""
    bars = len(features)
    novelty = np.zeros(bars)
    for i in range(2, bars - 1):
        before = features[max(0, i - half) : i].mean(axis=0)
        after = features[i : i + half].mean(axis=0)
        novelty[i] = float(np.linalg.norm(after - before))
    # Rap beats often drop out for the bar before a change, so lean towards 4-bar multiples.
    novelty[(np.arange(bars) - anchor) % 4 == 0] *= 1.2
    if not novelty.any():
        return []
    used = novelty[novelty > 0]
    floor = max(MIN_CHANGE, float(used.mean() + 0.5 * used.std()))
    chosen: list[int] = []
    for i in np.argsort(novelty)[::-1]:
        if novelty[i] < floor:
            break
        near_edge = i < MIN_SECTION_BARS or bars - i < MIN_SECTION_BARS
        if not near_edge and all(abs(int(i) - c) >= MIN_SECTION_BARS for c in chosen):
            chosen.append(int(i))
    return sorted(chosen)


def phrases(bars: int, anchor: int, changes: list[int]) -> list[int]:
    """Every 8 bars from anchor, each moved onto a section change that is within 1 bar.

    A move applies to that phrase only, so one early drum drop-out can't shift the rest of the song.
    """
    found = set()
    # Backfill the intro on the same eight-bar phase so the mixer can enter early.
    for base in range(anchor % PHRASE_BARS, bars, PHRASE_BARS):
        near = [c for c in changes if abs(c - base) <= 1]
        found.add(min(near, key=lambda c: abs(c - base)) if near else base)
    return sorted(found)


def label_sections(features: np.ndarray, energy: np.ndarray, starts: list[int]) -> list[Label]:
    """One label per section; starts are the first bar of each.

    Hooks are the sections that come back and hit hardest. A heuristic, not a transcription.
    """
    ends = starts[1:] + [len(features)]
    if len(starts) == 1:
        return ["unknown"]
    means = np.stack([features[a:b].mean(axis=0) for a, b in zip(starts, ends, strict=True)])
    unit = means / np.maximum(np.linalg.norm(means, axis=1, keepdims=True), 1e-9)
    alike = unit @ unit.T
    power = np.array([energy[a:b].mean() for a, b in zip(starts, ends, strict=True)])
    typical = float(np.median(power))

    inner = range(1, len(starts) - 1)
    best: list[int] = []
    best_score = -np.inf
    for i in inner:
        group = [j for j in inner if alike[i, j] >= 0.5]
        if len(group) >= 2:
            score = float(power[group].mean()) + 0.05 * len(group)
            if score > best_score:
                best, best_score = group, score

    labels: list[Label] = ["hook" if i in best else "verse" for i in range(len(starts))]
    for i in inner:
        if i not in best and ends[i] - starts[i] <= PHRASE_BARS and power[i] < 0.6 * typical:
            labels[i] = "bridge"
    if power[0] < typical or ends[0] - starts[0] <= PHRASE_BARS:
        labels[0] = "intro"
    if power[-1] < typical or ends[-1] - starts[-1] <= PHRASE_BARS:
        labels[-1] = "outro"
    return labels
