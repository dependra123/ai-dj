"""What every wild move shares: choosing, building, and replaying.

A move works in two steps. `choose` looks at both songs and settles everything into plain settings (numbers,
strings, lists: fit for JSON). `build` turns settings into a RenderPlan and decides nothing. So
`render(ctx) == replay(ctx, settings(ctx))`, and jobs M and N
can store the settings and get the same mix back.

When a pair has no good spot for a move, `fit` is 0 and `render` falls back to the covered cut, which only
needs the old song to finish a line. A move never raises because of the songs it was given.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from typing import Any

from dj.contracts import Tier
from dj.engine.grid import BAR
from dj.engine.transitions import Echo, RenderPlan, TransitionContext
from dj.engine.transitions.clean import carry_drums
from dj.engine.transitions.wild.build import Builder, cut_tempo, in_range
from dj.engine.transitions.wild.song import EDGE_BEATS, Part, Sung, fits_over

Settings = dict[str, Any]
Choice = tuple[float, Settings]  # (fit 0..1, settings)
FALLBACK = "covered_cut"


@dataclass(frozen=True)
class Exit:
    """The old song's last whole line, and the bar line after it."""

    line: Sung
    land: float
    cost: float


def exits(a: Part, bars: int, early: float, late: float = EDGE_BEATS, least: float = 4.0) -> list[Exit]:
    """Ways out of the old song, best first: a line that ends `early`..`late` beats around a bar line."""
    found = []
    for line in a.lines:
        if line.end < 1.0 or line.end - line.start < 1.0:
            continue
        for bar in range(1, bars + 1):
            land = float(bar * BAR)
            gap = land - line.end
            if land < least or not -late <= gap <= early:
                continue
            if a.uncovers(line.end, land):
                continue
            # Drops sound right on 8-bar marks, a bit less so on 4 and 2.
            spot = 0.0 if land % 16 == 0 else 0.7 if land % 8 == 0 else 1.8
            cost = spot + 0.4 * max(0.0, gap) + 0.04 * land - 0.5 * min(line.level, 1)
            cost += 6 * a.before_a_hook(line.end)
            found.append(Exit(line, land, cost))
    return sorted(found, key=lambda e: e.cost)


def solo_start(line: Sung, land: float) -> float:
    """Beat where the old beat drops out so its last line stands alone: up to a bar before the change."""
    return float(min(max(land - BAR, round(line.start)), land - 1, int(line.end)))


def covered_cut_settings(a: Part, b: Part, ctx: TransitionContext, src: float = 0.0) -> Settings:
    voice_from = b.voice_in(src)
    land = ways[0].land if (ways := exits(a, ctx.bars, early=2.5)) else 2.0 * BAR
    fold = b.side.fold
    common: Settings = {
        "move": FALLBACK,
        "src": src,
        "voice_from": voice_from,
        "snare_bar": b.best_bar("drums", src, src + 64) if b.split else None,
        "tease": b.split and in_range(ctx.out.bpm / ctx.in_bpm)
        and fits_over(a, land - 8, land, b, src - 8 * fold, src),
    }
    for way in ways:
        solo = solo_start(way.line, way.land)
        if solo >= 1 and solo < way.line.end - 0.4 and way.line.start < solo + 1:
            ends = {"voice_end": way.line.end, "last": way.line.last}
            return {**common, "land": way.land, "solo": solo, **ends}
    # No line to end on: leave on the first quiet beat near a bar line.
    lands = [float(bar * BAR) for bar in range(1, ctx.bars + 1)]
    options = [(land, land - k / 8) for land in lands for k in range(17)]
    land, leave = next(((n, x) for n, x in options if a.finished(x)), (lands[0], lands[0]))
    return {**common, "land": land, "solo": leave, "voice_end": None, "last": None}


def covered_entry(m: Builder, s: Settings, beats: float = 2.0 * BAR) -> float:
    """Old song out and new song in, with something ringing over the change. Returns where the plan ends."""
    land, solo = s["land"], s["solo"]
    m.add("a", 0, solo, 0) if s["voice_end"] is not None else None
    if s["voice_end"] is not None:
        m.voice(
            "a", solo, solo, s["voice_end"], last=s["last"], ring=land + BAR + 1 - s["voice_end"],
            follow=False, joined=True, echo_bpm=m.ctx.in_bpm,
        )  # fmt: skip
        # Keep the groove under the last line right up to the bass handoff.
        m.add("a", solo, land - solo, solo, source="drums", follow=False)
        m.add("a", solo, land - solo, solo, source="bass", gain=((solo, 1.0), (land, 0.85)))
        m.add("a", solo, land - solo, solo, source="other", gain=((solo, 1.0), (land, 0.55)))
    else:
        beat = 0.5 * m.ctx.out.bpm / m.ctx.in_bpm
        m.add(
            "a", 0, land + BAR, 0, follow=False, gain=((solo - 0.02, 1.0), (solo, 0.0)),
            echo=Echo(
                beats=beat, send=((solo - 1.02, 0.0), (solo - 1, 1.0), (solo - 0.02, 1.0), (solo, 0.0)),
                feedback=((solo, 0.75),),
                wet=((solo - 0.02, 0.0), (solo, 0.9), (land, 0.6), (land + BAR, 0.0)),
            ),
        )  # fmt: skip
        m.cue("echo", solo, land + BAR - solo, {"beats": 0.5, "feedback": 0.75})
    if s["snare_bar"] is not None:
        m.snares(land, s["snare_bar"])
    if s["tease"]:
        m.tease(land, s["src"], min(8.0, land), level=0.6)
    return m.new_song(land, s["src"], s["voice_from"], beats)


def drum_gap_ms(a: Part, b: Part, land: float, src: float) -> float:
    """How far to move the new song in its file so that both songs' drums land together.

    The live engine may have moved the cue for the same reason already; that part is taken off.
    """
    if not a.split or not b.split:
        return 0.0
    done = (b.side.cue_s - b.side.grid.time_at(b.side.cue_beat)) * 1000
    gap = b.drums_late_ms(src + 16) - a.drums_late_ms(land)
    return round(gap - done, 1) if abs(gap) < 45 else 0.0


class WildMove:
    name = ""
    tier: Tier = "wild"
    min_bars = 4
    synced = False
    finishes_voice = True  # it finds its own breath to leave on, so the phrase start needn't be one
    chops_words = False  # it repeats pieces of words on purpose, so those may be cut inside a word (cuts.py)
    enabled = True  # False: built, but waiting for the listener's yes

    def choose(
        self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random
    ) -> Choice | None:  # pragma: no cover
        raise NotImplementedError

    def build(self, m: Builder, s: Settings) -> RenderPlan:  # pragma: no cover
        raise NotImplementedError

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        return cut_tempo(ctx, s["land"])

    def _choose(self, a: Part, b: Part, ctx: TransitionContext) -> Choice | None:
        if not a.known or not b.split:
            return None
        ctx = replace(ctx, bars=max(ctx.bars, self.min_bars))
        found = self.choose(a, b, ctx, random.Random(f"{self.name}:{ctx.seed}"))
        return None if found is None else (found[0], {**found[1], "move": self.name})

    def settings(self, ctx: TransitionContext) -> Settings:
        """Everything this move decided for this pair, as plain JSON."""
        a, b = Part(ctx.out), Part(ctx.in_, entering=True)
        ctx = replace(ctx, bars=max(ctx.bars, self.min_bars))
        found = self._choose(a, b, ctx)
        chosen = found[1] if found else covered_cut_settings(a, b, ctx)
        nudge = drum_gap_ms(a, b, chosen["land"], chosen["src"])
        made = {**chosen, "nudge_ms": nudge, "feel_ms": min(0.0, a.drums_late_ms(chosen["land"]))}
        # Building must not need the lyrics: they may be gone or read differently when this is replayed.
        trial = self._builder(ctx, a, b, made)
        self._assemble(trial, made)
        declared = {"chops_words": True} if self.chops_words and made["move"] == self.name else {}
        return {**made, "mute_from": trial.mute_from, **declared}

    def replay(self, ctx: TransitionContext, settings: Settings) -> RenderPlan:
        """The same transition again from stored settings."""
        a, b = Part(ctx.out), Part(ctx.in_, entering=True)
        plan = self._assemble(self._builder(ctx, a, b, settings), settings)
        return carry_drums(ctx, plan, ctx.carry)

    def _assemble(self, m: Builder, s: Settings) -> RenderPlan:
        if s["move"] == FALLBACK:
            tail = covered_entry(m, s)
            return m.plan(s["land"], tail, f"{self.name} had no good spot here, so a covered cut")
        return self.build(m, s)

    def _builder(self, ctx: TransitionContext, a: Part, b: Part, s: Settings) -> Builder:
        tempo = cut_tempo(ctx, s["land"]) if s["move"] == FALLBACK else self.tempo(ctx, s)
        m = Builder(ctx, a, b, tempo)
        m.nudge = s["nudge_ms"] / 1000 / b.beat_s
        m.feel = s["feel_ms"] / 1000 * ctx.in_bpm / 60
        m.mute_from = s.get("mute_from")
        return m

    def render(self, ctx: TransitionContext) -> RenderPlan:
        return self.replay(ctx, self.settings(ctx))

    def fit(self, ctx: TransitionContext) -> float:
        """0 also means switched off: the chaos dial never picks a move with no fit."""
        if not self.enabled:
            return 0.0
        found = self._choose(Part(ctx.out), Part(ctx.in_, entering=True), ctx)
        return found[0] if found else 0.0


def rate(cost: float, base: float = 0.9) -> float:
    """Turn a cost (0 = perfect) into a fit between 0.1 and base."""
    return max(0.1, base - 0.08 * max(0.0, cost))
