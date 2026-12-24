"""The timeline: which song or transition owns each output frame. Deterministic and free of threads."""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np

from dj.contracts import Tier
from dj.engine.dsp import LOOKAHEAD, SR, Limiter
from dj.engine.mixdown import HOP, DeckTrace, Rendered
from dj.engine.stretch import slice_padded
from dj.engine.tracks import Song

Slot = Literal["a", "b"]


def other(slot: Slot) -> Slot:
    return "b" if slot == "a" else "a"


@dataclass(frozen=True, eq=False)
class DeckView:
    song: Song
    position_s: float
    rate: float
    gain: float


@dataclass(frozen=True, eq=False)
class View:
    """Everything about one output frame that isn't audio."""

    decks: dict[Slot, DeckView]
    main: Slot
    crossfade: float  # 0 = deck a, 1 = deck b
    move: tuple[str, Tier, float] | None  # name, tier, progress


@dataclass(frozen=True, eq=False)
class Solo:
    """One song playing untouched from song frame `source` at output frame `at`."""

    song: Song
    slot: Slot
    at: int
    source: int

    def audio(self, frame: int, frames: int) -> np.ndarray:
        return slice_padded(self.song.audio, self.source + frame - self.at, frames)

    def view(self, frame: int) -> View:
        position = max(0.0, (self.source + frame - self.at) / SR)
        deck = DeckView(self.song, position, 1.0, 1.0 if position < self.song.duration_s else 0.0)
        return View({self.slot: deck}, self.slot, 0.0 if self.slot == "a" else 1.0, None)

    @property
    def runs_out(self) -> int:
        """Output frame where the file ends."""
        return self.at + len(self.song.audio) - self.source


@dataclass(frozen=True, eq=False)
class Blend:
    """A rendered transition starting at output frame `at`."""

    made: Rendered
    old: Song
    new: Song
    slot: Slot  # the outgoing deck
    at: int
    name: str
    tier: Tier

    def audio(self, frame: int, frames: int) -> np.ndarray:
        return slice_padded(self.made.audio, frame - self.at, frames)

    def view(self, frame: int) -> View:
        made, offset = self.made, frame - self.at
        hop = offset / HOP

        def deck(song: Song, trace: DeckTrace) -> DeckView:
            index = np.arange(len(trace.gain))
            i = min(max(int(hop), 0), len(index) - 1)
            position = trace.position_s[i] + (hop - i) * HOP / SR * trace.rate[i]
            gain = float(np.clip(np.interp(hop, index, trace.gain), 0, 1))
            return DeckView(song, max(0.0, float(position)), float(trace.rate[i]), gain)

        new_slot = other(self.slot)
        share = float(np.interp(hop, np.arange(len(made.crossfade)), made.crossfade))
        length = max(1, made.end - made.start)
        progress = (offset - made.start) / length
        return View(
            {self.slot: deck(self.old, made.a), new_slot: deck(self.new, made.b)},
            new_slot if offset >= made.land else self.slot,
            share if new_slot == "b" else 1 - share,
            (self.name, self.tier, progress) if 0 <= progress <= 1 else None,
        )


Segment = Solo | Blend


class Mixer:
    """Segments in order; each runs until the next one starts. The last is open-ended.

    `cursor` is the next frame to mix. Output comes LOOKAHEAD frames later through the limiter, and the first
    LOOKAHEAD frames are dropped, so frame numbers in the ring buffer equal frame numbers here.
    """

    def __init__(self) -> None:
        self.segments: tuple[Segment, ...] = ()
        self.cursor = 0
        self._limiter = Limiter()
        self._primed = False
        self._lock = threading.Lock()  # render and control threads only

    @property
    def last_solo(self) -> Solo | None:
        last = self.segments[-1] if self.segments else None
        return last if isinstance(last, Solo) else None

    @property
    def idle(self) -> bool:
        """Nothing left to play: the last song's file has run out."""
        last = self.last_solo
        return last is None or self.cursor >= last.runs_out + LOOKAHEAD

    def start(self, song: Song, slot: Slot, source: int = 0) -> Solo:
        """Play a song from here on. Only for when nothing is playing."""
        with self._lock:
            solo = Solo(song, slot, self.cursor, source)
            self.segments = (*self.segments[-3:], solo)
            return solo

    def install(self, blend: Blend, instead_of: Blend | None = None) -> Solo | None:
        """Add a transition after the last song, or swap a waiting one for it. None if it's too late."""
        with self._lock:
            keep = self.segments
            if instead_of is not None:
                if instead_of not in keep or instead_of.at <= self.cursor:
                    return None
                keep = keep[: keep.index(instead_of)]
            solo = keep[-1] if keep else None
            if not isinstance(solo, Solo) or solo.song.id != blend.old.id:
                return None
            if blend.at <= max(self.cursor, solo.at) or blend.at > solo.runs_out:
                return None
            after = Solo(blend.new, other(blend.slot), blend.at + len(blend.made.audio), blend.made.b_to)
            self.segments = (*keep, blend, after)
            return after

    def withdraw(self, blend: Blend) -> bool:
        """Take a waiting transition off again, so the song before it plays on. False if it's too late."""
        with self._lock:
            if blend not in self.segments or blend.at <= self.cursor:
                return False
            self.segments = self.segments[: self.segments.index(blend)]
            return True

    def replace_song(self, song: Song) -> None:
        """Same audio, new grid (after a nudge). Rendered transitions keep the old one."""
        with self._lock:
            self.segments = tuple(
                replace(s, song=song) if isinstance(s, Solo) and s.song.id == song.id else s
                for s in self.segments
            )

    def forget_before(self, frame: int) -> None:
        """Drop segments nobody will ask about again, so their audio can be freed."""
        with self._lock:
            keep = 0
            while keep + 1 < len(self.segments) and self.segments[keep + 1].at < frame:
                keep += 1
            self.segments = self.segments[keep:]

    def at(self, frame: int) -> Segment | None:
        found = None
        for segment in self.segments:
            if segment.at <= frame:
                found = segment
        return found

    def render(self, frames: int) -> np.ndarray:
        with self._lock:
            mix = np.zeros((frames, 2), dtype=np.float32)
            done = 0
            while done < frames:
                now = self.cursor + done
                segment = self.at(now)
                later = [s.at for s in self.segments if s.at > now]
                count = min(frames - done, min(later) - now if later else frames)
                if segment is not None:
                    mix[done : done + count] = segment.audio(now, count)
                done += count
            self.cursor += frames
        out = np.empty_like(mix)
        self._limiter.process(mix, out)
        if not self._primed:
            self._primed = True
            return out[LOOKAHEAD:]
        return out
