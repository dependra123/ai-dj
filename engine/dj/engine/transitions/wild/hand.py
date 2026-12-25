"""Sample 17. Source takes in beats from the first downbeat, as in mix_wild/build.py."""

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np

from dj.engine.fx import Groove
from dj.engine.stretch import stretch_span
from dj.engine.transitions import Deck, FxContext, Lane, RenderPlan, Sweep, TransitionContext
from dj.engine.transitions.wild.base import Choice, Settings, WildMove, exits, rate
from dj.engine.transitions.wild.build import Builder, in_range
from dj.engine.transitions.wild.keys import kick_hz
from dj.engine.transitions.wild.song import Part, snap

NUDGE = {"43a37adf": -.017, "1075a0fd": -.013, "f248d0d3": -.006,
         "c452453d": -.016, "eb6b79b4": -.006}


Turn = tuple[Deck, float, float, float, float, float]


def marks(part: Part, beats: Iterable[float]) -> dict[str, float]:
    """Freeze each pickup against its local beat grid, including the script's file offset."""
    grid = part.side.grid
    shift = NUDGE.get(part.side.track_id[:8], 0.)
    return {str(x): part.src(grid.time_at(grid.downbeats[0] + x) + shift) for x in beats}


# POWER into Stronger: the chant that starts at beat 192, and where it may end (beats after that).
CHANT = (("c452453d", "eb6b79b4"), 192., 9., 11.5)


def part_at(part: Part, beat: float) -> float:
    return marks(part, [beat])[str(beat)]


class Take(WildMove):
    """Only the recordings whose takes were marked by hand."""
    enabled = False
    pairs: dict[tuple[str, str], tuple[float, int, int]] = {}
    turns: tuple[Turn, ...] = ()
    starts: tuple[Sequence[float], Sequence[float]] = ((), ())

    def section(self, m: Builder, s: Settings) -> None:
        raise NotImplementedError

    def choose(
        self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random
    ) -> Choice | None:
        pair = (a.side.track_id[:8], b.side.track_id[:8])
        if pair not in self.pairs or not b.known or not all(
            part.side.analysis.downbeats for part in (a, b)
        ):
            return None
        bpm, length, drop = self.pairs[pair]
        old_bpm = {24: 100., 16: 156.}.get(length, bpm)
        if not in_range(bpm / b.side.bpm) or not in_range(old_bpm / a.side.bpm):
            return None
        if length == 56 and b.side.fold != 1:
            return None
        pickup = .82 if self.name == "call_and_response" else .01 if self.name == "argument" else 0
        # Cues are phrases, about 8 bars apart: look that far, or breaths past bar 4 are never found.
        ways = exits(a, 8, early=4, late=-pickup)
        if not ways:
            return None
        way = ways[0]
        fold = b.side.fold
        left, right = (marks(part, [*beats, *(x for d, x, *_ in self.turns if d == deck)])
                       for part, beats, deck in zip((a, b), self.starts, "ab", strict=True))
        extra = {}
        if pair == CHANT[0]:  # wordless, so the word timings don't have it: cut where the voice is quietest
            first, soonest, latest = CHANT[1:]
            start = part_at(a, first)
            extra["chant"] = [snap(a, start, start + .3), snap(a, start + soonest, start + latest)]
        return rate(way.cost), {
            **extra, "begin": way.land, "end_voice": way.line.end, "bpm": bpm / fold,
            "land": way.land + length / fold, "src": right[str(drop)],
            "left": left, "right": right, "length": length, "turns": list(map(list, self.turns)),
        }

    def tempo(self, ctx: TransitionContext, s: Settings) -> Lane:
        return ((s["begin"], ctx.out.bpm), (s["begin"], s["bpm"]),
                (s["land"], s["bpm"]), (s["land"], ctx.in_bpm))

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        m.nudge = 0.  # Already included in the marked sources.
        m.old_song(s["end_voice"], s["begin"])
        self.section(m, s)
        m.snares(s["land"], s["src"])
        tail = m.new_song(s["land"], s["src"], None)
        return m.plan(s["land"], tail, self.name)


def repeated_calls(start: float, stop: float, gain: float, *placements: float) -> Iterable[Turn]:
    for at in placements:
        yield ("a", start, stop, at, gain, 0)


# §3 say(): side, take, end, placement, gain, echo send.
CALLS: tuple[Turn, ...] = (
    # The script throws the last word of this line into an echo (.5). The listener found it weird (Dec 24).
    ("a", 35.18, 41.95, -.82, 1.35, 0), ("b", 135.5, 143.52, 7.5, 1.15, .35),
    ("a", 45.98, 49.95, 15.98, 1.35, .3), ("b", 139.82, 143.52, 19.82, 1.15, .3),
    ("a", 53.98, 57.95, 23.98, 1.35, .3), ("b", 143.78, 147.52, 27.78, 1.15, .3),
    ("a", 45.98, 47.85, 31.98, 1.35, 0), ("b", 138.33, 139.52, 34.33, 1.2, .25),
    ("a", 53.98, 55.8, 35.98, 1.35, 0), ("b", 138.33, 139.52, 38.33, 1.2, .25),
    *repeated_calls(45.98, 46.58, 1.35, 39.98, 40.98),
    ("b", 138.33, 139.52, 42.33, 1.2, 0),
    *repeated_calls(53.98, 54.5, 1.3, 43.98, 44.98, 45.98, 46.48, 46.98, 47.48),
)


def say(m: Builder, s: Settings, turns: Iterable[Turn]) -> None:
    for deck, start, stop, at, gain, send in turns:
        zero = s["left" if deck == "a" else "right"][str(start)] - start
        step = 1 if s["bpm"] == 150 and deck == "a" else .5
        end = m.voice(deck, s["begin"] + at, zero + start, zero + stop, gain=gain,
                      last=zero + stop - .75, ring=5 * step if send else 0, repeat=step)
        if send:
            clip = m.clips[-1]
            assert clip.echo is not None
            echo = replace(clip.echo, feedback=((end, .55),),
                           wet=((end - .75, gain * send), (end + 4 * step, gain * send),
                                (end + 5 * step, 0.)))
            m.clips[-1] = replace(clip, echo=echo)


class CallAndResponse(Take):
    name = "call_and_response"
    chops_words = True
    min_bars = 18
    pairs = {("22ee9fa6", "43a37adf"): (93.4, 56, 20)}
    turns = CALLS
    edges = (0, 8, 16, 20, 24, 28, 32, 34, 36, 38, 40, 42, 44, 44.5, 45, 45.5, 46, 48)
    starts = ([36 + x % 24 for x in edges[::2]], [12.46, 20, 136, *(136 + x for x in edges[1::2])])

    def section(self, m: Builder, s: Settings) -> None:
        t = s["begin"]
        for i, (x, y) in enumerate(pairwise(self.edges)):
            deck: Deck = "b" if i % 2 else "a"
            src = s["right"][str(136 + x)] if deck == "b" else s["left"][str(36 + x % 24)]
            m.add(deck, t + x, y - x, src, source="drums", gain=((t + x, 1.05),))
        m.hats(t, t + 48, s["left"]["36"])
        say(m, s, s["turns"])
        m.snares(t + 48, s["right"]["136"], 8)
        m.add("b", t + 48.46, 7.54, s["right"]["12.46"], gain=((t + 48, 1.5),))
        # The script's kicks and hats: they carry the beat until the sung intro comes in, 0.46 beats late.
        for at in (48, 52):
            m.add("a", t + at, 4, s["left"]["36"], source="drums", src_beats=4, gain=((t + at, 1.),),
                  fn=Groove("house", kick_hz(m.a.key)))
        m.add("a", t + 48, 8, s["left"]["36"], source="drums",
              sweeps=(Sweep("hpf", ((t + 48, 350),)),), gain=((t + 48, .55), (t + 56, .8)))


@dataclass(frozen=True)
class Pulse:
    """Map a fixed count of outgoing beats onto an independent incoming clock."""
    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        return stretch_span(audio, np.array([0., float(len(audio))]), fx.frames_out, fx.frames_out)


class TempoPivot(Take):
    name = "tempo_pivot"
    min_bars = 10
    pairs = {("1075a0fd", "f248d0d3"): (150, 24, 16),
             ("c452453d", "eb6b79b4"): (104, 16, 120)}
    starts = ((128, 192), (0, 1.5, 16, 56, 120))

    def section(self, m: Builder, s: Settings) -> None:
        t, land, f = s["begin"], s["land"], m.fold("b")
        a, b = s["left"], s["right"]["0"]
        if s["length"] == 24:
            mid = (t + land) / 2
            m.add("a", t, land - t, a["128"], source="drums", fn=Pulse(), src_beats=16,
                  gain=((mid, 1.), (land, .55)),
                  # From 120 Hz, where the script starts at 40: its kick lands on the new song's bass here.
                  sweeps=(Sweep("hpf", ((mid, 120), (land, 900))),))
            m.bed("a", t, mid, a["128"], ("bass", "other"), ((t, 1.1), (mid, .11)),
                  fn=Pulse(), src_beats=8)
            split = t + 8 / f
            m.bed("b", t, split, b, gain=((t, 1.62), (split, 1.8)))
            m.bed("b", split, land, b, gain=((split, 1.8),))
            for start, end, level in ((t, split, 3.), (split, land, 1.6)):
                m.add("b", start, end - start, b, source="other", sweeps=(Sweep("hpf", ((start, 250),)),),
                      gain=((start, level), (end, level if start == t else .48)))
            m.add("b", split + 1.5 / f, 14.5 / f, s["right"]["1.5"], source="vocals",
                  gain=((split + 13.84 / f, 1.7), (split + 13.85 / f, .65)))
        else:
            mid = t + (land - t) * 2 / 3
            m.bed("a", t, land, a["192"], fn=Pulse(), src_beats=24,
                  gain=((mid, 1.1), (land, .77)), sweeps=(Sweep("hpf", ((mid, 40), (land, 500))),))
            m.add("a", t, mid - t, a["192"], source="other", fn=Pulse(), src_beats=16,
                  gain=((t, 1.1), (mid, .33)), sweeps=(Sweep("hpf", ((t, 250),)),))
            if "chant" in s:  # the record's own chant over this bar of it, done before the new singer starts
                x, y = s["chant"]
                scale = (land - t) / 24
                at, stop = t + (x - a["192"]) * scale, t + (y - a["192"]) * scale
                m.add("a", at, stop - at, x, source="vocals", fn=Pulse(), src_beats=y - x,
                      gain=((at, 0.), (at + .1, 1.35), (stop - .3, 1.35), (stop, 0.)))
            m.add("b", t, land - t, s["right"]["56"], source="drums", gain=((t, .2), (land, .9)),
                  sweeps=(Sweep("hpf", ((t, 1500), (land, 200))),))
            m.voice("b", t + 8 / f, b, b + 8.03, gain=1.35, last=b + 7.28, ring=2, repeat=.5)


class Argument(Take):
    name = "argument"
    min_bars = 18
    pairs = {("f248d0d3", "c452453d"): (150, 56, 96)}

    starts = ((96, 144, 176, 336), (88, 96))
    turns: tuple[Turn, ...] = (
            ("b", 63.99, 71.82, -.01, 1.25, .25), ("a", 146, 148.68, 10, 1.35, .45),
            ("b", 71.95, 79.95, 15.95, 1.25, .25), ("a", 149.9, 152.85, 25.9, 1.35, .45),
            ("b", 80.03, 87.93, 32.03, 1.25, .25), ("a", 177.85, 184.88, 41.85, 1.35, .35),
    )

    def section(self, m: Builder, s: Settings) -> None:
        t = s["begin"]
        for at, src in enumerate((144, 176, 336)):
            m.bed("a", t + 16 * at, t + 16 * (at + 1), s["left"][str(src)])
        say(m, s, s["turns"])
        m.add("a", t + 48, 8, s["left"]["96"], source="drums",
              gain=((t + 48, .8),), sweeps=(Sweep("hpf", ((t + 48, 150),)),))
        m.add("b", t + 48, 8, s["right"]["88"], gain=((t + 48, 1.2),))
