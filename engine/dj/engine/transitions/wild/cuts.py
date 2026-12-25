"""Every place a voice is switched on or off in a mix, and whether that sounds awkward.

A cut is judged on where it falls in the word, not on whether the line is over (his rule of Dec 24). Words
come from the lyrics, loudness from the measured voice (lyrics.voice, RATE readings a second off the stem).
Where the two disagree the stem is right: a "word" nobody can hear isn't cut.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from dj.analysis.lyrics import BREATH_S, QUIET, RATE, SLACK_S, Lyrics
from dj.engine.transitions.wild import limits

QUIET_DB = float(20 * np.log10(QUIET))  # nobody is singing under this
SUNG_DB = float(20 * np.log10(QUIET + 0.01))  # the stem is stored in whole percents: one more than quiet
SAME_S = 0.05  # song positions this close are the same spot
SEAM_S = 0.05  # a voice that goes on within this time never stopped
REPEAT_S = 1.2  # seconds: a chop is a word or two, two beats at the most
SIXTEENTH = 0.25  # beats


@dataclass(frozen=True)
class Piece:
    """A stretch of one song's voice, as it is heard in the mix."""

    song: str
    begin: float  # seconds in the mix
    end: float
    source: Callable[[float], float]  # seconds in the mix -> seconds in the song
    beat: Callable[[float], float]  # seconds in the mix -> beats of the groove that plays then
    fade_in: float = 0.004  # seconds
    fade_out: float = 0.004
    chop: bool = False  # the move declares it cuts words up on purpose
    echo: bool = False  # its last word rings on


@dataclass(frozen=True)
class Cut:
    song: str
    kind: str  # "start" or "stop"
    time: float  # seconds in the mix
    beat: float
    at: float  # seconds in the song, in the middle of the fade
    chop: bool
    repeated: bool  # the same spot is fired again and again
    level_db: float  # the voice there, 0 = the song's normal
    inside_s: float  # how far inside a word that can be heard. 0: between two words
    over_db: float  # louder than the quietest moment between those two words
    off_grid: float  # beats from the nearest sixteenth
    fragment_s: float | None  # how much of the cut word is heard. None: no word is cut
    fade_s: float
    hang_s: float | None  # a stop on a word that isn't over: silence until the next voice. None: it is over
    hang_beats: float | None
    echo: bool
    between_lines: bool  # at a breath or the end of a line


def level_db(words: Lyrics, at: float) -> float:
    return float(20 * np.log10(max(words.level(at - 0.02, at + 0.02), 0.01)))


def _gap(words: Lyrics, at: float) -> tuple[float, float]:
    """From the middle of the word before the nearest word edge to the middle of the word after it."""
    known = words.words
    near = [i for i, w in enumerate(known) if w.end > at - 1 and w.start < at + 1]
    if not near:
        return at - BREATH_S, at + BREATH_S
    edges = [(abs(at - t), i, t) for i in near for t in (known[i].start, known[i].end)]
    _, _, edge = min(edges)
    before = max((w for w in known if w.end <= edge + 0.02), key=lambda w: w.end, default=None)
    after = min((w for w in known if w.start >= edge - 0.02), key=lambda w: w.start, default=None)
    low = (before.start + before.end) / 2 if before else edge - BREATH_S
    high = (after.start + after.end) / 2 if after else edge + BREATH_S
    # Far from the cut there may be a rest that has nothing to do with it.
    return max(low, at - 2 * BREATH_S), min(high, at + 2 * BREATH_S)


def _least_db(words: Lyrics, low: float, high: float) -> float:
    part = words.voice[max(0, int(low * RATE)) : max(1, int(np.ceil(high * RATE)))]
    return float(20 * np.log10(max(min(part, default=0), 1) / 100))


def _inside(words: Lyrics, at: float) -> tuple[float, float, float]:
    """(how far inside a word, how much of it lies before `at`, how much after). Zeros: between two."""
    if level_db(words, at) < QUIET_DB:
        return 0.0, 0.0, 0.0
    for w in words.words:
        if w.start < at < w.end:
            # The stem falls silent right here: the word really ends or starts there.
            if _least_db(words, at - SLACK_S, at + SLACK_S) < QUIET_DB:
                return 0.0, 0.0, 0.0
            return min(at - w.start, w.end - at), at - w.start, w.end - at
    return 0.0, 0.0, 0.0


def find(pieces: Sequence[Piece], words: dict[str, Lyrics], until: float = np.inf) -> list[Cut]:
    """Every cut, in order. A voice that is handed from one clip to the next without a jump isn't cut."""
    found = []
    for p in pieces:
        lyrics = words.get(p.song)
        if lyrics is None:
            continue
        same = [q for q in pieces if q is not p and q.song == p.song]
        for kind, time in (("start", p.begin), ("stop", p.end)):
            side = -SEAM_S if kind == "start" else SEAM_S
            if any(
                q.begin - SEAM_S <= time <= q.end + SEAM_S
                and q.begin < time + side < q.end + 2 * SEAM_S
                and abs(q.source(time) - p.source(time)) < SAME_S for q in same
            ):  # fmt: skip
                continue
            at = p.source(time + p.fade_in / 2 if kind == "start" else time - p.fade_out / 2)
            inside, before, after = _inside(lyrics, at)
            low, high = _gap(lyrics, at)
            level = level_db(lyrics, at)
            beat = p.beat(time)
            again = [q for q in same if abs(q.source(q.begin) - p.source(p.begin)) < 0.02]
            # A song that starts at its first sample has nothing before it to cut off.
            if kind == "start" and abs(p.source(time)) < 1e-5:
                continue
            if kind == "stop":  # straight back to the start of the word: this was its first time
                again += [q for q in same if abs(q.begin - time) < SEAM_S + 0.02
                          and 0 < p.source(time) - q.source(q.begin) < REPEAT_S]  # fmt: skip
            breath = lyrics.safe(at, 0.05)
            over = level <= SUNG_DB + 0.05 or breath
            hang = None
            if kind == "stop" and not over:
                nexts = [_heard_from(q, words) for q in pieces if q.end > time and q is not p]
                hang = max(0.0, min([x for x in nexts if x is not None], default=until) - time)
            found.append(Cut(
                song=p.song, kind=kind, time=time, beat=beat, at=at, chop=p.chop, repeated=bool(again),
                level_db=round(level, 1), inside_s=round(inside, 2),
                over_db=0.0 if breath
                else round(max(0.0, level - max(_least_db(lyrics, low, high), QUIET_DB)), 1),
                off_grid=round(abs(beat / SIXTEENTH - round(beat / SIXTEENTH)) * SIXTEENTH, 3),
                fragment_s=None if inside == 0 else round(after if kind == "start" else before, 2),
                fade_s=p.fade_in if kind == "start" else p.fade_out,
                hang_s=None if hang is None else round(hang, 2),
                hang_beats=None if hang is None else round(min(99.0, p.beat(time + min(hang, 60)) - beat), 2),
                echo=p.echo and kind == "stop",
                between_lines=level <= QUIET_DB or breath,
            ))  # fmt: skip
    return sorted(found, key=lambda c: c.time)


def _heard_from(p: Piece, words: dict[str, Lyrics]) -> float | None:
    """When a voice can first be heard in this piece."""
    lyrics = words.get(p.song)
    if lyrics is None:
        return p.begin
    for time in np.arange(p.begin, p.end, 0.02):
        if level_db(lyrics, p.source(float(time))) > QUIET_DB:
            return float(time)
    return None


@dataclass(frozen=True)
class Worst:
    """The most awkward value of every check over a whole mix. rules.Facts carries these."""

    mid_word_s: float = 0.0  # 1: how deep inside a word
    over_gap_db: float = 0.0  # 2: over the quietest moment between the words
    off_grid: float = 0.0  # 3: beats a chop is off the nearest sixteenth
    fragment_s: float | None = None  # 4: the shortest piece of a word. None: no word is cut
    fade_s: float | None = None  # 5: the shortest fade. None: no cut
    hanging_s: float = 0.0  # 6: a word cut short, then no voice for this long
    spike_db: float | None = None  # 5: the sharpest edge in the finished audio. None: not measured


def _values(c: Cut) -> dict[str, float | None]:
    """How one cut measures. None: that check doesn't look at it."""
    chop = c.chop and c.repeated  # declared by the move, and really fired more than once
    deep = c.inside_s >= SLACK_S  # word times are no better than this
    return {
        "mid_word_s": c.inside_s if deep and not chop else None,
        # An echo on the last word lets it finish, so the level it is left at isn't heard as a cut.
        "over_gap_db": c.over_db if not chop and not c.echo else None,
        # Every approved cut that isn't a chop falls anywhere on the grid: a pickup starts with its word.
        "off_grid": c.off_grid if chop and (c.kind == "start" or c.level_db > SUNG_DB) else None,
        "fragment_s": c.fragment_s if deep and not c.repeated else None,
        "fade_s": c.fade_s,
        "hanging_s": c.hang_s,
    }


LEAST = ("fragment_s", "fade_s")  # too little is wrong; for the others too much


def spike_db(audio: np.ndarray, frame: int, rate: int) -> float | None:
    """How much sharper the audio moves within 5 ms of a cut than anywhere in the 200 ms on either side."""
    near, far = round(0.005 * rate), round(0.2 * rate)
    part = np.abs(np.diff(audio[max(0, frame - far) : frame + far], axis=0)).max(axis=1)
    middle = min(frame, far)
    here = part[max(0, middle - near) : middle + near]
    rest = np.r_[part[: max(0, middle - near)], part[middle + near :]]
    if len(here) < near or len(rest) < near or rest.max() < 1e-5:
        return None
    return round(float(20 * np.log10(max(here.max(), 1e-7) / rest.max())), 1)


def worst(found: Sequence[Cut]) -> Worst:
    values = {}
    for name in _values(found[0]) if found else ():
        seen = [v for c in found if (v := _values(c)[name]) is not None]
        if seen:
            values[name] = round(min(seen) if name in LEAST else max(seen), 4)
    return Worst(**values)


def awkward(w: Worst) -> list[tuple[str, str]]:
    """(check, what is wrong), for every limit this passes."""
    found = []
    if w.mid_word_s > limits.MID_WORD_S + 0.005:
        found.append(("mid-word", f"cut {w.mid_word_s:.2f}s inside a word"))
    if w.over_gap_db > limits.OVER_GAP_DB + 0.05:
        found.append(("mid-syllable", f"cut {w.over_gap_db:.0f} dB over the gap between the words"))
    if w.off_grid > limits.CHOP_OFF_GRID + 0.0005:
        found.append(("off the grid", f"chop {w.off_grid:.2f} beats off the grid"))
    if w.fragment_s is not None and w.fragment_s < limits.FRAGMENT_S - 0.005:
        found.append(("fragment", f"only {w.fragment_s:.2f}s of a word is left"))
    if w.fade_s is not None and w.fade_s < limits.FADE_S - 1e-5:
        found.append(("hard edge", f"cut with a {1000 * w.fade_s:.0f} ms fade"))
    if w.spike_db is not None and w.spike_db > limits.SPIKE_DB + 0.05:
        found.append(("hard edge", f"a cut clicks, {w.spike_db:.0f} dB over the sound around it"))
    if w.hanging_s > limits.HANGING_S + 0.005:
        found.append(("left hanging", f"a word is cut short and nobody sings for {w.hanging_s:.1f}s"))
    return found


CHECKS = ("mid-word", "mid-syllable", "off the grid", "fragment", "hard edge", "left hanging")


def faults(found: Sequence[Cut]) -> list[tuple[str, str, Cut]]:
    """(check, what is wrong, where), cut by cut."""
    return [(rule, what, c) for c in found for rule, what in awkward(worst([c]))]
