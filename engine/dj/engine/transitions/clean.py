"""The clean transitions."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Literal

from dj.contracts import Tier
from dj.engine.fx import ChopBeats, ReverseSwell
from dj.engine.grid import BAR
from dj.engine.transitions import (
    Clip,
    Echo,
    FxCue,
    RenderPlan,
    Sweep,
    TransitionContext,
    fade,
    register,
)

KILL_DB = -36.0
SWAP = 0.25  # beats a bass swap takes


class BassSwap:
    """Beatmatched overlap. The new song creeps in without bass, then the basslines trade on a downbeat."""

    name = "bass_swap"
    tier: Tier = "clean"
    min_bars = 4
    synced = True
    ramp_bars = 8

    def _swap(self, ctx: TransitionContext) -> float:
        return float(max(1, ctx.bars // 2) * BAR)

    def old_until(self, ctx: TransitionContext) -> float:
        """Out before its next line. Heuristic spans are too jumpy to follow, so trust only stem ones."""
        end, swap = float(ctx.bars * BAR), self._swap(ctx)
        if ctx.out.analysis.vocal_confidence >= 0.5:
            line = ctx.out.next_vocal(swap + SWAP)
            return min(end, max(swap + 2, line)) if line is not None else end
        return end

    def render(self, ctx: TransitionContext) -> RenderPlan:
        end, swap, gone = float(ctx.bars * BAR), self._swap(ctx), self.old_until(ctx)
        back = end + self.ramp_bars * BAR
        a = Clip(
            "a", 0, gone, 0,
            gain=((swap, 1.0), *fade(swap + SWAP, gone, 1.0, 0.0)[1:]),
            low_db=((swap - SWAP / 2, 0.0), (swap + SWAP / 2, KILL_DB)),
            high_db=((swap, 0.0), (gone, -9.0)),
        )  # fmt: skip
        b = Clip(
            "b", 0, back, 0,
            gain=fade(0, swap / 2, 0.0, 1.0),
            low_db=((swap - SWAP / 2, KILL_DB), (swap + SWAP / 2, 0.0)),
            mid_db=((0, -3.0), (swap, 0.0)),
        )  # fmt: skip
        return RenderPlan(
            clips=(a, b),
            tempo=((0, ctx.out.bpm), (end, ctx.out.bpm), (back, ctx.in_bpm)),
            start=0, land=swap, peak=swap, end=end, tail_end=back,
        )  # fmt: skip


def _tail(at: float, end: float) -> Echo:
    """Catch the last beat and let it ring quietly into the new song."""
    return Echo(
        beats=1.0,
        send=((at - 1.05, 0.0), (at - 1.01, 1.0), (at - 0.02, 1.0), (at, 0.0)),
        feedback=((at, 0.45),),
        wet=((at - 0.02, 0.0), (at, 0.45), (end, 0.0)),
    )


def _swell(ctx: TransitionContext, land: float, src: float = 0.0) -> Clip:
    """The incoming beat's reverb covers a stop in the outgoing song."""
    return Clip("b", land - 1, 1, src, fn=ReverseSwell(0.035), src_beats=ctx.in_.fold)


def _steady_bar(ctx: TransitionContext, at: float) -> float:
    """Where to take a bar of old drums from: here, or an earlier bar when they rest here."""
    return _steady(ctx, [at - BAR * back for back in range(17)], BAR)[0]


def _steady(ctx: TransitionContext, options: list[float], beats: int) -> tuple[float, float]:
    """The first of these places where the old drums never rest, and their quietest half beat there."""
    from dj.analysis.stems import LEVEL_RATE, stem_levels

    drums = stem_levels(ctx.out.track_id).get("drums", [])
    beat = 60 / ctx.out.bpm

    def weakest(src: float) -> float:
        begin = ctx.out.cue_s + src * beat
        if begin < 0:
            return -1.0
        edges = [int((begin + i / 2 * beat) * LEVEL_RATE) for i in range(2 * beats + 1)]
        steps = [drums[a : b + 1] for a, b in zip(edges, edges[1:], strict=False)]
        return float(min(max(part, default=0) for part in steps))

    levels = [weakest(src) for src in options]
    return next(x for x in zip(options, levels, strict=True) if x[1] >= 0.7 * max(levels))


def thin_until(tid: str, cue_s: float, bpm: float, beats: int = 2 * BAR) -> int:
    """Bars until the song has no rest left in the first beats after an entry. 0 when it starts full."""
    from dj.analysis.stems import LEVEL_RATE, stem_levels

    levels = stem_levels(tid)
    parts = [levels[name] for name in ("drums", "bass", "other") if name in levels]
    if not parts:
        return 0
    edges = [int((cue_s + i / 2 * 60 / bpm) * LEVEL_RATE) for i in range(2 * beats + 1)]
    rests = [
        i for i, (a, b) in enumerate(zip(edges, edges[1:], strict=False))
        if max(max(part[a : b + 1], default=0) for part in parts) < 40
    ]  # fmt: skip
    return rests[-1] // (2 * BAR) + 1 if rests else 0


def _carried(ctx: TransitionContext, plan: RenderPlan) -> RenderPlan:
    """For a cut into the cue: old hits when the new song's opening alone would be a hole."""
    return carry_drums(ctx, plan, max(ctx.carry, thin_until(ctx.in_.track_id, ctx.in_.cue_s, ctx.in_bpm)))


def carry_drums(ctx: TransitionContext, plan: RenderPlan, bars: int) -> RenderPlan:
    """Old hits on the new beat for some bars after the drop, under the new song's own rests."""
    # The song that plays on, whichever clip it is.
    ends = [i for i, c in enumerate(plan.clips) if c.deck == "b" and c.source == "mix" and not c.fn
            and abs(c.at + c.beats - plan.tail_end) < 1e-5]  # fmt: skip
    moving = any(beat > plan.peak + 1e-6 for beat, _ in plan.tempo)
    if not bars or not ends or moving or not {"drums", "other"} <= ctx.out.stems:
        return plan
    one = plan.peak
    until = one + BAR * bars
    old, new = 60 / ctx.out.bpm, 60 / ctx.in_bpm
    last = math.floor(plan.land / BAR) * BAR - BAR
    src, level = _steady(ctx, [last - BAR * back for back in range(17)], BAR)
    order = range(BAR)
    if level < 50:  # a groove with rests of its own: loop its fullest beat instead
        src, _ = _steady(ctx, [last + 3.0 - back for back in range(32)], 1)
        order = range(0, 1)
    starts = tuple(i % len(order) * old for i in range(BAR))
    hits = ChopBeats(starts, tuple(i * new for i in range(BAR)), beat_s=old)
    both: tuple[Literal["drums", "other"], ...] = ("drums", "other")
    carry = [
        Clip(
            "a", one + BAR * i, BAR, src, stem, fn=hits, src_beats=BAR + 1,
            gain=((one, loud), (until - 1, 0.8 * loud), (until, 0.0)),
            sweeps=(Sweep("hpf", ((one, 180.0), (until, 400.0))),),
        )
        for i in range(bars) for stem, loud in zip(both, (1.0, 0.8), strict=True)
    ]  # fmt: skip
    tail = max(plan.tail_end, until)
    clips = list(plan.clips)
    clips[ends[-1]] = replace(clips[ends[-1]], beats=tail - clips[ends[-1]].at)
    return replace(plan, clips=(*carry, *clips), tail_end=tail)


class DropOnOne:
    """Drop on the phrase downbeat with the old beat still echoing."""

    name = "drop_on_1"
    tier: Tier = "clean"
    min_bars = 1
    lead = 0.0  # beats before the 1 that the new song comes in

    @property
    def cut_beat(self) -> float:
        return -self.lead

    def render(self, ctx: TransitionContext) -> RenderPlan:
        lead = self.lead
        # The new song's 1. The lead is one beat of each song, also when they mix in half or double time.
        one = lead / ctx.in_.fold - lead
        end = one + BAR
        old = Clip(
            "a", -2, end + 2, -2, follow=False,
            gain=((-lead - 0.02, 1.0), (-lead, 0.0)), echo=_tail(-lead, end),
        )  # fmt: skip
        return _carried(ctx, RenderPlan(
            clips=(old, _swell(ctx, -lead, -lead), Clip("b", -lead, end + lead, -lead)),
            tempo=((-lead, ctx.out.bpm), (-lead, ctx.in_bpm)),
            start=-2, land=-lead, peak=one, end=one + BAR, tail_end=one + BAR,
            cues=(
                FxCue("echo", -lead, end + lead, {"beats": 1.0, "feedback": 0.45}),
                FxCue("drop", one, 1, {"on": 4.0 if lead else 1.0}),
            ),
        ))  # fmt: skip


class DropOnFour(DropOnOne):
    """Cut one beat early, so the new song's vocal pickup leads into its downbeat."""

    name = "drop_on_4"
    lead = 1.0


class EchoOut:
    """The old song stops on the 1 and its last beat echoes away; the new song lands on the next 1."""

    name = "echo_out"
    tier: Tier = "clean"
    min_bars = 1

    def render(self, ctx: TransitionContext) -> RenderPlan:
        stop = ctx.exit_beat
        land = float((math.floor(stop / BAR) + 1) * BAR)
        end = land + BAR
        a = Clip(
            "a", -2, end + 2, -2, follow=False,
            gain=((stop - 0.02, 1.0), (stop, 0.0)),
            echo=Echo(
                beats=0.5,
                send=((stop - 1.02, 0.0), (stop - 1, 1.0), (stop - 0.02, 1.0), (stop, 0.0)),
                feedback=((stop, 0.6), (stop + (land - stop) * 0.625, 0.85), (land, 0.6), (land + 2, 0.3)),
                wet=((stop - 0.02, 0.0), (stop, 0.9), (max(stop, land - 0.5), 0.9), (land, 0.35), (end, 0.0)),
            ),
        )  # fmt: skip
        # Keep a bar of the old groove under the delay. No extra voice.
        src = _steady_bar(ctx, stop - BAR)
        bed = tuple(
            Clip("a", stop, land - stop, src, source=stem, follow=False,
                 gain=((stop, 0.9), (land, 0.75)))
            for stem in ("drums", "bass", "other") if stem in ctx.out.stems
        )
        return _carried(ctx, RenderPlan(
            clips=(a, *bed, _swell(ctx, land), Clip("b", land, BAR, 0)),
            tempo=((land, ctx.out.bpm), (land, ctx.in_bpm)),
            start=-2, land=land, peak=land, end=end, tail_end=end,
            cues=(
                FxCue("echo", stop, land - stop, {"beats": 0.5, "feedback": 0.85}),
                FxCue("drop", land, 1, {"on": 1.0}),
            ),
        ))  # fmt: skip


class LastLine:
    """The last resort. The old song finishes its line, which echoes over its own drums into the new song.

    It works from any bar line, so there is a spot for it when no phrase start is any good.
    """

    name = "last_line"
    tier: Tier = "clean"
    min_bars = 1

    def render(self, ctx: TransitionContext) -> RenderPlan:
        stop = ctx.exit_beat
        land = float((math.floor(stop / BAR + 0.75) + 1) * BAR)  # at least a beat for the echo
        end = land + BAR
        whole = "vocals" not in ctx.out.stems
        echo = Echo(
            beats=0.5,
            send=((stop - 1.02, 0.0), (stop - 1, 1.0), (stop - 0.02, 1.0), (stop, 0.0)),
            feedback=((stop, 0.85), (land, 0.6), (land + 2, 0.3)),
            wet=((stop - 0.02, 0.0), (stop, 0.9), (max(stop, land - 0.5), 0.9), (land, 0.35), (end, 0.0)),
        )
        clips = [Clip("a", -2, end + 2, -2, follow=False, gain=((stop - 0.02, 1.0), (stop, 0.0)),
                      echo=echo if whole else None)]  # fmt: skip
        if not whole:
            clips.append(Clip("a", -2, end + 2, -2, "vocals", follow=False, gain=((-2, 0.0),), echo=echo))
        beds: tuple[tuple[Literal["drums", "bass", "other"], float, float], ...] = (
            ("drums", 1.0, 0.9), ("bass", 0.9, 0.7), ("other", 0.9, 0.6),
        )  # fmt: skip
        src, at = _steady_bar(ctx, stop), stop
        while at < land - 1e-6:  # one bar at a time, so a borrowed bar loops
            size = min(float(BAR), land - at)
            for stem, first, last in beds:
                if stem in ctx.out.stems:
                    level = [first + (last - first) * (x - stop) / (land - stop) for x in (at, at + size)]
                    clips.append(Clip(
                        "a", at, size, src + (at - stop) % BAR, stem, follow=False,
                        gain=((at, level[0]), (at + size, level[1])),
                        sweeps=(Sweep("hpf", ((stop, 30.0), (land, 260.0))),) if stem == "drums" else (),
                    ))  # fmt: skip
            at += size
        clips += [_swell(ctx, land), Clip("b", land, BAR, 0)]
        return _carried(ctx, RenderPlan(
            clips=tuple(clips), tempo=((land, ctx.out.bpm), (land, ctx.in_bpm)),
            start=-2, land=land, peak=land, end=end, tail_end=end,
            cues=(
                FxCue("echo", stop, land - stop, {"beats": 0.5, "feedback": 0.85}),
                FxCue("filter", stop, land - stop, {"kind": "hpf", "from_hz": 30.0, "to_hz": 260.0}),
                FxCue("drop", land, 1, {"on": 1.0}),
            ),
        ))  # fmt: skip


class FilterFade:
    """A high-pass climbs over the old song for 4 to 8 bars, then the new one drops at full weight."""

    name = "filter_fade"
    tier: Tier = "clean"
    min_bars = 4
    max_bars = 8

    def old_until(self, ctx: TransitionContext) -> float:
        return float(min(self.max_bars, max(self.min_bars, ctx.bars)) * BAR)

    def render(self, ctx: TransitionContext) -> RenderPlan:
        land = self.old_until(ctx)
        low, high = 25.0, 300.0  # higher takes the body out and reads as a hole
        a = Clip(
            "a", 0, land + BAR, 0, follow=False, echo=_tail(land, land + BAR),
            gain=((land - 8, 1.0), (land - 0.02, 0.85), (land, 0.0)),
            sweeps=(Sweep("hpf", ((0, low), (land - 1, high)), wet=((0, 0.0), (0.5, 1.0))),),
        )  # fmt: skip
        return _carried(ctx, RenderPlan(
            clips=(a, _swell(ctx, land), Clip("b", land, BAR, 0)),
            tempo=((land, ctx.out.bpm), (land, ctx.in_bpm)),
            start=0, land=land, peak=land, end=land + BAR, tail_end=land + BAR,
            cues=(
                FxCue("filter", 0, land, {"kind": "hpf", "from_hz": low, "to_hz": high}),
                FxCue("echo", land, BAR, {"beats": 1.0, "feedback": 0.45}),
                FxCue("drop", land, 1, {"on": 1.0}),
            ),
        ))  # fmt: skip


for _move in (BassSwap(), DropOnOne(), DropOnFour(), EchoOut(), FilterFade(), LastLine()):
    register(_move)
