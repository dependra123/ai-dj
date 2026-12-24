"""Which songs are likely to follow which: tempo, key, energy and playlist order, all at natural pitch."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Mapping

import numpy as np

from dj.brain import music
from dj.brain.setbuilder import WEIGHTS
from dj.contracts import Analysis

BLOCK = 4  # next songs planned in a row for one song, while it is in memory


def likeness(
    a: Analysis, b: Analysis, energy_gap: float, ahead: int | None = None
) -> float:
    """0..1, the set builder's own weights without the parts that depend on the moment.

    ahead: how many playlist places b comes after a. None when either isn't on it.
    """
    gap, _ = music.tempo(a.bpm, b.bpm)
    close = gap <= music.MAX_BLEND_GAP
    tempo = 1 - 0.4 * gap / music.MAX_BLEND_GAP if close else max(0.0, 0.3 - (gap - music.MAX_BLEND_GAP))
    parts = {
        "bpm": tempo,
        "key": music.key_fit(a.key.camelot, b.key.camelot),
        "energy": 1 - energy_gap,
        "order": 0.0 if ahead is None else 1 / (1 + ahead / 5),
    }
    return sum(WEIGHTS[name] * value for name, value in parts.items()) / sum(WEIGHTS[n] for n in parts)


def likely(
    analyses: Mapping[str, Analysis], places: Mapping[str, list[int]] | None = None, top: int | None = None
) -> list[tuple[str, str]]:
    """Ordered pairs, most useful first: every song's best few next songs, then every song's next few.

    top: at most this many next songs for each song. None means all of them.
    """
    places = places or {}
    energy = {tid: float(np.mean(a.energy_per_bar or [0.0])) for tid, a in analyses.items()}
    order = sorted(energy.values())
    level = {tid: bisect_left(order, value) / max(1, len(order) - 1) for tid, value in energy.items()}
    size = 1 + max((p for found in places.values() for p in found), default=0)

    def score(a: str, b: str) -> float:
        ahead = None
        if a in places and b in places:
            ahead = min((there - here - 1) % size for here in places[a] for there in places[b])
        return likeness(analyses[a], analyses[b], abs(level[a] - level[b]), ahead)

    songs = sorted(analyses)
    nexts = {a: sorted((b for b in songs if b != a), key=lambda b: (-score(a, b), b))[:top] for a in songs}
    longest = max((len(found) for found in nexts.values()), default=0)
    return [
        (a, b) for block in range(0, longest, BLOCK) for a in songs for b in nexts[a][block : block + BLOCK]
    ]
