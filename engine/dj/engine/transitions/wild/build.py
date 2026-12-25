"""Puts a move together from parts that already follow docs/MIX-FEEDBACK.md.

Every voice goes through `voice` (whole lines, the last word thrown into an echo) and every instrumental
through `bed`, so no move has to deal with edges, stretching or echo timing itself. Plan beats throughout.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from dj.engine.fx import ChopBeats, Groove, SnareBuild
from dj.engine.fx.common import Late
from dj.engine.grid import BAR
from dj.engine.stretch import SPEEDS
from dj.engine.tempo import TempoMap
from dj.engine.transitions import (
    AudioFn,
    Clip,
    Deck,
    Echo,
    FxCue,
    FxName,
    Lane,
    Overlay,
    Params,
    RenderPlan,
    Sweep,
    TransitionContext,
)
from dj.engine.transitions.wild.song import STEMS, Part

LOW, HIGH = float(SPEEDS.min()) + 0.01, float(SPEEDS.max()) - 0.01  # what the stretcher can do
VOICE_GAIN = 1.2


def in_range(ratio: float) -> bool:
    return LOW <= ratio <= HIGH


class Builder:
    def __init__(
        self, ctx: TransitionContext, a: Part, b: Part, tempo: tuple[tuple[float, float], ...]
    ) -> None:
        self.ctx, self.a, self.b = ctx, a, b
        self.tempo = tempo
        self.map = TempoMap(list(tempo))
        self.nudge = 0.0  # song beats: moves the new song so its drums hit with the old ones
        self.feel = 0.0  # plan beats: both songs' hits sit this far off the grid, so new drums go there too
        self.mute_from: float | None = None  # where the old voice is switched off; None = ask the lyrics
        self.clips: list[Clip] = []
        self.cues: list[FxCue] = []
        self.overlays: list[Overlay] = []

    def part(self, deck: Deck) -> Part:
        return self.a if deck == "a" else self.b

    def fold(self, deck: Deck) -> float:
        return self.part(deck).side.fold

    def add(self, deck: Deck, at: float, beats: float, src: float, **how: Any) -> None:
        if at < 0:  # a word or a drum that began before the move did
            if "fn" in how:  # an effect decides by itself what goes where, so it has to be made in full
                how["src_beats"] = how.get("src_beats") or beats * self.fold(deck)
                how["fn"] = Late(how["fn"], self.map.seconds(0) - self.map.seconds(at))
            else:
                src -= at * self.fold(deck)
            at, beats = 0.0, beats + at
        begins = self.tempo[0][0]
        if deck == "a" and at == 0 and 0 < begins < beats and self.tempo[0] != self.tempo[-1]:
            # Stay on the untouched file until the tempo starts to move, so the join into the move is exact.
            self.add(deck, 0, begins, src, **how)
            self.add(deck, begins, beats - begins, src + begins, **how)
        elif beats > 1e-6:
            # At its own tempo the song plays by itself. Following the plan would look past the clip's end,
            # and right after it there may be a tempo jump that no stretcher can do.
            if deck == "b":
                src += self.nudge
            if "fn" not in how and "follow" not in how and self.native(deck, at, at + beats):
                how["follow"] = False
            self.clips.append(Clip(deck, at, beats, src, **how))

    def native(self, deck: Deck, first: float, last: float) -> bool:
        """Does the plan run at exactly this song's tempo from first to last?"""
        own = self.part(deck).side.bpm / self.fold(deck)
        inside = [b for b, _ in self.tempo if first < b < last]
        return all(abs(self.map.bpm(b) - own) < 1e-9 for b in (first + 1e-6, *inside, last - 1e-6))

    def reach(self, deck: Deck, start: float, end: float) -> float:
        """During a climb: the last beat the old song can be stretched to, or the new one's first."""
        own = self.part(deck).side.bpm / self.fold(deck)
        steps = [start + i / 4 for i in range(round((end - start) * 4) + 1)]
        good = [b for b in steps if in_range(1 + (self.map.bpm(b) / own - 1) * 1.1)]
        return (max(good) if deck == "a" else min(good)) if good else (start if deck == "a" else end)

    def cue(self, name: FxName, at: float, beats: float, params: Params | None = None) -> None:
        self.cues.append(FxCue(name, at, beats, params or {}))

    def later(self, at: float, seconds: float) -> float:
        return self.map.beat(self.map.seconds(at) + seconds)

    def voice(
        self, deck: Deck, at: float, src: float, end: float, *, last: float | None = None, ring: float = 0.0,
        follow: bool = True, gain: float = VOICE_GAIN, joined: bool = False,
        onward: bool = False, repeat: float = 0.75, echo_bpm: float | None = None,
    ) -> float:  # fmt: skip
        """Sing src..end from plan beat `at`; the word at `last` echoes on for `ring` beats. Returns the end.

        joined: the same voice is already running in the full song, so there is no level jump.
        onward: the full song picks the voice up where this stops, so it doesn't fade first.
        """
        part, fold = self.part(deck), self.fold(deck)

        def when(position: float) -> float:
            if follow:
                return at + (position - src) / fold
            return self.later(at, (position - src) * part.beat_s)

        stop = when(end)
        level: Lane = ((at, 1.0), (at + 1, gain)) if joined else ((at, gain),)
        if onward:
            level = (*level, (max(at, stop - 1), gain), (stop, 1.0))
        else:
            level = (*[p for p in level if p[0] < stop - 0.05], (stop - 0.04, gain), (stop, 0.0))
        echo = None
        if ring > 0 and last is not None:
            word = max(at, when(last))
            # Repeats fall on the beat of whatever is playing while they are heard.
            heard_at = echo_bpm or self.map.bpm(stop + 0.01)
            echo = Echo(
                beats=repeat * self.map.bpm(at) / heard_at,
                send=((word - 0.03, 0.0), (word, 1.0), (stop - 0.04, 1.0), (stop, 0.0)),
                feedback=((stop, 0.62),),
                wet=((stop - 0.3, 0.5), (stop, 0.9), (stop + ring * 0.6, 0.7), (stop + ring, 0.0)),
                damp=0.3,
            )
            self.cue("echo", stop, ring, {"beats": repeat, "feedback": 0.62})
        self.add(
            deck, at, stop - at + (ring if echo else 0.0), src, source="vocals", gain=level,
            low_db=((at + 0.5, 0.0), (at + 2, -12.0)) if joined else ((at, -12.0),), echo=echo,
            follow=follow and not self.native(deck, at, stop),
        )  # fmt: skip
        return stop

    def throw(self, deck: Deck, word: float, end: float, ring: float, repeat: float = 0.75) -> None:
        """Only the echo of a word that the full song is singing at the same time."""
        # Behind the word the clip is silent, so a tempo jump under its echo needn't bend it.
        self.add(
            deck, word, end - word + ring, word, source="vocals", gain=((word, 0.0),),
            low_db=((word, -12.0),), follow=not self.native(deck, word, end),
            echo=Echo(
                beats=repeat, send=((word, 1.0), (end - 0.04, 1.0), (end, 0.0)), feedback=((end, 0.62),),
                wet=((end - 0.3, 0.3), (end, 0.9), (end + ring * 0.6, 0.7), (end + ring, 0.0)), damp=0.3,
            ),
        )  # fmt: skip
        self.cue("echo", end, ring, {"beats": repeat, "feedback": 0.62})

    def bed(
        self, deck: Deck, at: float, until: float, src: float, stems: tuple[str, ...] = STEMS,
        gain: Lane = ((0.0, 1.0),), **how: Any,
    ) -> None:  # fmt: skip
        """The song without its voice."""
        for stem in stems:
            self.add(deck, at, until - at, src, source=stem, gain=gain, **how)

    def old_song(self, voice_ends: float, until: float, **how: Any) -> None:
        """The outgoing song untouched to the end of a line, then without its voice up to `until`."""
        if self.mute_from is None:
            cut = self.a.sings(voice_ends + 0.1, until) or not self.a.finished(until)
            again = voice_ends < until and cut
            self.mute_from = voice_ends if again else until
        full = min(self.mute_from, until)
        self.add("a", 0, full, 0, **how)
        if full < until:
            self.bed("a", full, until, full, **how)

    def new_song(self, land: float, src: float, voice_from: float | None, beats: float = 2.0 * BAR,
                 until: float = 0.0) -> float:  # fmt: skip
        """The incoming song from its drop to the end of the plan. Its voice waits for `voice_from`."""
        end = max(land + beats, until)
        if voice_from is not None and voice_from > src + 1e-6:
            swap = land + (voice_from - src) / self.fold("b")
            self.bed("b", land, swap, src)
            end = max(end, swap + BAR)
            self.add("b", swap, end - swap, voice_from)
        else:
            self.add("b", land, end - land, src)
        self.cue("drop", land, 1, {"on": 1.0})
        return end

    def snares(self, land: float, bar: float, beats: float = 4.0) -> None:
        """The new song's snare building up to the drop. `bar` is where to borrow it from."""
        at = land - beats
        self.add(
            "b", at + self.feel, beats, bar, source="drums", fn=SnareBuild(), src_beats=float(BAR),
            gain=((at, 0.8), (land, 1.1)),
        )  # fmt: skip

    def hats(self, at: float, until: float, bar: float, gain: float = 0.5) -> None:
        """Light hats and claps over a stretch that would have holes between its hits, as in sample 16."""
        for beat in np.arange(at, until, BAR).tolist():
            self.add(
                "a", beat, min(float(BAR), until - beat), bar, source="drums", src_beats=float(BAR),
                fn=Groove("house", fill=False), gain=((beat, gain),),
                sweeps=(Sweep("hpf", ((beat, 5000.0),)),),
            )  # fmt: skip

    def tease(self, land: float, src: float, beats: float, stem: str = "other", level: float = 0.8) -> None:
        """The new song's melody fading up behind a filter, in time with the old one."""
        at = land - beats
        self.add(
            "b", at, beats, src - beats * self.fold("b"), source=stem,
            gain=((at, 0.15), (land - 1, level)),
            sweeps=(Sweep("lpf", ((at, 350.0), (land, 8000.0))),), low_db=((at, -18.0),),
        )  # fmt: skip
        self.cue("filter", at, beats, {"kind": "lpf", "from_hz": 350.0, "to_hz": 8000.0})

    def chopped_drums(
        self, deck: Deck, at: float, until: float, src: float, gain: Lane, sweeps: tuple[Sweep, ...] = (),
        stem: str = "drums",
    ) -> None:  # fmt: skip
        """Drums that follow the plan's tempo however far it moves, one hit per beat re-placed."""
        part, fold = self.part(deck), self.fold(deck)
        steps = round((until - at) * max(1.0, fold))
        each = (until - at) / steps  # plan beats per chop
        begin = self.map.seconds(at)
        fn: AudioFn = ChopBeats(
            tuple(round(i * each * fold * part.beat_s, 6) for i in range(steps)),
            tuple(round(self.map.seconds(at + i * each) - begin, 6) for i in range(steps)),
        )
        self.add(
            deck, at, until - at, src, source=stem, fn=fn, src_beats=(until - at) * fold + 1, gain=gain,
            sweeps=sweeps,
        )  # fmt: skip

    def plan(self, land: float, tail: float, notes: str, peak: float | None = None, start: float = 0.0,
             end: float | None = None) -> RenderPlan:  # fmt: skip
        return RenderPlan(
            clips=tuple(self.clips), tempo=self.tempo, start=start, land=land,
            peak=land if peak is None else peak, end=min(tail, land + 2 * BAR) if end is None else end,
            tail_end=tail, overlays=tuple(self.overlays), cues=tuple(self.cues), notes=notes,
        )  # fmt: skip


def cut_tempo(ctx: TransitionContext, at: float) -> tuple[tuple[float, float], ...]:
    """The old tempo up to a beat, the new song's own tempo from there."""
    return ((at, ctx.out.bpm), (at, ctx.in_bpm))


def glide_tempo(ctx: TransitionContext, start: float, end: float) -> tuple[tuple[float, float], ...]:
    """From one tempo to the other between two beats."""
    return ((start, ctx.out.bpm), (end, ctx.in_bpm))
