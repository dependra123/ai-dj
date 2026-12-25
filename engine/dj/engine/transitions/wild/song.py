"""One song as a wild move sees it. Positions are song beats from the side's cue ("src", as in Clip)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

import numpy as np

from dj.analysis import lyrics
from dj.analysis.stems import CHROMA_RATE, LEVEL_RATE, pitch_classes, pitch_rank, stem_levels, usual_offset_ms
from dj.engine import lines
from dj.engine.grid import BAR
from dj.engine.transitions import Side
from dj.engine.transitions.wild.keys import clash

STEMS = ("drums", "bass", "other")
NEAR_TOP = 2  # a voice may go over another song when at most one shift of it would fit better than none
LEAD_S = 0.06  # a muted voice is switched on this long before its line
EDGE_BEATS = 0.25  # a line may spill this far over a bar line and still count as ending on it


@dataclass(frozen=True)
class Sung:
    """What is sung from one breath to the next, really audible."""

    start: float
    end: float
    last: float  # where its final word starts
    level: float


@dataclass(frozen=True)
class Tone:
    start: float
    beats: float
    midi: float
    seconds: float
    quality: float


class Part:
    def __init__(self, side: Side, entering: bool = False) -> None:
        """entering: the song that comes in, so only measured line ends count."""
        self.side = side
        self.split = {"drums", "bass", "vocals", "other"} <= side.stems
        self.words = lines.voice_map(side.track_id, side.analysis, entering) if self.split else None
        self.levels = stem_levels(side.track_id) if self.split else {}
        self.beat_s = 60 / side.bpm
        self.key = side.analysis.key.camelot

    def time(self, src: float) -> float:
        return self.side.cue_s + src * self.beat_s

    def src(self, time: float) -> float:
        return (time - self.side.cue_s) / self.beat_s

    @cached_property
    def known(self) -> bool:
        """Split into stems, with words to go by."""
        return self.words is not None and bool(self.lines)

    @cached_property
    def length(self) -> float:
        analysis = self.side.analysis
        ends = [analysis.beats[-1] if analysis.beats else 0.0]
        ends += [self.words.duration_s] if self.words else []
        return self.src(max(ends))

    @cached_property
    def lines(self) -> list[Sung]:
        if self.words is None:
            return []
        return [
            Sung(self.src(x.start), self.src(x.end), self.src(x.last_word), x.level)
            for x in self.words.phrases
            if x.level >= lyrics.REAL
        ]

    def safe(self, src: float) -> bool:
        """May the voice start or stop here? Only at a breath."""
        at = self.time(src)
        if self.words is not None:
            return self.words.safe(at)
        from dj.engine.points import cuts_vocal
        return not cuts_vocal(self.side.analysis, at)

    def finished(self, src: float) -> bool:
        """May the voice stop here for good? Its sentence has to be over."""
        return self.words.finished(self.time(src)) if self.words is not None else self.safe(src)

    def before_a_hook(self, src: float) -> bool:
        """Does a hook or the title line begin within two bars from here? Leaving now would rob it."""
        at = self.time(src)
        return any(-0.3 < mark - at < 2 * BAR * self.beat_s for mark in self.side.marks)

    def between_words(self, src: float) -> bool:
        """Good enough for chopping a hook word on purpose, and for nothing else."""
        return self.words is not None and self.words.between_words(self.time(src))

    @cached_property
    def _notes(self) -> dict[str, np.ndarray]:
        found = pitch_classes(self.side.track_id) if self.split else {}
        return {name: np.asarray(rows, dtype=np.float64).reshape(-1, 12) for name, rows in found.items()}

    def notes(self, what: str, start: float, end: float) -> np.ndarray:
        """How strong each of the 12 notes is in the "voice" or the "backing" of a stretch."""
        first, last = (max(0, round(self.time(x) * CHROMA_RATE)) for x in (start, end))
        rows = self._notes.get(what)
        return np.zeros(12) if rows is None else rows[first : max(last, first + 1)].sum(axis=0)

    def sings(self, start: float, end: float) -> bool:
        """Is there any voice between these two?"""
        if end <= start:
            return False
        if self.words is None:
            first, last = self.time(start), self.time(end)
            from dj.engine.points import singing
            return singing(self.side.analysis, first, last)
        rate = lyrics.RATE
        first, last = round(self.time(start) * rate), round(self.time(end) * rate)
        part = self.words.voice[max(0, first) : max(0, last)]
        return sum(v > 2.5 * lyrics.QUIET * 100 for v in part) > 0.08 * rate

    def sung_share(self, start: float, end: float) -> float:
        """How much of a stretch real lines cover, 0..1."""
        covered = sum(max(0.0, min(x.end, end) - max(x.start, start)) for x in self.lines)
        return covered / max(end - start, 1e-6)

    def plays(self, stem: str, start: float, end: float) -> float:
        """Average loudness of a stem in a stretch, 1 = its loud passages. 0 outside the song."""
        level = self.levels.get(stem)
        first, last = round(self.time(start) * LEVEL_RATE), round(self.time(end) * LEVEL_RATE)
        if not level or first < 0 or last > len(level) + 1 or last <= first:
            return 0.0
        return min(1.5, float(np.mean(level[first:last])) / 100)

    def drums_late_ms(self, src: float, beats: float = 64.0) -> float:
        """How far this song's drum hits sit behind its beat grid around here. The grid can be 20 ms out."""
        hits = np.asarray(self.levels.get("hits", ()), dtype=np.float64) / 1000
        off = np.array([t - self.side.grid.time_at(round(self.side.grid.beat_at(t))) for t in hits]) * 1000
        near = (hits > self.time(src - beats / 2)) & (hits < self.time(src + beats / 2))
        here = usual_offset_ms(off[near])
        # A quiet stretch has too few hits to tell; the rest of the song is the next best guess.
        return here if here is not None else usual_offset_ms(off) or 0.0

    def steady(self, stem: str, start: float, end: float) -> float:
        """The quietest beat of a stretch. A stem that is good on average can still stop for a break."""
        return min(self.plays(stem, s, s + 1) for s in np.arange(start, end - 0.5, 1.0).tolist())

    def bed(self, start: float, end: float) -> float:
        """How well drums plus something else carry this stretch without a voice, 0..1."""
        most = max(self.plays("bass", start, end), self.plays("other", start, end))
        return min(1.0, self.plays("drums", start, end), most + 0.2)

    def phrases(self, start: float, end: float) -> list[float]:
        """Phrase starts in this range, the cue itself first."""
        found = [0.0]
        for index in self.side.analysis.phrases:
            at = self.src(self.side.analysis.downbeats[index])
            if start <= at <= end and abs(at) > 1:
                found.append(at)
        return found

    def bars(self, start: float, end: float) -> list[float]:
        found = [self.src(t) for t in self.side.analysis.downbeats]
        return [s for s in found if start <= s <= end]

    def best_bar(self, stem: str, start: float, end: float) -> float:
        """The bar where a stem is steadiest and loudest. For borrowing its sounds."""
        options = self.bars(max(start, self.src(0)), min(end, self.length - BAR)) or [0.0]
        return max(options, key=lambda s: (round(self.plays(stem, s, s + BAR), 1), -abs(s)))

    def voice_in(self, src: float, within: float = 32.0) -> float | None:
        """Where the voice can be switched on: at src between two lines, else just before the next one begins.
        None if that isn't soon, or if the music can't stand alone until then."""
        if self.words is None:
            return src if self.safe(src) else None
        at = self.time(src)
        if self.words.finished(at):
            return src
        line = next((until for _, until in self.words.ends if until > at + LEAD_S), float("inf"))
        begins = self.src(line - LEAD_S)
        return begins if begins - src <= within * self.side.fold and self.carries(src, begins) else None

    def landing(self) -> tuple[float, float] | None:
        """(where the song drops in, where its voice starts): the first phrase from the cue on that is loud
        enough for a drop. The cue itself can be a quiet intro, and dropping into that sounds like a hole."""
        fold = self.side.fold
        ways = [src for src in sorted(self.phrases(0, 160 * fold)) if self.strong(src)]
        found = [(src, voice) for src in ways if (voice := self.voice_in(src)) is not None]
        found = [x for x in found if x[0] <= 96 * fold] or found[:1]  # deep into the song only if it has to
        # The first with drums and no empty beat. A sparse intro only when there is nothing fuller.
        good = [x for x in found if min((abs(self.time(x[0]) - t) for t in self.side.weak), default=1) > 0.2]
        found = good or found
        full = [x for x in found if self.steady("drums", x[0], x[0] + 8 * fold) >= 0.45]
        whole = [x for x in full if self.never_empty(x[0], x[0] + 16 * fold)]
        # 8 bars further in are worth it when nobody raps for a while here, or the music is thin.
        good = whole or full or found
        def cost(way: tuple[float, float]) -> float:
            return (way[0] - good[0][0]) / (64 * fold) + self.weak_landing(way[0])

        return min(good, key=cost, default=None)

    def weak_landing(self, src: float) -> float:
        """How weak the song is 4 to 8 s after coming in here, and how long until its words."""
        from dj.engine.points import landing_cost

        first, last = self.src(self.time(src) + 4), self.src(self.time(src) + 8)
        level = max(self.plays(stem, first, last) for stem in ("drums", "bass", "other", "vocals"))
        under = 20 * float(np.log10(0.8 / max(level, 0.05)))
        deep = 20 * float(np.log10(0.6 / max(self.plays("bass", first, last), 0.05)))
        return landing_cost(under, deep, lines.talks_after(self.words, self.time(src)))

    def strong(self, src: float) -> bool:
        """Loud enough to drop into?"""
        return not self.split or self.bed(src, src + 8 * self.side.fold) > 0.4

    def never_empty(self, start: float, end: float) -> bool:
        """Does every beat have something loud in it?"""
        beats = np.arange(start, end, 1.0).tolist()
        return all(max(self.plays(x, s, s + 1) for x in ("drums", "bass", "other")) > 0.35 for s in beats)

    def uncovers(self, start: float, end: float) -> bool:
        """Would the old voice, muted from start to end, leave a rest open that it fills now?"""
        from dj.engine.transitions.clean import uncovers

        return end > start and uncovers(self.side.track_id, self.time(start), self.time(end))

    def carries(self, start: float, end: float) -> bool:
        """Can the music stand alone here without its voice? Drums in every bar, bass or melody too."""
        if not self.split:
            return True
        from dj.engine.transitions.clean import full_beat

        side = self.side
        return full_beat(side.track_id, self.time(start), side.bpm, end - start)

    def word_starts(self, start: float, end: float) -> list[tuple[float, float]]:
        """(start, end) of every word starting in a stretch that can really be heard."""
        if self.words is None:
            return []
        # A word's first moment counts most: that is what a chop repeats.
        heard = [
            w for w in self.words.words
            if min(self.words.level(w.start, end) for end in (w.end, w.start + 0.15)) >= lyrics.REAL
        ]  # fmt: skip
        spans = [(self.src(w.start), self.src(w.end)) for w in heard]
        return [(a, b) for a, b in spans if start <= a < end]

    def tones(self, limit: int = 6) -> list[Tone]:
        """Held notes worth playing as an instrument: long, steady, in the song's key. Best first."""
        from dj.engine.transitions.wild.keys import scale

        if self.words is None:
            return []
        inside = scale(self.key)
        found = []
        for note in self.words.notes:
            off = abs(note.midi - round(note.midi))
            quality = min(note.end - note.start, 1.2) + 0.5 * min(note.level, 1) - 1.5 * note.wobble - off
            quality += 0.4 if round(note.midi) % 12 in inside else 0.0
            seconds = min(note.end - note.start, 1.2)
            found.append(Tone(self.src(note.start), seconds / self.beat_s, note.midi, seconds, quality))
        return sorted(found, key=lambda t: -t.quality)[:limit]


def fits_over(
    singer: Part, start: float, end: float, bed: Part, bed_start: float, bed_end: float
) -> bool:  # fmt: skip
    """May this stretch of voice go over that stretch of another song, both at their own pitch?

    Only when the keys are the same, relative or neighbours, and measuring agrees: the keys are guesses.
    """
    if clash(singer.key, bed.key) > 1:
        return False
    return pitch_rank(singer.notes("voice", start, end), bed.notes("backing", bed_start, bed_end)) <= NEAR_TOP


def snap(part: Part, first: float, last: float) -> float:
    """The quietest moment of the voice between two song beats: the script's own way to pick a cut."""
    words = part.words
    if words is None:
        return first
    places = np.arange(part.time(first), part.time(last), .02).tolist()
    return part.src(min(places, key=lambda t: words.level(t - .05, t + .05), default=part.time(first)))
