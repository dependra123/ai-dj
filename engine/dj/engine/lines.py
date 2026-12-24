"""Where a sung line is over, for the mixer. The measured sentence ends come first.

This drops the ones on a word that has to go on, and fills long waits: a rapper can go two minutes without a
pause that proves an end. Those weak ends are only for leaving a song. One comes in on measured ends alone.
"""

from __future__ import annotations

from bisect import bisect_right

import numpy as np

from dj.analysis import lyrics
from dj.analysis.lyrics import RATE, Lyrics
from dj.contracts import Analysis

LONG_BARS = 8  # a wait for the end of a line may be this long before weaker signs count
PICKUP_S = 0.55  # the next word comes this soon after a pickup
GAP_S = 0.5  # this much room after a word is one sign that the line is over
DIP = 35  # percent of the normal voice level: a gap in a voice that never stops, about 9 dB down
DIP_S = 0.15  # shorter than this is a consonant
LATE_DIP_S = 1.0  # the dip starts this soon after the last word
# A line that seems to end on one of these goes on.
PICKUPS = frozenset(("now", "but", "cause", "because", "and", "so", "or", "if", "when", "then", "well"))
OPEN = PICKUPS | frozenset(
    (
        "a an the my your his her our their its this that to of in on at for from with by as than like is "
        "am are was were be i i'm we you they he she who what where while until till just not no ain't "
        "don't can't won't gon' gonna wanna gotta i'ma i've i'd i'll you're we're they're it's that's he's "
        "she's got get let make put some every say says said dr mr mrs ms st"
    ).split()
)


def _plain(text: str) -> str:
    return text.strip().strip(",.?!\"-…").lower().lstrip("'’").replace("’", "'")


def _views(words: Lyrics, analysis: Analysis) -> tuple[Lyrics, Lyrics]:
    """(measured ends only, weak ones too). Made once per song and grid: kept on the lyrics themselves."""
    grid = analysis.bpm, len(analysis.downbeats), *analysis.downbeats[:1], tuple(analysis.phrases)
    known = words.__dict__.get("_heard")
    if known is not None and known[0] == grid:
        views: tuple[Lyrics, Lyrics] = known[1]
        return views

    def view(ends: list[tuple[float, float]]) -> Lyrics:
        made = words.model_copy()
        for name in ("ends", "breaths", "phrases", "_heard"):
            made.__dict__.pop(name, None)
        # A dip is no breath, so `breaths` stays as measured: a voice may not start on one.
        made.__dict__["breaths"], made.__dict__["ends"] = words.breaths, ends
        return made

    sure = [x for x in words.ends if not _goes_on(words, *x)]
    ends = _fill(words, analysis, sure, _breaths(words, analysis))
    ends = _fill(words, analysis, ends, _dips(words, analysis))
    views = view(sure), view(ends)
    views[1].__dict__["_weak"] = sorted(set(ends) - set(sure))
    words.__dict__["_heard"] = grid, views
    return views


def heard(words: Lyrics | None, analysis: Analysis) -> Lyrics | None:
    """The same lyrics with better sentence ends, weak ones too. For leaving a song."""
    return _views(words, analysis)[1] if words is not None and words.words else words


def sure(words: Lyrics | None, analysis: Analysis) -> Lyrics | None:
    """The same lyrics with measured sentence ends only. For a song that comes in."""
    return _views(words, analysis)[0] if words is not None and words.words else words


def weak_at(words: Lyrics | None, at: float, slack: float = 0.05) -> bool:
    """Is the line end here one of the weak ones? words come from `heard`."""
    weak = words.__dict__.get("_weak", ()) if words is not None else ()
    return any(begin - slack <= at <= until + slack for begin, until in weak)


def voice_map(tid: str, analysis: Analysis, entering: bool = False) -> Lyrics | None:
    return (sure if entering else heard)(lyrics.voice_map(tid), analysis)


def talks_after(words: Lyrics | None, at: float) -> float:
    """Seconds from here to the first real run of words, eight within four seconds. Shouts don't count."""
    if words is None:
        return 0.0
    sung = np.asarray(words.voice[max(0, int(at * RATE)) :], dtype=np.float64) > 40
    share = np.convolve(sung, np.ones(8 * RATE) / 8 / RATE, "valid")
    voice = next(iter((np.flatnonzero(share > 0.5) / RATE).tolist()), 30.0)
    if not words.words:
        return min(30.0, voice)
    starts = [w.start for w in words.words if w.start >= at - 0.2]
    first = next((a - at for a, b in zip(starts, starts[7:], strict=False) if b - a < 4), 30.0)
    if any(s.end > at and s.start < at + first for s in words.unknown if s.end - s.start > 1.5):
        first = min(first, voice)  # it sings there, only the words are missing
    return float(min(30.0, max(0.0, first)))


def _around(words: Lyrics, begin: float, until: float) -> tuple[int, int]:
    """Index of the word before a pause and of the one after it. -1 and len(words) when there is none."""
    middles = [(w.start + w.end) / 2 for w in words.words]
    return bisect_right(middles, begin + 0.05) - 1, bisect_right(middles, until - 0.05)


def _goes_on(words: Lyrics, begin: float, until: float) -> bool:
    """Is the last word before this pause a pickup, with the next one right behind it?"""
    before, after = _around(words, begin, until)
    if before < 0:
        return False
    word = words.words[before]
    if begin - word.end > 0.35 or _plain(word.text) not in PICKUPS:
        return False
    follows = words.words[after].start - word.end if after < len(words.words) else np.inf
    return bool(min(until - begin, follows) < PICKUP_S)


def _fill(
    words: Lyrics, analysis: Analysis, ends: list[tuple[float, float]], more: list[tuple[float, float]]
) -> list[tuple[float, float]]:  # fmt: skip
    """Add weaker ends only inside a wait of more than LONG_BARS."""
    wait = LONG_BARS * 240 / analysis.bpm
    found = list(ends)
    last = 0.0
    for begin, until in ends:
        if begin - last > wait:
            found += [x for x in more if last + 1 < x[0] and x[1] < begin - 1]
        last = until
    return sorted(set(found))


def _closes(words: Lyrics, analysis: Analysis, begin: float, until: float) -> bool:
    """Does a line plausibly end here? On a word that can end one, with a full stop or two other signs.

    One alone proves nothing: bars turn in the middle of a sentence and the model writes capitals anywhere.
    """
    before, after = _around(words, begin, until)
    if before < 0 or begin - words.words[before].end > 0.35 or _plain(words.words[before].text) in OPEN:
        return False
    if after >= len(words.words):
        return True
    text, follows = words.words[before].text.strip(), words.words[after].text.strip()
    said = [_plain(w.text) for w in words.words[max(0, before - 1) : after + 2]]
    if _plain(text) == _plain(follows):  # "gang, | gang"
        return False
    if text[-1:] in (".", "?", "!"):
        return True
    if after == before + 1 and len(said) == 4 and said[:2] == said[2:]:  # "you better, | you better start"
        return False
    signs = (
        text[-1:] == ",",
        follows[:1].isupper() and _plain(follows).split("'")[0] != "i",
        words.words[after].start - words.words[before].end >= GAP_S,
        _bars_full(analysis, begin),
    )
    return sum(signs) >= 2


def _bars_full(analysis: Analysis, at: float) -> bool:
    """Close to the start of every second bar of a phrase."""
    beat = 60 / analysis.bpm
    phrases = [i for i in analysis.phrases if i < len(analysis.downbeats)]
    for i, bar in enumerate(analysis.downbeats):
        if -1.5 * beat <= at - bar <= 0.75 * beat:
            return (i - max((p for p in phrases if p <= i), default=0)) % 2 == 0
    return False


def _breaths(words: Lyrics, analysis: Analysis) -> list[tuple[float, float]]:
    return [x for x in words.breaths[:-1] if _closes(words, analysis, *x)]


def _dips(words: Lyrics, analysis: Analysis) -> list[tuple[float, float]]:
    """Gaps between two words where a voice that never goes quiet (a loop, a crowd) at least steps back."""
    level = np.asarray(words.voice, dtype=np.float64)
    found = []
    for x, y in zip(words.words, words.words[1:], strict=False):
        if y.start - x.end < 0.14:
            continue
        first, last = int((x.end - 0.06) * RATE), int(np.ceil((y.start + 0.06) * RATE))
        edges = np.flatnonzero(np.diff(np.r_[0, (level[first:last] <= DIP).astype(int), 0]))
        runs = [(int(b - a), int(a)) for a, b in zip(edges[::2], edges[1::2], strict=True)]
        size, at = max(runs, default=(0, 0))
        begin, until = (first + at) / RATE, (first + at + size) / RATE
        if size < DIP_S * RATE or any(n.start < until and n.end > begin for n in words.notes):
            continue  # too short, or a held note that only swells
        if begin - x.end > LATE_DIP_S or any(s.start < begin and s.end > x.end + 0.1 for s in words.unknown):
            continue  # something is sung in between
        # Judged from the word: under a loop the voice may step back a moment later.
        if _closes(words, analysis, x.end, y.start):
            found.append((begin, until))
    return found
