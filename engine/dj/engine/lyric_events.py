"""The lyric_word events: which words will really be heard, and when.

A song's words are prepared on the control thread when it is loaded, and a transition's words when it is put
on the timeline. The events thread only maps them onto the mixer's segments. Nothing here runs in or near the
audio callback, and no word is ever logged.

When anything sent turns out wrong (another mix, a skip, a pause, the clock moved) one lyric_reset goes out
and the current and upcoming lines follow again.
"""

from __future__ import annotations

import logging
from bisect import bisect_right
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

import numpy as np

from dj.analysis import lyrics
from dj.analysis.lyrics import Lyrics
from dj.config import Config
from dj.contracts import Analysis, LyricResetEvent, LyricWordEvent, Track
from dj.engine.dsp import SR
from dj.engine.mixdown import Rendered
from dj.engine.mixer import Blend, Segment, Solo
from dj.engine.tempo import TempoMap
from dj.engine.transitions import Clip, TransitionContext

log = logging.getLogger("dj.engine")

HORIZON_S = 5.0  # a line goes out when its first word is this close
SHIFT_MS = 40.0  # the engine clock moving this much against the frames makes sent times wrong
SAME_S = 0.03  # a sent word that moved by less than this is still right
AUDIBLE_DB = -15.0  # a voice turned down further than this isn't counted as heard
HEARD = 0.5  # share of a word that has to be audible
LINE_GAP_S = 2.0  # words of one line further apart than this on the timeline are two occurrences
STEP = SR // 200  # how finely a clip's gain is looked at


@dataclass(frozen=True)
class Sung:
    """One word of a song, in seconds of its file."""

    start: float
    end: float
    text: str
    line: int
    title: bool = False
    hook: bool = False
    punch: bool = False
    repeat_index: int | None = None


@dataclass(frozen=True)
class SongWords:
    track_id: str
    words: tuple[Sung, ...]  # by start


@dataclass(frozen=True)
class Piece:
    """A word, or what is left of it, on the output timeline."""

    song: SongWords
    index: int  # into song.words
    start: int  # frames
    end: int
    full: int  # frames the whole word would take here
    echo: bool = False

    @property
    def word(self) -> Sung:
        return self.song.words[self.index]


def _plain(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum())


def prepare(
    words: Lyrics | None, analysis: Analysis, title: str, hit: Iterable[str] = ()
) -> SongWords | None:  # fmt: skip
    """None for a song with no words, or with more voice we couldn't read than lines we could."""
    if words is None or not words.words or not words.lines:
        return None
    if sum(s.end - s.start for s in words.unknown) > sum(x.end - x.start for x in words.lines):
        return None
    starts = [x.start for x in words.lines]
    grouped: dict[int, list[lyrics.Word]] = {}
    for word in sorted(words.words, key=lambda w: w.start):
        if word.text.strip() and word.end > word.start:
            line = max(0, bisect_right(starts, (word.start + word.end) / 2) - 1)
            grouped.setdefault(line, []).append(word)

    name = [w for w in map(_plain, title.split("(")[0].split(" - ")[-1].split()) if w and not w.isdigit()]
    strong = {p for p in map(_plain, hit) if p}
    hooks: list[str] = []  # the text of every hook line so far
    found: list[Sung] = []
    for line, group in sorted(grouped.items()):
        said = [_plain(w.text) for w in group]
        titled = bool(name) and any(said[i : i + len(name)] == name for i in range(len(said)))
        middle = (group[0].start + group[-1].end) / 2
        hook = any(s.label == "hook" and s.start <= middle < s.end for s in analysis.sections)
        repeat = None
        if hook:
            text = " ".join(said)
            repeat = hooks.count(text)
            hooks.append(text)
        punch = max((i for i, w in enumerate(said) if w in strong), default=-1)
        found += [
            Sung(w.start, w.end, w.text.strip(), line, titled, hook, i == punch, repeat)
            for i, w in enumerate(group)
        ]
    return SongWords(words.track_id, tuple(sorted(found, key=lambda w: w.start))) if found else None


def load(config: Config, track: Track, analysis: Analysis) -> SongWords | None:
    """Read a song's cached words. Call on the thread that prepares songs. Never raises."""
    try:
        from dj.brain.tags import load_tags

        words = lyrics.voice_map(track.id)
        if words is None or not words.words:
            return None
        try:
            tags = load_tags(config, track.id)
        except Exception:
            tags = None  # without tags there is just no punch word
        return prepare(words, analysis, track.title, tags.energy_words if tags else ())
    except Exception as error:  # the type only: a message could quote the words
        log.warning("No lyric events for %s: %s", track.id, type(error).__name__)
        return None


def solo_pieces(song: SongWords, at: int, source: int, until: int | None) -> list[Piece]:
    """A song playing untouched from song frame `source` at output frame `at`."""
    found = []
    for i, word in enumerate(song.words):
        first, last = at + round(word.start * SR) - source, at + round(word.end * SR) - source
        start, end = max(first, at), last if until is None else min(last, until)
        if end > start:
            found.append(Piece(song, i, start, end, last - first))
    return found


def _audible(clip: Clip, tempo: TempoMap, seconds: np.ndarray) -> np.ndarray:
    """Where this clip's voice can be heard: gain, a cut of the mids, and filters that take the voice out."""

    def lane(points: tuple[tuple[float, float], ...]) -> np.ndarray:
        return np.interp(seconds, [tempo.seconds(b) for b, _ in points], [v for _, v in points])

    level = 20 * np.log10(np.maximum(lane(clip.gain), 1e-6))
    if clip.mid_db:
        level += np.minimum(lane(clip.mid_db), 0)
    heard = level > AUDIBLE_DB
    for sweep in clip.sweeps:
        hz = lane(sweep.hz)
        muffled = hz >= 1500 if sweep.kind == "hpf" else hz <= 700
        heard &= ~(muffled & (lane(sweep.wet) >= 0.5))
    return heard


def blend_pieces(
    made: Rendered, ctx: TransitionContext, old: SongWords | None, new: SongWords | None
) -> list[Piece]:  # fmt: skip
    """The words of a rendered transition, in frames from its start.

    Only clips that play the voice as sung count (the whole mix or the vocal stem). What a clip with an effect
    function does to the words isn't known, so nothing is said for it.
    """
    plan = made.plan
    tempo = TempoMap(list(plan.tempo))
    origin = round(tempo.seconds(plan.start) * SR)

    def frame(beat: float) -> int:
        return round(tempo.seconds(beat) * SR) - origin

    found: list[Piece] = []
    for clip in plan.clips:
        song, side = (old, ctx.out) if clip.deck == "a" else (new, ctx.in_)
        if song is None or clip.fn is not None or clip.source not in ("mix", "vocals"):
            continue
        first, last = max(0, frame(clip.at)), min(len(made.audio), frame(clip.at + clip.beats))
        begin = side.cue_s + clip.src * 60 / side.bpm  # song seconds at the clip's first beat

        def place(t: float, clip: Clip = clip, begin: float = begin, bpm: float = side.bpm,
                  fold: float = side.fold) -> int:  # fmt: skip
            if not clip.follow:  # at the song's own speed
                return frame(clip.at) + round((t - begin) * SR)
            return frame(clip.at + (t - begin) * bpm / 60 / fold)

        for i, word in enumerate(song.words):
            if word.end <= begin:
                continue
            f0, f1 = place(word.start), place(word.end)
            start, end = max(f0, first), min(f1, last)
            if f0 >= last:
                break  # words are in order of their start
            if end <= start:
                continue
            at = np.arange(start, end, STEP)
            heard = np.flatnonzero(_audible(clip, tempo, (at + origin) / SR))
            if not len(heard):
                continue
            start, end = int(at[heard[0]]), min(end, int(at[heard[-1]]) + STEP)
            echo = False
            if clip.echo:
                middle = ((f0 + f1) / 2 + origin) / SR
                send = clip.echo.send
                echo = (
                    float(np.interp(middle, [tempo.seconds(b) for b, _ in send], [v for _, v in send])) > 0.5
                )
            found.append(Piece(song, i, start, end, f1 - f0, echo))
    return found


def timeline(
    segments: Sequence[Segment],
    words_of: Callable[[str], SongWords | None],
    blends: Mapping[Blend, list[Piece]],
) -> list[list[Piece]]:
    """Every line that will be heard from the mixer's segments, in the order they begin."""
    pieces: list[Piece] = []
    for n, segment in enumerate(segments):
        until = segments[n + 1].at if n + 1 < len(segments) else None
        if isinstance(segment, Solo):
            song = words_of(segment.song.id)
            if song is not None:
                pieces += solo_pieces(song, segment.at, segment.source, until)
        else:
            for piece in blends.get(segment, []):
                start, end = segment.at + piece.start, segment.at + piece.end
                if until is None or start < until:
                    end = end if until is None else min(end, until)
                    pieces.append(replace(piece, start=start, end=end))

    # A word cut in two by clips or segments is one word again.
    pieces.sort(key=lambda p: (p.song.track_id, p.index, p.start))
    whole: list[Piece] = []
    for piece in pieces:
        last = whole[-1] if whole else None
        if (
            last
            and (last.song.track_id, last.index) == (piece.song.track_id, piece.index)
            and piece.start <= last.end + SAME_S * SR
        ):
            whole[-1] = replace(
                last,
                end=max(last.end, piece.end),
                full=max(last.full, piece.full),
                echo=last.echo or piece.echo,
            )
        else:
            whole.append(piece)

    lines: list[list[Piece]] = []
    growing: dict[tuple[str, int], list[Piece]] = {}
    for piece in sorted(whole, key=lambda p: (p.start, p.index)):
        if piece.end - piece.start < HEARD * piece.full:
            continue
        key = piece.song.track_id, piece.word.line
        line = growing.get(key)
        if line and piece.index > line[-1].index and piece.start - line[-1].end <= LINE_GAP_S * SR:
            line.append(piece)
        else:  # also a loop: the same words again are a new occurrence
            growing[key] = line = [piece]
            lines.append(line)
    return lines


class Feed:
    """What has been sent, and what to send next. Used by the events thread only."""

    def __init__(self) -> None:
        self._segments: Sequence[Segment] | None = None
        self._lines: list[list[Piece]] = []
        self._sent: dict[tuple[str, int], list[tuple[int, int]]] = {}  # (track, word): (start, end) frames
        self._offset_ms = 0.0

    def _was_sent(self, piece: Piece) -> bool:
        near = SAME_S * SR
        return any(
            abs(start - piece.start) <= near and abs(end - piece.end) <= near
            for start, end in self._sent.get((piece.song.track_id, piece.index), ())
        )

    def _wrong(self, now: int) -> bool:
        """After the timeline changed: is something sent and still to come no longer true?"""
        near = SAME_S * SR
        planned: dict[tuple[str, int], list[Piece]] = {}
        for line in self._lines:
            ahead = [p for p in line if p.end > now]
            known = [self._was_sent(p) for p in ahead]
            if any(known) and not all(known):
                return True  # a line that is out has changed
            for piece in ahead:
                planned.setdefault((piece.song.track_id, piece.index), []).append(piece)
        return any(
            end > now + near
            and not any(
                abs(p.start - start) <= near and abs(p.end - end) <= near for p in planned.get(key, ())
            )
            for key, times in self._sent.items()
            for start, end in times
        )

    def reset(self) -> list[LyricResetEvent | LyricWordEvent]:
        had, self._sent = bool(self._sent), {}
        return [LyricResetEvent(type="lyric_reset")] if had else []

    def tick(
        self,
        segments: Sequence[Segment],
        words_of: Callable[[str], SongWords | None],
        blends: Mapping[Blend, list[Piece]],
        now: int,
        moving: bool,
        ms_of: Callable[[int], float],
    ) -> list[LyricResetEvent | LyricWordEvent]:
        """`now` is the frame being handed to the device. Nothing is timed while the output stands still."""
        if not moving:
            return self.reset()
        out: list[LyricResetEvent | LyricWordEvent] = []
        offset = ms_of(now) - now * 1000 / SR
        changed = segments is not self._segments
        if changed:
            self._lines = timeline(segments, words_of, blends)
            self._segments = segments
        if self._sent and (abs(offset - self._offset_ms) > SHIFT_MS or (changed and self._wrong(now))):
            out += self.reset()
        if not self._sent:
            self._offset_ms = offset
        for line in self._lines:
            if line[0].start > now + HORIZON_S * SR:
                break
            if max(p.end for p in line) <= now or any(self._was_sent(p) for p in line):
                continue
            line_id = f"{line[0].song.track_id[:8]}-{line[0].word.line}-{line[0].start}"
            for piece in line:
                word = piece.word
                extra: dict[str, int | bool] = {}
                if word.punch:
                    extra["punch"] = True
                if word.repeat_index is not None:
                    extra["repeat_index"] = word.repeat_index
                out.append(
                    LyricWordEvent.model_validate(
                        {
                            "type": "lyric_word",
                            "track_id": piece.song.track_id,
                            "line_id": line_id,
                            "word": word.text,
                            "start_ms": ms_of(piece.start),
                            "end_ms": ms_of(piece.end),
                            "title": word.title,
                            "hook": word.hook,
                            "echo": piece.echo,
                            **extra,
                        }
                    )
                )
                self._sent.setdefault((piece.song.track_id, piece.index), []).append((piece.start, piece.end))
        return out
