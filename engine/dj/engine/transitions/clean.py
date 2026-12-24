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
    Lane,
    RenderPlan,
    Sweep,
    TransitionContext,
    fade,
    register,
)

KILL_DB = -36.0
BACKING: tuple[Literal["drums", "bass", "other"], ...] = ("drums", "bass", "other")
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
        return _voice_waits(ctx, RenderPlan(
            clips=(a, b),
            tempo=((0, ctx.out.bpm), (end, ctx.out.bpm), (back, ctx.in_bpm)),
            start=0, land=swap, peak=swap, end=end, tail_end=back,
        ))  # fmt: skip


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


def _groove(ctx: TransitionContext, stop: float, land: float, src: float) -> list[Clip]:
    """The old drums from stop to land. Where they rest too much, their fullest beat over and over."""
    level: Lane = ((stop, 0.95), (land, 0.85))
    if _steady(ctx, [src], BAR)[1] >= 50 or not ctx.out.stems >= {"drums"}:
        return [Clip("a", stop, land - stop, src, "drums", follow=False, gain=level)]
    on = math.ceil(stop)
    one, _ = _steady(ctx, [float(on - 1 - back) for back in range(32)], 1)
    marks = [stop, *(float(b) for b in range(on, math.ceil(land)) if b > stop), land]
    return [
        Clip("a", at, until - at, one + at % 1, "drums", follow=False, gain=level)
        for at, until in zip(marks, marks[1:], strict=False) if until - at > 1e-6
    ]  # fmt: skip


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


def uncovers(tid: str, start_s: float, end_s: float) -> bool:
    """Would taking the voice away here leave a rest open that it fills now?"""
    from dj.analysis.stems import LEVEL_RATE, stem_levels

    levels = stem_levels(tid)
    if not {"drums", "bass", "other", "vocals"} <= set(levels):
        return False
    first, last = max(0, int(start_s * LEVEL_RATE)), math.ceil(end_s * LEVEL_RATE)
    beds = [levels[name][first:last] for name in BACKING]
    run: list[int] = []
    for *bed, voice in (*zip(*beds, levels["vocals"][first:last], strict=False), (100, 100, 100, 0)):
        if max(bed) <= 8:
            run.append(voice)
            continue
        if len(run) >= 5 and max(run) > 12:  # a quarter of a second
            return True
        run = []
    return False


def full_beat(tid: str, start_s: float, bpm: float, beats: float) -> bool:
    """Do drums and something else play all through this stretch, so that it stands without a voice?"""
    from dj.analysis.stems import LEVEL_RATE, stem_levels

    levels = stem_levels(tid)
    if not {"drums", "bass", "other"} <= set(levels) or uncovers(tid, start_s, start_s + beats * 60 / bpm):
        return False

    def mean(name: str, first: int, last: int) -> float:
        part = levels[name][first : last + 1]
        return sum(part) / max(1, len(part))

    def least(names: tuple[str, ...], size: int) -> float:
        """The weakest piece of `size` beats, by the loudest of these stems in it."""
        step = size * 60 / bpm
        marks = [int((start_s + i * step) * LEVEL_RATE) for i in range(math.ceil(beats / size) + 1)]
        return min(max(mean(n, a, b) for n in names) for a, b in zip(marks, marks[1:], strict=False))

    return least(("drums",), BAR) >= 40 and least(BACKING, 1) >= 30 and least(("bass", "other"), BAR) >= 30


def _carried(ctx: TransitionContext, plan: RenderPlan, always: bool = False) -> RenderPlan:
    """For a cut into the cue: old hits when the new song's opening alone would be a hole.

    always: a quieter bar of them in any case, so the beat runs through a stop.
    """
    bars = max(ctx.carry, thin_until(ctx.in_.track_id, ctx.in_.cue_s, ctx.in_bpm))
    side = ctx.in_
    if ctx.voice_beat > 0 and not full_beat(side.track_id, side.cue_s, side.bpm, ctx.voice_beat):
        bars = max(bars, math.ceil(ctx.voice_beat / side.fold / BAR))  # until its voice is there
    plan = carry_drums(ctx, plan, bars) if bars or not always else carry_drums(ctx, plan, 1, 0.55)
    return _voice_waits(ctx, plan)


def _voice_waits(ctx: TransitionContext, plan: RenderPlan) -> RenderPlan:
    """The new song without its voice up to ctx.voice_beat, where its next line begins."""
    if ctx.voice_beat <= 0 or not {"drums", "bass", "other"} <= ctx.in_.stems:
        return plan
    fold = ctx.in_.fold
    clips: list[Clip] = []
    tail = plan.tail_end
    for clip in plan.clips:
        if clip.deck != "b" or clip.source != "mix":
            clips.append(clip)
        elif clip.fn is not None:  # the swell is made of a piece that may have a word in it
            clips.append(replace(clip, source="other"))
        else:
            enters = clip.at + (ctx.voice_beat - clip.src) / fold
            end = clip.at + clip.beats
            clips += [replace(clip, beats=min(enters, end) - clip.at, source=stem) for stem in BACKING]
            if abs(end - plan.tail_end) < 1e-5:
                tail = end = max(end, math.ceil(enters / BAR) * BAR + BAR)
                clips[-3:] = [replace(c, beats=min(enters, end) - clip.at) for c in clips[-3:]]
            if enters < end:
                clips.append(replace(clip, at=enters, beats=end - enters, src=ctx.voice_beat))
    return replace(plan, clips=tuple(clips), tail_end=tail)


def carry_drums(ctx: TransitionContext, plan: RenderPlan, bars: int, level: float = 1.0) -> RenderPlan:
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
    src, weakest = _steady(ctx, [last - BAR * back for back in range(17)], BAR)
    order = range(BAR)
    if weakest < 50:  # a groove with rests of its own: loop its fullest beat instead
        src, _ = _steady(ctx, [last + 3.0 - back for back in range(32)], 1)
        order = range(0, 1)
    starts = tuple(i % len(order) * old for i in range(BAR))
    hits = ChopBeats(starts, tuple(i * new for i in range(BAR)), beat_s=old)
    from dj.engine.transitions.wild.keys import clash  # here, because wild imports this module

    # The old melody only comes along when it sits with the new one.
    fits = clash(ctx.out.analysis.key.camelot, ctx.in_.analysis.key.camelot) <= 1
    stems: tuple[Literal["drums", "other"], ...] = ("drums", "other") if fits else ("drums",)
    carry = [
        Clip(
            "a", one + BAR * i, BAR, src, stem, fn=hits, src_beats=BAR + 1,
            gain=((one, loud), (until - 1, 0.8 * loud), (until, 0.0)),
            sweeps=(Sweep("hpf", ((one, 180.0), (until, 400.0))),),
        )
        for i in range(bars) for stem, loud in zip(stems, (level, 0.8 * level), strict=False)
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
        bed = [
            Clip("a", stop, land - stop, src, source=stem, follow=False,
                 gain=((stop, 0.9), (land, 0.75)))
            for stem in ("bass", "other") if stem in ctx.out.stems
        ]
        if "drums" in ctx.out.stems:
            bed += _groove(ctx, stop, land, src)
        return _carried(ctx, RenderPlan(
            clips=(a, *bed, _swell(ctx, land), Clip("b", land, BAR, 0)),
            tempo=((land, ctx.out.bpm), (land, ctx.in_bpm)),
            start=-2, land=land, peak=land, end=end, tail_end=end,
            cues=(
                FxCue("echo", stop, land - stop, {"beats": 0.5, "feedback": 0.85}),
                FxCue("drop", land, 1, {"on": 1.0}),
            ),
        ), always=True)  # fmt: skip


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
            ("drums", 1.0, 0.95), ("bass", 1.0, 0.85), ("other", 0.95, 0.7),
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
                        sweeps=(Sweep("hpf", ((stop, 30.0), (land, 260.0))),) if stem == "other" else (),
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
        ), always=True)  # fmt: skip


class FilterFade:
    """A high-pass climbs over the old melody for two bars, then the new song drops at full weight.

    Kick and bass stay up to the drop. With ctx.exit_beat the old voice finishes its line there first.
    """

    name = "filter_fade"
    tier: Tier = "clean"
    min_bars = 2
    filtered = 2.0 * BAR

    def old_until(self, ctx: TransitionContext) -> float:
        after = (math.floor(ctx.exit_beat / BAR + 0.1) + 1) * BAR if ctx.exit_beat else 0
        return max(self.filtered, float(after))

    def render(self, ctx: TransitionContext) -> RenderPlan:
        land = self.old_until(ctx)
        begin = land - self.filtered
        split = {*BACKING, "vocals"} <= ctx.out.stems
        # The whole song at once can only go as high as leaves the kick in.
        low, high = 40.0, 1400.0 if split else 110.0
        sweep = (Sweep("hpf", ((begin, low), (land - 0.5, high)), wet=((begin, 0.0), (begin + 0.5, 1.0))),)
        gone: Lane = ((land - 0.02, 0.9), (land, 0.0))
        old = [Clip("a", 0, land + BAR, 0, follow=False, echo=_tail(land, land + BAR), sweeps=sweep,
                    gain=((begin, 1.0), *gone))]  # fmt: skip
        if split:
            stop = min(ctx.exit_beat or land, land)
            swap = max(0.02, min(begin, stop - 0.05))  # from the whole song to its parts
            first = max(0.0, swap - 1)
            up: Lane = ((swap - 0.02, 0.0), (swap + 0.02, 1.0))
            old = [Clip("a", 0, swap + 0.02, 0, follow=False, gain=((swap - 0.02, 1.0), (swap + 0.02, 0.0)))]
            for stem in BACKING:
                melody = stem == "other"
                old.append(Clip(
                    "a", first, land + BAR - first, first, stem, follow=False, gain=(*up, *gone),
                    sweeps=sweep if melody else (), echo=_tail(land, land + BAR) if melody else None,
                ))  # fmt: skip
            if stop > swap:
                old.append(Clip(
                    "a", first, min(stop + 6, land + BAR) - first, first, "vocals", follow=False,
                    gain=(*up, (stop - 0.02, 1.0), (stop, 0.0)), echo=_tail(stop, min(stop + 6, land + BAR)),
                ))  # fmt: skip
        return _carried(ctx, RenderPlan(
            clips=(*old, _swell(ctx, land), Clip("b", land, BAR, 0)),
            tempo=((land, ctx.out.bpm), (land, ctx.in_bpm)),
            start=0, land=land, peak=land, end=land + BAR, tail_end=land + BAR,
            cues=(
                FxCue("filter", begin, self.filtered, {"kind": "hpf", "from_hz": low, "to_hz": high}),
                FxCue("echo", land, BAR, {"beats": 1.0, "feedback": 0.45}),
                FxCue("drop", land, 1, {"on": 1.0}),
            ),
        ))  # fmt: skip


for _move in (BassSwap(), DropOnOne(), DropOnFour(), EchoOut(), FilterFade(), LastLine()):
    register(_move)
