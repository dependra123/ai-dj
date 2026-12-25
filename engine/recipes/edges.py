"""Choose edits for unchopped vocals. Silence and phrase ends are preferences.

Work at the middle of the actual fade. Use the cached 50 Hz stem meter and the
Dec 24 awkward-cut thresholds. Nothing here splits a word for a rhythmic chop.
"""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import ceil, log10
from typing import Any

from dj.analysis.lyrics import QUIET, RATE, SLACK_S, Lyrics

from .cache import Impossible, Song

FADE_MS = 12
HANG = 0.87
GAP_DB = 16.7
DEPTH = 0.76


def _floor(words: Lyrics, lo: float, hi: float) -> float:
    return min(words.voice[max(0, int(lo * RATE)) : ceil(hi * RATE)], default=0) / 100


def _valley(words: Lyrics, at: float) -> float:
    """Quietest reading between the neighbouring word centres, local to this edit."""
    seq = words.words
    i = bisect_left(seq, at, key=lambda w: w.start)
    candidates = [t for w in seq[max(0, i - 2) : i + 1] for t in (w.start, w.end)]
    edge = min(candidates, key=lambda t: abs(t - at))
    if abs(edge - at) > 1:
        return _floor(words, at - 0.15, at + 0.15)
    left = bisect_right(seq, edge + 0.02, key=lambda w: w.end) - 1
    right = bisect_left(seq, edge - 0.02, key=lambda w: w.start)
    low = (seq[left].start + seq[left].end) / 2 if left >= 0 else edge - 0.15
    high = (seq[right].start + seq[right].end) / 2 if right < len(seq) else edge + 0.15
    return _floor(words, max(at - 0.30, low), min(at + 0.30, high))


def clean(song: Song, point: float, opening: bool, *, echo: bool = False) -> bool:
    if not 0 <= point <= song.duration:
        return False
    if point == 0 and opening:
        return True
    at = point + (1 if opening else -1) * song.speed * FADE_MS / 2000
    words = song.words
    level = words.level(at - 0.02, at + 0.02)
    if level < QUIET:
        return True
    if _floor(words, at - SLACK_S, at + SLACK_S) >= QUIET:
        i = bisect_left(words.words, at, key=lambda w: w.start)
        if i:
            word = words.words[i - 1]
            depth = round(min(at - word.start, word.end - at), 2)
            if depth > DEPTH:
                return False
            # An edit made on a word edge leaves the whole word on one side.
            # At timing resolution, an interior piece must last at least 70 ms.
            if depth >= SLACK_S and round(word.end - at if opening else at - word.start, 2) < 0.07:
                return False
    if (echo and not opening) or words.safe(at, 0.05):
        return True
    return round(20 * log10(level / max(QUIET, _valley(words, at))), 1) <= GAP_DB


def edge(
    song: Song, lo: float, hi: float, opening: bool, *, target: float | None = None, quiet: bool = False
) -> float:
    """Find a nearby word edge or a stem valley. Never treat an unknown syllable as silence."""
    lo, hi = max(0.0, lo), min(hi, song.duration)
    aim = target if target is not None else (lo if opening else hi)
    words = song.words
    candidates = {t for w in words.words if w.end >= lo and w.start <= hi for t in (w.start, w.end)}
    candidates.update(
        i / RATE
        for i in range(ceil(lo * RATE), int(hi * RATE) + 1)
        if i < len(words.voice) and words.voice[i] < QUIET * 100
    )
    candidates.update((aim, lo, hi))

    def rank(t: float) -> float:
        return abs(t - aim) + (0 if words.finished(t) else 0.12)

    for t in sorted((x for x in candidates if lo <= x <= hi), key=rank):
        if any(w.start < t < w.end for w in words.words) and _floor(words, t - SLACK_S, t + SLACK_S) >= QUIET:
            continue
        if any(s.start < t < s.end for s in words.unknown) and not words.quiet(t, 0.02):
            continue
        if clean(song, t, opening) and (not quiet or released(song, t)):
            return t
    raise Impossible("No clean voice edge near the cue.")


def released(song: Song, end: float) -> bool:
    t = end - FADE_MS * song.speed / 2000
    return song.words.safe(t, 0.05) or song.words.level(t - 0.02, t + 0.02) <= 0.13 * 10 ** (0.05 / 20)


@dataclass(frozen=True)
class Voice:
    song: Song
    start: float
    stop: float
    at: float
    throw: bool = False

    @property
    def end(self) -> float:
        return self.at + (self.stop - self.start) / self.song.speed

    def heard(self) -> float:
        for i in range(ceil((self.end - self.at) * RATE)):
            t = self.start + i * self.song.speed / RATE
            if self.song.words.level(t - 0.02, t + 0.02) > QUIET:
                return self.at + i / RATE
        return float("inf")

    def clip(self) -> dict[str, Any]:
        last = max(
            (w.start for w in self.song.words.words if self.start <= w.start < self.stop),
            default=max(self.start, self.stop - 0.3),
        )
        return dict(
            id=self.song.id,
            start_s=self.start,
            end_s=self.stop,
            at_s=max(0.0, self.at),
            until_s=self.end,
            section=self.song.section(self.start),
            throw_s=(last - self.start) / self.song.speed if self.throw else None,
        )


def validate(voices: list[Voice], duration: float) -> None:
    """Only actual starts and stops count. Full-level voices occupy disjoint intervals."""
    previous = 0.0
    for i, v in enumerate(voices):
        if v.at < previous - 1e-7 or v.end > duration + 1e-7 or v.end - v.at < 0.07:
            raise Impossible("The vocal edits overlap or leave a fragment.")
        if not clean(v.song, v.start, True) or not clean(v.song, v.stop, False, echo=v.throw):
            raise Impossible("A vocal edit would land inside a word or syllable.")
        if not released(v.song, v.stop):
            next_voice = min((x.heard() for x in voices[i + 1 :]), default=duration)
            if round(next_voice - v.end, 2) > HANG:
                raise Impossible("The outgoing voice would be left hanging before the next line.")
        previous = v.end
