"""The new song drops as it is, then gets 4 bars of another genre's drums before it carries on."""

from __future__ import annotations

import random
from typing import ClassVar, Literal

from dj.engine.fx import Groove, Pump
from dj.engine.grid import BAR
from dj.engine.transitions import RenderPlan, TransitionContext
from dj.engine.transitions.wild.base import (
    Choice,
    Settings,
    WildMove,
    covered_cut_settings,
    covered_entry,
    exits,
    rate,
)
from dj.engine.transitions.wild.build import VOICE_GAIN, Builder
from dj.engine.transitions.wild.keys import kick_hz
from dj.engine.transitions.wild.song import Part

FLIP = 16.0
# Where a chopped bar puts its word: (beat, longest it may last). The last one says it in full.
CHOPS = ((0.0, 0.5), (0.5, 0.5), (1.0, 0.5), (1.5, 0.25), (1.75, 0.25), (2.0, 2.0))


class Flip(WildMove):
    kind: ClassVar[Literal["jersey", "dembow", "house"]]
    tempos: ClassVar[tuple[float, float]]
    bass: ClassVar[float]  # how much of the song's own bass stays
    pump: ClassVar[float]
    chops = False

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if not b.known:
            return None
        low, high = self.tempos
        double = not low <= ctx.in_bpm <= high and low <= 2 * ctx.in_bpm <= high
        if not double and not low <= ctx.in_bpm <= high:
            return None
        ways, fold = exits(a, ctx.bars, early=2.5), b.side.fold

        def cost(src: float, at: float) -> float:
            start, end = src + at * fold, src + (at + FLIP) * fold
            edges = (0 if b.safe(start) else 0.5) + (0 if b.safe(end) else 0.5)
            thin = 1 - min(1, b.plays("other", start, end)) + 1 - b.sung_share(start, end)
            low = 0.5 * b.plays("bass", start, end) if self.kind == "jersey" else 0.0
            return edges + thin + low + at / 64 + abs(src) / 64

        spots = []
        for src in b.phrases(-32 * fold, 128 * fold):
            voice_from = b.voice_in(src)
            if voice_from is None or voice_from >= src + 8 * fold or not b.strong(src):
                continue
            for at in (16.0, 32.0):
                start, end = src + at * fold, src + (at + FLIP) * fold
                if b.sung_share(start, end) >= 0.5 and end + 8 * fold < b.length:
                    spots.append((cost(src, at), src, at))
        if not spots or not ways:
            return None
        spent, src, at = min(spots)
        entry = covered_cut_settings(a, b, ctx, src)
        if entry["voice_end"] is None:
            return None
        chopped = []
        if self.chops:
            for bar in (1, 3):
                start, end = src + (at + bar * BAR) * fold, src + (at + (bar + 1) * BAR) * fold
                words = [w for w in b.word_starts(start, end - fold) if b.between_words(w[0])]
                if b.safe(start) and b.safe(end) and words:
                    word = dice.choice(words[:3])
                    chopped.append([bar, word[0], min(word[1], end)])
        return rate(ways[0].cost + spent), {
            **entry, "flip": at, "double": double, "hz": round(kick_hz(b.key), 3), "chops": chopped,
            "drum_bar": entry["snare_bar"],
        }  # fmt: skip

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, fold = s["land"], m.fold("b")
        covered_entry(m, s)
        m.clips.pop()  # the open end of the new song: the flip goes into it
        swap, begin = land + (s["voice_from"] - s["src"]) / fold, land + s["flip"]
        src, end = s["src"] + s["flip"] * fold, begin + FLIP
        m.add("b", swap, begin - swap, s["voice_from"])
        m.add("b", begin + m.feel, FLIP, s["drum_bar"], source="drums", src_beats=8 * fold,
              fn=Groove(self.kind, s["hz"], s["double"]))  # fmt: skip
        pump = Pump(self.pump, 2 if s["double"] else 1, round(-s["feel_ms"] / 1000, 4))
        m.add("b", begin, FLIP, src, source="other", fn=pump, src_beats=FLIP * fold)
        if self.bass:
            m.add("b", begin, FLIP, src, source="bass", fn=pump, src_beats=FLIP * fold,
                  gain=((begin, self.bass),))  # fmt: skip
        chops = {bar: (start, stop) for bar, start, stop in s["chops"]}
        run = begin  # unbroken voice between the chopped bars
        for bar in range(5):
            if bar < 4 and bar not in chops:
                continue
            at = begin + bar * BAR
            self._sing(m, run, min(at, end), src + (run - begin) * fold)
            run = at + BAR
            if bar < 4:
                start, stop = chops[bar]
                for beat, longest in CHOPS:
                    m.add("b", at + beat, min(longest, (stop - start) / fold), start, source="vocals",
                          gain=((at, VOICE_GAIN),), low_db=((at, -12.0),))  # fmt: skip
        tail = end + 2 * BAR
        m.add("b", end, 2 * BAR, src + FLIP * fold)
        return m.plan(land, tail, f"dropped straight, then a {self.kind} flip", end=end)

    @staticmethod
    def _sing(m: Builder, at: float, until: float, src: float) -> None:
        m.add("b", at, until - at, src, source="vocals", gain=((at, 1.0), (at + 0.5, 1.15)))


class JerseyFlip(Flip):
    """Five kicks a bar, no bass, the melody pumping and every other bar of the voice chopped."""

    name = "jersey_flip"
    kind = "jersey"
    tempos = (122.0, 160.0)
    bass, pump, chops = 0.0, 0.3, True


class DembowFlip(Flip):
    name = "dembow_flip"
    kind = "dembow"
    tempos = (84.0, 112.0)
    bass, pump = 1.0, 0.55


class HouseFlip(Flip):
    name = "house_flip"
    kind = "house"
    tempos = (112.0, 140.0)
    bass, pump = 1.0, 0.8
