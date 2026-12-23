"""The engine's own judgement: what to play when nobody says, and how to get there."""

from __future__ import annotations

import random
from collections.abc import Callable, Set
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np

from dj.analysis import lyrics
from dj.config import Config
from dj.contracts import PlannedTransition, Track
from dj.engine import points
from dj.engine.grid import BAR
from dj.engine.tempo import TempoMap
from dj.engine.tracks import Song, TrackLookup, cached_analysis
from dj.engine.transitions import REGISTRY, RenderPlan, TransitionContext
from dj.engine.transitions.clean import thin_until

CUT_PREP_S = 4.0  # a cut needs this long from decision to timeline
BLEND_BARS = 8  # longer felt dragged out (docs/MIX-FEEDBACK.md)
TRIES = 3  # phrase starts a move may try before another move gets its turn

Stems = tuple[frozenset[str], frozenset[str]]
Broken = Set[tuple[str, str, str]]  # (move, old song, new song) that raised while rendering


@dataclass(frozen=True)
class Choice:
    name: str
    ctx: TransitionContext
    synced: bool
    reason: str
    fit: float = 0.5


# Gets the clean context and a look at every wild move that has a spot, and names one of them, with a reason.
Roll = Callable[[TransitionContext, Callable[[], dict[str, Choice]]], tuple[str, str] | None]


def fit(name: str, ctx: TransitionContext) -> float:
    """A move's own opinion of how well it suits this pair, 0..1."""
    if not getattr(REGISTRY[name], "enabled", True):
        return 0.0
    judge = getattr(REGISTRY[name], "fit", None)
    return float(np.clip(judge(ctx), 0, 1)) if judge else 0.5


def finishes_voice(name: str) -> bool:
    """Does the move let the old voice end on a breath by itself? Then the phrase start needn't be one."""
    return bool(getattr(REGISTRY[name], "finishes_voice", False))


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


def fits_song(plan: RenderPlan, ctx: TransitionContext, song: Song) -> bool:
    """Use the final continuous source, including any drum nudge, roll and tempo ramp."""
    side = ctx.in_
    for clip in reversed(plan.clips):
        whole = clip.deck == "b" and clip.source == "mix" and not clip.fn
        if whole and abs(clip.at + clip.beats - plan.tail_end) < 1e-5:
            resume = side.cue_s + (clip.src + clip.beats * side.fold) * 60 / side.bpm
            landing = resume - (plan.tail_end - plan.land) * 60 / ctx.in_bpm
            return points.room(song.duration_s, max(0, landing), resume)
    return False


def lands_at(choice: Choice) -> float:
    """Where in the old song the new one takes over."""
    plan = REGISTRY[choice.name].render(choice.ctx)
    tempo = TempoMap(list(plan.tempo))
    return choice.ctx.out.cue_s + tempo.seconds(plan.land) - tempo.seconds(0)


def plan_transition(
    old: Song, new: Song, *, entered_s: float, free_from_s: float, now_s: float,
    plan: PlannedTransition | None, skip: bool,
    last_chance: bool, recent: list[str], stems: Stems, sync_prep_s: float, wild: Roll, seed: int,
    broken: Broken = frozenset(), wild_prep_s: float = 20.0,
    spent: Set[tuple[str, float, float]] = frozenset(),
) -> Choice | str:  # fmt: skip
    """Settle the move and both cue points. Returns the reason as a string when no point is left.

    spent holds the (move, out, in) spots that didn't sound right.
    now_s is where the render thread is in the old song, about 2 s ahead of what is heard. Up to
    free_from_s the transition into the old song still owns it.
    """
    beat_s, bar_s = 60 / old.analysis.bpm, BAR * 60 / old.analysis.bpm
    words, new_words = lyrics.voice_map(old.id), lyrics.voice_map(new.id)

    def works(name: str) -> bool:
        return name in REGISTRY and (name, old.id, new.id) not in broken

    def leave(name: str, bars: int) -> list[tuple[float, str]]:
        """Where this move could leave, best first."""
        move = REGISTRY[name]
        prep = sync_prep_s if getattr(move, "synced", False) else CUT_PREP_S
        if move.tier != "clean":
            prep = max(prep, wild_prep_s)
        earliest = max(now_s + prep, free_from_s) + 2 * beat_s
        # The old song has to last through the part of the move it plays in.
        latest = old.duration_s - (bars + 0.5) * bar_s
        options = points.out_points(
            old.analysis, entered_s, earliest, latest, getattr(move, "cut_beat", 0.0), soon=skip,
            words=words, any_line=finishes_voice(name) or (
                words is not None and (name == "echo_out" or hasattr(move, "old_until"))
            ),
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
        if name == "echo_out" and words and not words.finished(outs[0][0]):
            # During a long line, leave the untouched bars on the solo deck.
            pause = next((a for a, _ in words.ends if a > outs[0][0]), old.duration_s)
            outs = [max(point for point in outs if point[0] <= pause)]
        if plan is not None:
            starts = [t for t in points.phrase_starts(new.analysis) if points.room(new.duration_s, t)]
            starts = starts or [0.0]
            in_s = min(starts, key=lambda t: abs(t - plan.in_at_s))
            in_why = "the planned phrase"
        else:
            in_s, in_why = points.mix_in(new.analysis, blend=synced, words=new_words)
        def usable(t: float) -> bool:
            return points.room(new.duration_s, t) and not points.cuts_vocal(new.analysis, t, words=new_words)

        if not points.room(new.duration_s, in_s) or (
            move.tier == "clean" and name != "drop_on_4" and not usable(in_s)
        ):
            # Prefer a phrase, then a bar near the intro. The complete file always starts intact.
            def nearby(times: list[float]) -> list[float]:
                return [t for t in times if abs(t - in_s) < 24 and usable(t)]

            safe = nearby(points.phrase_starts(new.analysis)) or nearby(new.analysis.downbeats)
            in_s = min(safe, key=lambda t: abs(t - in_s)) if safe else 0.0
            in_why = "safe vocal entry"
        if synced and new.duration_s - in_s < (bars + 8 + 8) * BAR * 60 / new.analysis.bpm:
            return None, "the new song is too short to blend into"
        if name == "drop_on_4" and not points.has_pickup(new.analysis, in_s):
            return None, "the new song has no pickup on beat 4"
        old_until = getattr(move, "old_until", None)
        no = ""
        # A fade has to end on a breath, and those are rare, so it may look at every phrase start.
        fresh = [out for out in outs if (name, round(out[0], 2), round(in_s, 2)) not in spent]
        for out_s, out_why in fresh if words is not None and old_until else fresh[:TRIES]:
            ctx = context_for(old, new, out_s, in_s, bars, stems, seed)
            blocked = points.why_not_synced(ctx) if synced else None
            if name == "drop_on_4" and not usable(in_s - 60 / ctx.in_.bpm):
                return None, "its pickup cuts a line"
            if name == "echo_out" and words and not words.finished(out_s):
                # Let the current line finish, then echo to the next downbeat.
                pause = next((a for a, _ in words.ends if a > out_s), old.duration_s)
                ctx = replace(ctx, exit_beat=(pause - out_s) * ctx.out.bpm / 60)
                out_why += f", line finishes at {pause:.1f}s"
            if blocked is None and old_until and words is not None:
                gone = out_s + old_until(ctx) * 60 / ctx.out.bpm
                blocked = None if words.finished(gone) else "it would fade out in the middle of a line"
                if synced and points.singing(old.analysis, out_s, gone, words):
                    if points.singing(new.analysis, in_s, in_s + old_until(ctx) * 60 / ctx.in_bpm, new_words):
                        blocked = "both voices would play in the blend"
            elif blocked is None and old_until and points.sings_until(ctx.out, old_until(ctx)):
                blocked = "it would run across a vocal line"
            suits = 0.5
            if blocked is None and move.tier != "clean":
                suits = fit(name, ctx)  # on the very context it will be rendered with
                blocked = None if suits > 0 else "it has no good spot there"
                if suits and hasattr(move, "settings") and not fits_song(move.render(ctx), ctx, new):
                    blocked = "the landing leaves too little music"
            if blocked is None:
                reason = f"{why}. Out at {out_why}. Incoming cue {in_s:.1f}s, {in_why}"
                return Choice(name, ctx, synced, reason, suits), ""
            no = no or blocked
        return None, no

    def spots(bars: int) -> dict[str, Choice]:
        """Every wild move that really has a place to go, with the context it would be rendered with."""
        names = [name for name, move in REGISTRY.items() if move.tier != "clean" and works(name)]
        found = {name: attempt(name, bars, "")[0] for name in names}
        return {name: choice for name, choice in found.items() if choice}

    def roll(clean: Choice, bars: int) -> Choice | None:
        seen: dict[str, Choice] = {}

        def look() -> dict[str, Choice]:
            seen.update(spots(bars))
            return seen

        picked = wild(clean.ctx, look)
        if not picked or not works(picked[0]) or REGISTRY[picked[0]].tier == "clean":
            return None
        found = seen.get(picked[0]) or attempt(picked[0], bars, "")[0]
        if found is None:
            notes.append(f"no {picked[0]}: it has no good spot")
            return None
        return replace(found, reason=picked[1] + found.reason)

    def last_resort() -> Choice | None:
        """Any bar line and any breath will do here. The rules on voices and holes stay as they are."""
        earliest = max(now_s + CUT_PREP_S, free_from_s) + 2 * beat_s
        exits: dict[float, tuple[float, float]] = {}
        ideal = entered_s + points.SWEET_PLAY_S if plan is None else plan.out_at_s
        for bar in old.analysis.downbeats:
            stop = bar
            if words is not None:
                if not words.finished(bar):
                    stop = next((a for a, _ in words.ends if a > bar), old.duration_s)
            elif points.cuts_vocal(old.analysis, bar, leaving=True):
                continue
            # The drums under the echo need up to 5 beats of the song.
            if bar < earliest or stop > old.duration_s - 5 * beat_s:
                continue
            cost = bar if skip else -bar if last_chance else abs(stop - ideal)
            if stop < entered_s + points.MIN_PLAY_S and not skip and not last_chance:
                cost += 60
            # Of the bars that wait for the same breath, the last one waits least.
            exits[round(stop, 2)] = cost, bar
        want = plan.in_at_s if plan else points.mix_in(new.analysis, blend=False, words=new_words)[0]
        ways = sorted(
            {t for t in (0.0, *points.phrase_starts(new.analysis))
             if points.room(new.duration_s, t) and not points.cuts_vocal(new.analysis, t, words=new_words)},
            # An opening with rests in it only when there is nothing fuller.
            key=lambda t: (thin_until(new.id, t, new.analysis.bpm), abs(t - want)),
        ) or [0.0]
        picks = [
            (i + j, stop, bar, way)
            for i, (stop, (_, bar)) in enumerate(sorted(exits.items(), key=lambda x: x[1][0])[:16])
            for j, way in enumerate(ways[:4])
        ]
        for _, stop, bar, way in sorted(picks):
            if ("last_line", round(bar, 2), round(way, 2)) in spent:
                continue
            ctx = context_for(old, new, bar, way, 1, stems, seed)
            ctx = replace(ctx, exit_beat=(stop - bar) * ctx.out.bpm / 60)
            why = f"last resort: any bar line. Its line ends at {stop:.1f}s. Incoming cue {way:.1f}s"
            return Choice("last_line", ctx, False, why)
        return None

    notes: list[str] = []
    if plan is not None and not skip and plan.transition != "drop_on_1":
        if works(plan.transition):
            choice, no = attempt(plan.transition, plan.bars, f"the brain chose {plan.transition}")
            if choice and choice.name:
                return (roll(choice, plan.bars) if REGISTRY[choice.name].tier == "clean" else None) or choice
            notes.append(f"{plan.transition} was planned but {no}")
        else:
            notes.append(f"{plan.transition} was planned but isn't available")

    clean: list[tuple[str, int, str]] = []
    if not skip:
        clean += [("bass_swap", BLEND_BARS, "close enough in tempo to blend")]
    clean += [("drop_on_4", 1, "the new vocal picks up on beat 4")]
    turn = [("echo_out", 1), ("filter_fade", 8)]
    if skip:
        turn = [("echo_out", 1)]
    else:  # least recently used first
        turn.sort(
            key=lambda option: len(recent) - 1 - recent[::-1].index(option[0]) if option[0] in recent else -1
        )
    clean += [(name, bars, "keeps the moves varied") for name, bars in turn]
    # Whatever ran last goes to the back of the line, so a set of similar songs isn't all one move.
    clean.sort(key=lambda option: option[0] in recent[-1:])
    if skip:  # even on a skip, try a short blend before the last resort
        clean.extend([("filter_fade", 4, "short fade"), ("bass_swap", 4, "short blend")])
    clean.append(("drop_on_1", 1, "no other clean move fits"))
    clean = [option for option in clean if works(option[0])]

    if skip:
        # The soonest change wins, whichever move makes it.
        ways = [attempt(name, bars, "skipped")[0] for name, bars, _ in clean]
        ways.append(last_resort() if works("last_line") else None)
        found = [choice for choice in ways if choice]
        if found:
            return min(found, key=lands_at)
        return "no move has a bar line left"

    for name, bars, why in clean:
        choice, no = attempt(name, bars, why)
        if choice is None:
            notes.append(f"no {name}: {no}")
            continue
        wilder = roll(choice, 1)
        if wilder:
            return wilder
        extra = f" [{'; '.join(notes)}]" if notes else ""
        return Choice(choice.name, choice.ctx, choice.synced, choice.reason + extra)
    if works("last_line"):
        spot = last_resort()
        if spot:
            return roll(spot, 1) or replace(spot, reason=f"{spot.reason} [{'; '.join(notes)}]")
        notes.append("no last_line: no bar line left")
    return "; ".join(notes)
