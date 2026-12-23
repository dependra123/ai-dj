"""The engine's own judgement: what to play when nobody says, and how to get there."""

from __future__ import annotations

import random
from collections.abc import Callable, Set
from dataclasses import dataclass
from typing import Literal

import numpy as np

from dj.config import Config
from dj.contracts import PlannedTransition, Track
from dj.engine import points
from dj.engine.grid import BAR
from dj.engine.tracks import Song, TrackLookup, cached_analysis
from dj.engine.transitions import REGISTRY, TransitionContext

CUT_PREP_S = 4.0  # a cut needs this long from decision to timeline
BLEND_BARS = 8  # longer felt dragged out (docs/MIX-FEEDBACK.md)
TRIES = 3  # phrase starts a move may try before another move gets its turn

Stems = tuple[frozenset[str], frozenset[str]]
Broken = Set[tuple[str, str, str]]  # (move, old song, new song) that raised while rendering
Roll = Callable[[TransitionContext, float], tuple[str, str] | None]


@dataclass(frozen=True)
class Choice:
    name: str
    ctx: TransitionContext
    synced: bool
    reason: str


def fit(name: str, ctx: TransitionContext) -> float:
    """A move's own opinion of how well it suits this pair, 0..1."""
    judge = getattr(REGISTRY[name], "fit", None)
    return float(np.clip(judge(ctx), 0, 1)) if judge else 0.5


def energy_trend(ctx: TransitionContext) -> Literal["falling", "flat", "rising"]:
    """Last 8 bars of the old song against the first 16 of the new one."""
    old, new = ctx.out.analysis.energy_per_bar, ctx.in_.analysis.energy_per_bar
    at, into = ctx.out.grid.bar_index(ctx.out.cue_beat), ctx.in_.grid.bar_index(ctx.in_.cue_beat)
    before, after = old[max(0, at - 8) : at], new[into : into + 16]
    if not before or not after:
        return "flat"
    change = float(np.mean(after) - np.mean(before))
    return "falling" if change < -0.12 else "rising" if change > 0.12 else "flat"


def pick_song(
    tracks: TrackLookup, config: Config, current: Song | None, played: list[str], failed: set[str],
    dice: random.Random,
) -> tuple[Track | None, str]:  # fmt: skip
    """Something not heard lately, close in tempo. For an empty queue and a silent brain."""
    everything = [
        t for t in tracks.tracks() if t.id not in failed and (current is None or t.id != current.id)
    ]
    if not everything:
        return None, "there is nothing else in the library"
    recent = set(played[-min(20, len(everything) // 2 + 1) :])
    fresh = [t for t in everything if t.id not in recent] or everything
    if current is None:
        ready = [t for t in dice.sample(fresh, min(40, len(fresh))) if cached_analysis(config, t.id)]
        return (ready or fresh)[0], "nothing was queued"
    best: tuple[float, Track, str] | None = None
    for track in dice.sample(fresh, min(40, len(fresh))):
        analysis = cached_analysis(config, track.id)
        if analysis is None:
            continue
        fold = points.fold_for(current.analysis.bpm, analysis.bpm)
        gap = abs(current.analysis.bpm / (analysis.bpm / fold) - 1)
        score = gap + dice.random() * 0.05
        if best is None or score < best[0]:
            best = score, track, f"nothing was queued, and it is {gap:.0%} away in tempo"
    return (best[1], best[2]) if best else (dice.choice(fresh), "nothing was queued")


def context_for(
    old: Song, new: Song, out_s: float, in_s: float, bars: int, stems: Stems, seed: int
) -> TransitionContext:
    left = points.side(old.id, old.analysis, old.grid, out_s, bars * BAR, stems[0])
    fold = points.fold_for(left.bpm, new.analysis.bpm)
    right = points.side(new.id, new.analysis, new.grid, in_s, bars * BAR * fold, stems[1], fold)
    return TransitionContext(left, right, bars, seed)


def plan_transition(
    old: Song, new: Song, *, entered_s: float, free_from_s: float, now_s: float,
    plan: PlannedTransition | None, skip: bool,
    last_chance: bool, recent: list[str], stems: Stems, sync_prep_s: float, wild: Roll, seed: int,
    broken: Broken = frozenset(),
) -> Choice | str:  # fmt: skip
    """Settle the move and both cue points. Returns the reason as a string when no point is left.

    now_s is where the render thread is in the old song, about 2 s ahead of what is heard. Up to
    free_from_s the transition into the old song still owns it.
    """
    beat_s, bar_s = 60 / old.analysis.bpm, BAR * 60 / old.analysis.bpm

    def works(name: str) -> bool:
        return name in REGISTRY and (name, old.id, new.id) not in broken

    def leave(name: str, bars: int) -> list[tuple[float, str]]:
        """Where this move could leave, best first."""
        move = REGISTRY[name]
        prep = sync_prep_s if getattr(move, "synced", False) else CUT_PREP_S
        earliest = max(now_s + prep, free_from_s) + 2 * beat_s
        # The old song has to last through the part of the move it plays in.
        latest = old.duration_s - (bars + 0.5) * bar_s
        options = points.out_points(
            old.analysis, entered_s, earliest, latest, getattr(move, "cut_beat", 0.0), soon=skip
        )
        if last_chance:  # a lock beats the plan's timing; the plan keeps its song, move and way in
            options.sort(key=lambda p: -p.at_s)
            return [(p.at_s, f"locked, so it rides to the last {p.reason}") for p in options]
        if plan is not None and not skip:
            due = plan.out_at_s
            options.sort(key=lambda p: abs(p.at_s - due))
            note = f" (planned {due:.1f}s, moved to a safe phrase start)"
            return [(p.at_s, p.reason + (note if abs(p.at_s - due) >= 0.05 else "")) for p in options]
        return [(p.at_s, p.reason) for p in options]

    def attempt(name: str, bars: int, why: str) -> tuple[Choice | None, str]:
        """(choice, "") or (None, why not)."""
        move = REGISTRY[name]
        synced = bool(getattr(move, "synced", False))
        bars = max(bars, move.min_bars)
        outs = leave(name, bars)
        if not outs:
            return None, f"no phrase start with room for {bars} bars"
        if plan is not None:
            starts = points.phrase_starts(new.analysis) or [0.0]
            in_s = min(starts, key=lambda t: abs(t - plan.in_at_s))
            in_why = "the planned phrase"
        else:
            in_s, in_why = points.mix_in(new.analysis, blend=synced)
        if synced and new.duration_s - in_s < (bars + 8 + 8) * BAR * 60 / new.analysis.bpm:
            return None, "the new song is too short to blend into"
        if name == "drop_on_4" and plan is None and not points.has_pickup(new.analysis, in_s):
            return None, "the new song has no pickup on beat 4"
        old_until = getattr(move, "old_until", None)
        no = ""
        for out_s, out_why in outs[:TRIES]:
            ctx = context_for(old, new, out_s, in_s, bars, stems, seed)
            blocked = points.why_not_synced(ctx) if synced else None
            if blocked is None and old_until and points.sings_until(ctx.out, old_until(ctx)):
                blocked = "it would run across a vocal line"
            if blocked is None:
                return Choice(name, ctx, synced, f"{why}. Out at {out_why}; in at {in_s:.1f}s, {in_why}"), ""
            no = no or blocked
        return None, no

    notes: list[str] = []
    if plan is not None and not skip:
        if works(plan.transition):
            choice, no = attempt(plan.transition, plan.bars, f"the brain chose {plan.transition}")
            if choice and choice.name:
                rolled = (
                    wild(choice.ctx, choice.ctx.out.cue_s) if REGISTRY[choice.name].tier == "clean" else None
                )
                if rolled:
                    wilder, _ = attempt(rolled[0], plan.bars, rolled[1])
                    choice = wilder or choice
                return choice
            notes.append(f"{plan.transition} was planned but {no}")
        else:
            notes.append(f"{plan.transition} was planned but isn't available")

    clean: list[tuple[str, int, str]] = []
    if not skip:
        clean += [("bass_swap", BLEND_BARS, "close enough in tempo to blend")]
    clean += [("drop_on_4", 1, "the new vocal picks up on beat 4")]
    turn = [("echo_out", 1), ("filter_fade", 8), ("drop_on_1", 1)]
    if skip:
        turn = [("drop_on_1", 1), ("echo_out", 1)]
    else:  # least recently used first
        turn.sort(
            key=lambda option: len(recent) - 1 - recent[::-1].index(option[0]) if option[0] in recent else -1
        )
    clean += [(name, bars, "keeps the moves varied") for name, bars in turn]
    # Whatever ran last goes to the back of the line, so a set of similar songs isn't all one move.
    clean.sort(key=lambda option: option[0] in recent[-1:])
    clean = [option for option in clean if works(option[0])]

    for name, bars, why in clean:
        choice, no = attempt(name, bars, "skipped" if skip else why)
        if choice is None:
            notes.append(f"no {name}: {no}")
            continue
        rolled = None if skip else wild(choice.ctx, choice.ctx.out.cue_s)
        if rolled:
            wilder, no = attempt(rolled[0], REGISTRY[rolled[0]].min_bars, rolled[1])
            if wilder:
                return wilder
            notes.append(f"no {rolled[0]}: {no}")
        extra = f" [{'; '.join(notes)}]" if notes else ""
        return Choice(choice.name, choice.ctx, choice.synced, choice.reason + extra)
    return "; ".join(notes)
