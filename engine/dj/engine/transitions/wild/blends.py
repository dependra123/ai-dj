"""Moves where both songs run in time together: one owns the voice, one owns the bass."""

from __future__ import annotations

import random
from difflib import SequenceMatcher
from functools import lru_cache
from typing import ClassVar

from dj.contracts import Tier
from dj.engine.grid import BAR
from dj.engine.transitions import RenderPlan, Sweep, TransitionContext, fade
from dj.engine.transitions.wild.base import Choice, Settings, WildMove, exits, rate
from dj.engine.transitions.wild.build import Builder, glide_tempo, in_range
from dj.engine.transitions.wild.keys import clash
from dj.engine.transitions.wild.song import Part, fits_over


class VoiceOver(WildMove):
    """The old voice carries on over the new beat, then hands over between two sentences.

    The new melody creeps in behind a filter, the beats swap on a bar line in the middle of the rap, the last
    word gets a delay throw, and only then does the new voice start its own line.
    """

    synced = True
    lead = 8.0  # beats the new melody is heard before the swap
    sing: ClassVar[tuple[float, float, float]]  # fewest, wanted and most beats of old voice over the new beat

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if not b.known or ctx.gap > 0.12 or not in_range(ctx.in_bpm / ctx.out.bpm):
            return None
        if clash(a.key, b.key) > 1:
            return None
        fewest, wanted, most = self.sing
        land = self.lead
        best: tuple[float, Settings] | None = None
        fold = b.side.fold
        for line in a.lines:
            over = line.end - land
            if not fewest <= over <= most or line.end > ctx.bars * BAR:
                continue
            if a.sung_share(land, line.end) < 0.55:
                continue  # nobody there: the new beat would play on its own
            for src in b.phrases(-32 * fold, 128 * fold):
                bed = b.bed(src, src + over * fold)
                if bed < 0.35:
                    continue
                # The new beat has to be full from its first beat, or the floor drops from under the voice.
                opens = min(b.steady("drums", src, src + BAR * fold), b.steady("bass", src, src + BAR * fold))
                for reply in b.lines:
                    gap = land + (reply.start - src) / fold - line.end
                    if not 0.1 <= gap <= 8:
                        continue
                    cost = (
                        abs(over - wanted) * 0.12 + abs(gap - 1) * 0.5 + (1 - bed) * 2
                        + max(0.0, 0.7 - opens) * 4 + abs(src) / 64
                        + clash(a.key, b.key) * 0.3 + 10 * ctx.gap
                        + (1 - a.sung_share(land, line.end)) * 2 - min(line.level, 1)
                    )  # fmt: skip
                    if best is None or cost < best[0]:
                        if not fits_over(a, land, line.end, b, src, src + over * fold):
                            break
                        early = fits_over(a, 0, land, b, src - land * fold, src)
                        best = cost, {
                            "land": land, "voice_end": line.end, "last": line.last, "src": src,
                            "reply": reply.start, "tease": "other" if early else "drums",
                        }  # fmt: skip
        return (rate(best[0]), best[1]) if best else None

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        return glide_tempo(ctx, 1, s["land"])

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, end = s["land"], s["voice_end"]
        m.add("a", 0, land, 0, low_db=((land - 4, 0.0), (land - 1, -12.0), (land, -24.0)))
        m.voice("a", land, land, end, last=s["last"], ring=4.0, joined=True)
        m.tease(land, s["src"], land, s["tease"])
        tail = m.new_song(land, s["src"], s["reply"], until=end + 4)
        return m.plan(land, tail, f"old voice over the new beat for {end - land:.0f} beats", end=end)


class AcapellaOverBeat(VoiceOver):
    """8 bars or so of the old acapella on the new instrumental: the approved mashup."""

    name = "acapella_over_beat"
    min_bars = 11
    sing = (16.0, 32.0, 36.0)


class VocalHandover(VoiceOver):
    """The short version: finish the sentence over the new beat, throw the last word, next rapper starts."""

    name = "vocal_handover"
    min_bars = 7
    sing = (1.0, 8.0, 19.0)


class DoubleDrop(WildMove):
    """The new song's voice on the old song's drums, until its own beat drops underneath on the 1."""

    name = "double_drop"
    min_bars = 8
    synced = True

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if not b.known or ctx.gap > 0.12:
            return None
        fold = b.side.fold
        if clash(a.key, b.key) > 1:
            return None
        best: tuple[float, Settings] | None = None
        for land in (16.0, 24.0, 32.0):
            if land > ctx.bars * BAR:
                continue
            for src in b.phrases(-16 * fold, 96 * fold):
                for first in b.lines:
                    enters = land + (first.start - src) / fold
                    if not 3 <= enters <= land - 6:
                        continue
                    share = b.sung_share(first.start, src)
                    if share < 0.6:
                        continue
                    ways = [x for x in a.lines if 0.5 <= x.end <= enters - 0.1]
                    if not ways or a.bed(enters, land) < 0.35:
                        continue
                    leave = ways[-1]
                    cost = (
                        abs(land - enters - 14) * 0.1 + max(0.0, enters - leave.end - 3) * 0.5
                        + (1 - share) * 3 + abs(src) / 48 + 10 * ctx.gap
                        + (1 - min(1, b.bed(src, src + 8 * fold))) * 2
                    )  # fmt: skip
                    if best is None or cost < best[0]:
                        if not fits_over(b, first.start, src, a, enters, land):
                            continue
                        best = cost, {
                            "land": land, "voice_end": leave.end, "last": leave.last, "src": src,
                            "enters": enters, "from": first.start,
                            "bed": ["drums", "bass", "other"],
                        }  # fmt: skip
        return (rate(best[0]), best[1]) if best else None

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        return glide_tempo(ctx, s["voice_end"], s["land"])

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, end, enters = s["land"], s["voice_end"], s["enters"]
        m.add("a", 0, end, 0)
        ring = min(3.0, max(0.5, enters - end + 1))
        word = max(end - 2, s["last"])
        m.throw("a", word, end, ring)
        m.bed("a", end, land, end, tuple(s["bed"]))
        # The old drums run on for a bar, thinning out, while the new ones take over.
        m.add(
            "a", land, BAR, land, source="drums", gain=((land, 0.7), (land + BAR, 0.0)),
            sweeps=(Sweep("hpf", ((land, 300.0), (land + BAR, 3000.0))),),
        )  # fmt: skip
        m.voice("b", enters, s["from"], s["src"], gain=1.15, onward=True)
        tail = m.new_song(land, s["src"], None)
        return m.plan(land, tail, "new voice on the old drums, then its own beat drops under it")


class IntroLoop(WildMove):
    """Two bars of the new instrumental loop under the old song until its line ends, then it drops."""

    name = "intro_loop"
    tier: Tier = "spicy"
    min_bars = 8
    synced = True

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if ctx.gap > 0.12:
            return None
        fold = b.side.fold
        loops = [s for s in b.bars(-32 * fold, 64 * fold) if b.plays("drums", s, s + 8 * fold) > 0.4]
        ways = exits(a, ctx.bars, early=2.5, late=0.0, least=16)
        ways = [w for w in ways if a.bed(w.land - 2, w.land) > 0.3]
        drop = b.landing()
        if not loops or not ways or drop is None:
            return None
        loop = max(loops, key=lambda s: b.plays("drums", s, s + 8 * fold) + b.plays("other", s, s + 8 * fold)
                   - abs(s) / 64)  # fmt: skip
        way = ways[0]
        clean = fits_over(a, 0, way.land, b, loop, loop + 8 * fold)
        cost = way.cost + 10 * ctx.gap + (0 if clean else 1.0)
        return rate(cost, 0.75), {
            "land": way.land, "voice_end": way.line.end, "last": way.line.last, "loop": loop, "src": drop[0],
            "voice_from": drop[1], "stems": ["drums", "other"] if clean else ["drums"],
        }  # fmt: skip

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        return glide_tempo(ctx, 1, s["land"])

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land = s["land"]
        rounds = int(land // 8)
        for i in range(rounds):
            at = land - 8 * (rounds - i)
            for stem in s["stems"]:
                m.add(
                    "b", at, 8, s["loop"], source=stem, gain=fade(land - 8 * rounds, land - 4, 0.1, 0.9),
                    low_db=((0, -30.0),),
                    sweeps=(Sweep("hpf", ((land - 4, 60.0), (land, 300.0)), ((land - 4, 0.0), (land, 1.0))),),
                )  # fmt: skip
        m.old_song(min(s["voice_end"], land), land)
        m.throw("a", s["last"], s["voice_end"], land + 3 - s["voice_end"])
        tail = m.new_song(land, s["src"], s["voice_from"])
        return m.plan(land, tail, "new beat looped under the old song")


@lru_cache(maxsize=256)
def _same_words(first: tuple[str, ...], second: tuple[str, ...]) -> tuple[tuple[int, int, int], ...]:
    blocks = SequenceMatcher(None, first, second, autojunk=False).get_matching_blocks()
    return tuple((x.a, x.b, x.size) for x in blocks if x.size >= 5)


class SameSongSwitch(WildMove):
    """From a song into its own remix on the line they share. Finds it by the words, not the title."""

    name = "same_song_switch"
    tier: Tier = "spicy"
    min_bars = 8
    synced = True

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if a.words is None or b.words is None or a.side.track_id == b.side.track_id or ctx.gap > 0.12:
            return None
        from dj.analysis.lyrics import _key

        first, second = (tuple(_key(w) for w in p.words.words) for p in (a, b))  # type: ignore[union-attr]
        blocks = _same_words(first, second)
        if sum(size for _, _, size in blocks) < 0.25 * min(len(first), len(second)):
            return None
        for i, j, size in blocks:
            for k in range(size):
                here, there = a.src(a.words.words[i + k].start), b.src(b.words.words[j + k].start)
                line = next((x for x in a.lines if abs(x.start - here) < 0.3), None)
                match = next((x for x in b.lines if abs(x.start - there) < 0.3), None)
                if line and match and BAR <= line.start <= ctx.bars * BAR - BAR:
                    fold = b.side.fold
                    # Same place in the bar in both, or the beats wouldn't line up.
                    slip = ((match.start / fold) - line.start + 2) % BAR - 2
                    if abs(slip) < 0.35:
                        at = line.start
                        return 0.95, {"land": at, "src": match.start + (-slip) * fold, "slip": slip}
        return None

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        return glide_tempo(ctx, 1, s["land"])

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land = s["land"]
        m.add("a", 0, land, 0)
        for stem in ("drums", "other"):  # the old beat melts away under the new one
            m.add("a", land, BAR, land, source=stem, gain=fade(land, land + BAR, 0.7, 0.0),
                  low_db=((land, -30.0),))  # fmt: skip
        m.tease(land, s["src"], min(land, 8.0), "drums", 0.6)
        tail = m.new_song(land, s["src"], None)
        return m.plan(land, tail, "into its own remix on the same line")


class LineTrade(WildMove):
    """Call and response over the new beat: the two voices swap whole lines, never halves of one."""

    name = "line_trade"
    min_bars = 11
    synced = True

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if not b.known or ctx.gap > 0.12:
            return None
        if clash(a.key, b.key) > 1:
            return None
        land, fold = 8.0, b.side.fold
        best: tuple[float, Settings] | None = None
        for src in b.phrases(-32 * fold, 64 * fold):

            def at(position: float, src: float = src) -> float:
                return land + (position - src) / fold

            for opening in (x for x in a.lines if land + 3 <= x.end <= land + 12):
                if a.sung_share(land, opening.end) < 0.6:
                    continue
                answer = _turn([(at(x.start), at(x.end), x) for x in b.lines], opening.end, 4.5)
                if answer is None:
                    continue
                # Any later line of the old song will do, as long as it keeps its place in the bar.
                again = [
                    (p, p + x.end - x.start, x)
                    for x in a.lines
                    if 3 <= x.end - x.start <= 12 and x.start > opening.end - 0.1
                    for p in [answer[1] + 0.1 + (x.start - answer[1] - 0.1) % BAR]
                ]
                second = min(again, key=lambda o: o[0] - answer[1] + 0.3 * abs(o[1] - o[0] - 7), default=None)
                if second is None or second[0] - answer[1] > 3.2:
                    continue
                last = next((x for x in b.lines if 0.1 <= at(x.start) - second[1] <= 5), None)
                if last is None or b.bed(src, last.start) < 0.35:
                    continue
                cost = (second[0] - answer[1]) + (at(last.start) - second[1]) + abs(src) / 64 + 8 * ctx.gap
                if best is None or cost < best[0]:
                    over = second[2].end - second[2].start
                    if not fits_over(a, land, opening.end, b, src, src + (opening.end - land) * fold):
                        continue
                    there = src + (second[0] - land) * fold
                    if not fits_over(a, second[2].start, second[2].end, b, there, there + over * fold):
                        continue
                    best = cost, {
                        "land": land, "src": src, "opening": [land, opening.end],
                        "answer": [answer[0], answer[2], answer[3]],
                        "again": [second[0], second[2].start, second[2].end, second[2].last],
                        "reply": last.start,
                        "tease": "other" if fits_over(a, 0, land, b, src - land * fold, src) else "drums",
                    }  # fmt: skip
        return (rate(best[0]), best[1]) if best else None

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        return glide_tempo(ctx, 1, s["land"])

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land = s["land"]
        m.add("a", 0, land, 0, low_db=((land - 4, 0.0), (land - 1, -12.0), (land, -24.0)))
        m.voice("a", land, *s["opening"], joined=True)
        m.voice("b", *s["answer"], gain=1.1)
        at, start, end, last = s["again"]
        done = m.voice("a", at, start, end, last=last, ring=4.0)
        m.tease(land, s["src"], land, s["tease"])
        tail = m.new_song(land, s["src"], s["reply"], until=done + 4)
        return m.plan(land, tail, "the voices trade whole lines over one beat", end=done)


def _turn(lines, after: float, least: float):  # type: ignore[no-untyped-def]
    """The run of lines that starts soonest after a beat and lasts long enough: (at, until, src, end)."""
    ahead = [x for x in lines if x[0] >= after + 0.1]
    if not ahead or ahead[0][0] - after > 4:
        return None
    first = ahead[0]
    for x in ahead:
        if x[1] - first[0] >= least:
            return (first[0], x[1], first[2].start, x[2].end) if x[1] - first[0] <= 14 else None
    return None


class MelodyJoin(WildMove):
    """The new melody comes in under the old rap, at half or double time when that fits, and stays.

    The old melody makes room for it, the rap finishes its line, the old bass leaves last, and then the old
    drums and the new melody climb to the new tempo together.
    """

    name = "melody_join"
    min_bars = 11
    climb = 12.0

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if not in_range(ctx.out.bpm / ctx.in_bpm) or clash(a.key, b.key) > 1:
            return None
        fold = b.side.fold
        for way in exits(a, ctx.bars - 4, early=2.5, least=12):
            land = way.land + BAR + self.climb
            if land > ctx.bars * BAR or a.steady("drums", way.land, land) < 0.25:
                continue
            best: tuple[float, float, float] | None = None
            for src in b.phrases(-16 * fold, 96 * fold):
                heard = b.plays("other", src - land * fold, src)
                voice_from = b.voice_in(src)
                if heard < 0.5 or voice_from is None or b.plays("drums", src, src + 8 * fold) < 0.4:
                    continue
                under = src - land * fold
                if not fits_over(a, 0, way.line.end, b, under, under + way.line.end * fold):
                    continue
                cost = 2 * (1 - min(1.0, heard)) + abs(src) / 48
                if best is None or cost < best[0]:
                    best = cost, src, voice_from
            if best:
                return rate(way.cost + best[0] + 0.3 * clash(a.key, b.key)), {
                    "land": land, "climb": way.land + BAR, "voice_end": way.line.end, "last": way.line.last,
                    "src": best[1], "voice_from": best[2],
                }  # fmt: skip
        return None

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        return glide_tempo(ctx, s["climb"], s["land"] - 2)

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, climb, end = s["land"], s["climb"], s["voice_end"]
        m.voice("a", 0, 0, end, last=s["last"], ring=4.0, joined=True, gain=1.1)
        m.add("a", 0, climb, 0, source="drums")
        m.add("a", 0, climb, 0, source="bass", gain=((climb - 1, 1.0), (climb, 0.0)))
        m.add("a", 0, 10, 0, source="other", gain=((2, 1.0), (10, 0.0)))
        m.chopped_drums("a", climb, land + 2, climb, gain=((land - 0.01, 0.9), (land, 0.4), (land + 2, 0.0)),
                        sweeps=(Sweep("hpf", ((climb, 30.0), (land, 260.0))),))  # fmt: skip
        m.add(
            "b", 0, land, s["src"] - land * m.fold("b"), source="other",
            gain=((0, 0.1), (10, 1.1), (climb - 4, 1.5), (climb, 1.4), (land, 1.1)),
            low_db=((climb - 4, -18.0), (climb, 0.0)),
            sweeps=(Sweep("lpf", ((0, 600.0), (12, 12000.0))),),
        )  # fmt: skip
        # The basslines trade when the climb starts, so the drums are never left on their own.
        m.add("b", climb, land - climb, s["src"] - (land - climb) * m.fold("b"), source="bass",
              gain=((climb, 0.3), (climb + 1, 0.9)))  # fmt: skip
        m.cue("filter", 0, 12, {"kind": "lpf", "from_hz": 600.0, "to_hz": 12000.0})
        tail = m.new_song(land, s["src"], s["voice_from"])
        return m.plan(land, tail, "the new melody joins under the old rap, then both climb")
