"""Where one sung line is over and the next one begins, and how one singer hands over to another.

The words say what belongs together, the vocal stem says when a mouth really closes. Word times are often a
fifth of a second off where a singer breathes, so where the two disagree the stem is right.
"""

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import soundfile as sf

from dj.analysis.lyrics import QUIET, RATE
from dj.engine.lines import OPEN

from .cache import Song
from .edges import HANG, clean

RESTS = ((0.25, 0.12), (0.35, 0.2))  # (share of the usual voice, seconds): the voice steps back this far, for
# at least this long. Shorter is a consonant. Breath, an echo or an ad-lib can still be heard in it
LATE_S = 0.4  # so long after its written end a last word may really ring
SURE = 0.4  # up to this cost a boundary counts as the end of a line
BREATHED = 0.5  # the most a real breath lets a place inside a line count for, where a voice comes on
BREATH_S = 0.2  # between two singers, at least
WAIT_S = 1.0  # and at most: longer is an empty stretch
AHEAD = 2  # a new line may come so many whole beats before its own place, to leave no longer one
HOLE_S = 1.8  # which it then leaves before the line after it
SOUNDING = 0.6  # of the usual voice: cut where it is louder than this, a word would be heard to be cut
LEAST_BEATS = 16  # of the new voice over the old beat
EARLY_BEATS, LATE_BEATS = 4, 10  # around the phrase start, for the end of the old line
PICKUP_BEATS = 1.5  # a new line may lead into the phrase by this much


@dataclass(frozen=True)
class Turn:
    """The place between two words where a line may end."""

    stop: float  # the voice before it may be switched off here
    last: float  # where its last word begins
    start: float  # the voice after it may be switched on here
    cost: float  # 0: surely the end of a line, 1: nothing says so
    fresh: float  # the same for a voice that comes on here: after a real breath it may, inside a line too
    over: bool  # the voice really is down when it stops


def _plain(text: str) -> str:
    return text.strip().strip(",.?!\"-").lower().replace("\u2019", "'")


def _rests(song: Song, lo: float, hi: float) -> list[tuple[float, float]]:
    """Every rest that begins between two moments, in order."""
    first = max(0, int(lo * RATE))
    voice = np.asarray(song.words.voice[first : max(first, int(np.ceil((hi + 1) * RATE)))])
    found = []
    for share, least in RESTS:
        edges = np.flatnonzero(np.diff(np.r_[0, (voice < share * 100).astype(int), 0]))
        found += [
            ((first + int(a)) / RATE, (first + int(b)) / RATE)
            for a, b in zip(edges[::2], edges[1::2], strict=True)
            if (b - a) / RATE >= least - 1e-6 and (first + a) / RATE <= hi
        ]
    return sorted(found, key=lambda x: (x[0], -x[1]))


def rest_after(song: Song, i: int) -> tuple[float, float] | None:
    """The rest between word i and the next one, by the stem.

    A rest inside what is written as the next word, with that word sung after it, comes before the word: the
    last word was simply held longer than it is written.
    """
    words = song.words.words
    end = words[i].end
    after = words[i + 1] if i + 1 < len(words) else None
    latest = max(end, after.start if after else end) + LATE_S
    for begin, stop in _rests(song, max(words[i].start + 0.05, end - 0.12), latest):
        if after and begin > after.start + 0.06 and (
            stop > after.end - 0.04 or song.words.level(stop, after.end) < 0.4
        ):
            continue  # the next word was over by then
        return begin, stop
    return None


def _on_bar(song: Song, t: float) -> bool:
    beat = 60 / song.analysis.bpm
    return any(-1.5 * beat <= t - bar <= 0.75 * beat for bar in song.analysis.downbeats)


def _cost(song: Song, i: int, rest: tuple[float, float] | None, said: int) -> float:
    """How little speaks for the end of a line after word i. said: words of the line up to there.

    One sign alone proves nothing: the model writes capitals for names, and singers breathe anywhere.
    """
    words = song.words.words
    if i + 1 >= len(words):
        return 0.0
    text, follows = words[i].text.strip(), words[i + 1].text.strip()
    size = rest[1] - rest[0] if rest else 0.0
    if text[-1:] in (".", "?", "!") or size >= 0.6:
        return 0.0
    if _plain(text) == _plain(follows):  # "gang, gang"
        return 1.0
    bar = _on_bar(song, rest[0] if rest else words[i].end)
    signs = (text[-1:] == ",") + (size >= 0.12) + (size >= 0.3) + bar
    if follows[:1].isupper():
        if _plain(follows).split("'")[0] == "i":  # always a capital, so it says less
            signs += 2 if bar else 1
        elif said >= 3 and not (follows.isupper() or len(_plain(follows)) < 2):  # no name, no initials
            signs += 2
    if _plain(text) in OPEN and size < 0.3:
        signs -= 3
    return {2: 0.6, 1: 0.8, 0: 1.0}.get(signs, 0.2 if signs == 3 else 0.0 if signs > 0 else 2.0)


def turns(song: Song, lo: float, hi: float) -> list[Turn]:
    """Every place between two words from lo to hi, with what speaks for it."""
    found = []
    words = song.words.words
    said = 0
    for i, word in enumerate(words):
        said += 1
        rest = rest_after(song, i) if lo - 1 <= word.end <= hi + 1 else None
        cost = _cost(song, i, rest, said)
        if cost <= SURE:
            said = 0
        after = words[i + 1].start if i + 1 < len(words) else word.end
        stop, start = _stop(song, word.end, rest), _start(song, after, rest)
        if lo <= stop <= hi or lo <= start <= hi:
            over = song.words.level(stop - 0.02, stop + 0.02) <= QUIET + 0.01 or song.words.safe(stop, 0.05)
            # A comma may close a line, but what follows it doesn't open one.
            opens = i + 1 < len(words) and words[i + 1].text.strip()[:1].isupper()
            fresh = cost if opens or word.text.strip()[-1:] in (".", "?", "!") else max(cost, 0.8)
            fresh = min(fresh, 0.5) if rest and _breath(song, start) else fresh
            found.append(Turn(stop, word.start, start, cost, fresh, over))
    return found


def _breath(song: Song, start: float) -> bool:
    return any(until - begin >= 0.2 and begin < start <= until + 0.05 for begin, until in song.words.breaths)


def _stop(song: Song, end: float, rest: tuple[float, float] | None) -> float:
    if rest is None:
        return quietest(song, end)
    # As soon as the word has died away, not at the breath that follows it.
    for t in np.arange(rest[0], min(rest[1], rest[0] + 0.3), 1 / RATE):
        if song.words.level(t - 0.02, t + 0.02) <= QUIET:
            return float(t)
    return quietest(song, (rest[0] + rest[1]) / 2, (rest[1] - rest[0]) / 2)


def _start(song: Song, written: float, rest: tuple[float, float] | None) -> float:
    """In the last quiet moment before the first word, so that its first consonant is all there."""
    if rest is not None:
        return quietest(song, rest[1], 0.08, 0.0)
    # A word may be written a little early: its sound begins after the next quiet reading.
    for t in np.arange(written + 0.14, written, -1 / RATE):
        if song.words.level(t - 0.02, t + 0.02) < 0.2:
            return float(t)
    return quietest(song, written, 0.06, 0.02)


def quietest(song: Song, near: float, before: float = 0.06, after: float | None = None) -> float:
    """The lowest 8 ms of the vocal stem around a moment."""
    after = before if after is None else after
    with sf.SoundFile(str(song.root / "stems" / "vocals.flac")) as f:
        first = max(0, round((near - before) * f.samplerate))
        f.seek(first)
        x = f.read(round((before + after) * f.samplerate), dtype="float32", always_2d=True).mean(axis=1)
        hop, size = f.samplerate // 1000, 8 * f.samplerate // 1000
        if len(x) <= size:
            return near
        levels = [float(np.mean(np.square(x[i : i + size]))) for i in range(0, len(x) - size, hop)]
        return (first + int(np.argmin(levels)) * hop + size / 2) / f.samplerate


def down(song: Song, t: float) -> bool:
    return bool(song.words.level(t - 0.02, t + 0.02) <= SOUNDING)


def loudness(song: Song, start: float, end: float) -> float:
    """The voice from start to end while it is singing, in dB full scale."""
    with sf.SoundFile(str(song.root / "stems" / "vocals.flac")) as f:
        f.seek(max(0, round(start * f.samplerate)))
        x = f.read(max(1, round((end - start) * f.samplerate)), dtype="float32", always_2d=True)
        size = f.samplerate // 20
    power = np.square(x[: len(x) // size * size]).reshape(-1, size * x.shape[1]).mean(axis=1)
    if not power.size or power.max() <= 0:
        return -100.0
    return float(10 * np.log10(power[power > power.max() / 100].mean()))


@dataclass(frozen=True)
class Handover:
    out: Turn
    into: Turn
    gap_s: float
    cost: float
    ahead: int = 0  # beats the new voice's first line is sung before its place
    then: Turn | None = None  # where that line is over: from then.start on the voice is in its place


def handovers(
    a: Song, b: Song, beat_a: Callable[[float], float], beat_b: Callable[[float], float], swap: float,
    beat_s: float, singing: Callable[[float], float], silent: Turn | None = None,
) -> list[Handover]:  # fmt: skip
    """Every way the old voice can finish its line and the new one begin its own, best first.

    beat_a, beat_b: a moment of either song in beats of the mix, with 0 on the phrase the transition starts
    on. singing: the share of the time the new voice sings from a moment up to the swap. silent: the old
    voice is done already.
    """
    latest = swap - LEAST_BEATS + 0.5

    def near(song: Song, beat: Callable[[float], float], lo: float, hi: float) -> list[Turn]:
        spots = [w.end for w in song.words.words if lo - 2 <= beat(w.end) <= hi + 2]
        return turns(song, min(spots), max(spots)) if spots else []

    outs = [silent] if silent else [
        t for t in near(a, beat_a, -EARLY_BEATS, LATE_BEATS)
        if t.cost <= SURE and -EARLY_BEATS <= beat_a(t.stop) <= LATE_BEATS and down(a, t.stop)
        and clean(a, t.stop, False, echo=True)
    ]  # fmt: skip
    lines = [
        t for t in near(b, beat_b, -PICKUP_BEATS, latest)
        if t.fresh <= SURE and -PICKUP_BEATS <= beat_b(t.start) <= latest and down(b, t.start)
        and clean(b, t.start, True)
    ]  # fmt: skip
    intos = [(t, singing(t.start)) for t in lines]
    found = []
    for out in outs:
        for into, share in intos:
            if share < 0.55:
                continue
            on = beat_b(into.start)
            # The line after this one, where a voice that came early is back in its place.
            then = next(
                (t for t in lines if beat_b(t.start) >= on + 2), None
            )
            for ahead in range(1 if silent or then is None else AHEAD + 1):
                gap = (on - ahead - beat_a(out.stop)) * beat_s
                if not silent and (
                    not BREATH_S <= gap <= WAIT_S
                    # A word that never quite ended must not hang in the air.
                    or (not out.over and gap > HANG - 0.05)
                ):
                    continue
                if ahead and then and (beat_b(then.start) - beat_b(then.stop) + ahead) * beat_s > HOLE_S:
                    continue
                wait = 0.0 if silent else 0.35 * abs(gap - 0.6)
                late = max(0.0, on - ahead) + max(0.0, -beat_a(out.stop))
                cost = 1.5 * out.cost + 1.5 * into.fresh + wait + 0.04 * late + 0.25 * ahead
                found.append(Handover(out, into, gap, cost, ahead, then if ahead else None))
    return sorted(found, key=lambda h: h.cost)
