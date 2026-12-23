"""The five clean transitions."""

from __future__ import annotations

from dj.contracts import Tier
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


class DropOnOne:
    """Hard cut on the phrase downbeat."""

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
        return RenderPlan(
            clips=(Clip("a", -2, 2 - lead, -2), Clip("b", -lead, one + BAR + lead, -lead)),
            tempo=((-lead, ctx.out.bpm), (-lead, ctx.in_bpm)),
            start=-2, land=-lead, peak=one, end=one + BAR, tail_end=one + BAR,
            cues=(FxCue("drop", one, 1, {"on": 4.0 if lead else 1.0}),),
        )  # fmt: skip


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
        land = float(BAR)
        end = land + BAR
        a = Clip(
            "a", -2, end + 2, -2, follow=False,
            gain=((-0.02, 1.0), (0, 0.0)),
            echo=Echo(
                beats=0.5,
                send=((-1.02, 0.0), (-1, 1.0), (-0.02, 1.0), (0, 0.0)),
                feedback=((0, 0.6), (2.5, 0.85), (land, 0.6), (land + 2, 0.3)),
                wet=((-0.02, 0.0), (0, 0.9), (land - 0.5, 0.9), (land, 0.35), (end, 0.0)),
            ),
        )  # fmt: skip
        return RenderPlan(
            clips=(a, Clip("b", land, BAR, 0)),
            tempo=((land, ctx.out.bpm), (land, ctx.in_bpm)),
            start=-2, land=land, peak=land, end=end, tail_end=end,
            cues=(
                FxCue("echo", 0, land, {"beats": 0.5, "feedback": 0.85}),
                FxCue("drop", land, 1, {"on": 1.0}),
            ),
        )  # fmt: skip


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
        low, high = 25.0, 2_500.0
        a = Clip(
            "a", 0, land, 0,
            gain=((land - 8, 1.0), (land, 0.6)),
            sweeps=(Sweep("hpf", ((0, low), (land - 1, high)), wet=((0, 0.0), (0.5, 1.0))),),
        )  # fmt: skip
        return RenderPlan(
            clips=(a, Clip("b", land, BAR, 0)),
            tempo=((land, ctx.out.bpm), (land, ctx.in_bpm)),
            start=0, land=land, peak=land, end=land + BAR, tail_end=land + BAR,
            cues=(
                FxCue("filter", 0, land, {"kind": "hpf", "from_hz": low, "to_hz": high}),
                FxCue("drop", land, 1, {"on": 1.0}),
            ),
        )  # fmt: skip


for _move in (BassSwap(), DropOnOne(), DropOnFour(), EchoOut(), FilterFade()):
    register(_move)
