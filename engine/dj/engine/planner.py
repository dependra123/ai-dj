"""The engine's own judgement: what to play when nobody says, and how to get there."""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Callable, Set
from dataclasses import dataclass, replace
from functools import cache
from typing import Literal

import numpy as np

from dj.analysis import lyrics
from dj.config import Config
from dj.contracts import PlannedTransition, Track
from dj.engine import lines, points
from dj.engine.dsp import SR
from dj.engine.grid import BAR
from dj.engine.tempo import TempoMap
from dj.engine.tracks import Song, TrackLookup, cached_analysis
from dj.engine.transitions import REGISTRY, RenderPlan, TransitionContext
from dj.engine.transitions.clean import full_beat, thin_until

VOICE_LEAD_S = 0.06  # a muted voice is switched on this long before its line
CUT_PREP_S = 4.0  # a cut needs this long from decision to timeline
BLEND_BARS = 8  # longer felt dragged out (docs/MIX-FEEDBACK.md)
VARIED = 6  # changes in a row that hold the same clean move twice at most, if another one passes
ANY_WAY = -1.0  # in place of an entry: whichever one
ENTRIES = 6  # ways into the new song that are weighed
WILD_SPOTS = 8  # phrase starts a trick may try before another one gets its turn
NEAR_BARS = 16  # a measured line end this close to the planned exit comes before a weak one
LATE = 4  # exit ranks from here on are outside the usual window
WEAK_FIT = 0.5  # what a trick on a weak line end is still worth

Stems = tuple[frozenset[str], frozenset[str]]
Broken = Set[tuple[str, str, str]]  # (move, old song, new song) that raised while rendering


@dataclass(frozen=True)
class Choice:
    name: str
    ctx: TransitionContext
    synced: bool
    reason: str
    fit: float = 0.5


@dataclass(frozen=True)
class Way:
    """A way into the new song."""

    at_s: float
    why: str
    voice_beat: float = 0.0  # song beats before its voice comes in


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


def leaves_at(choice: Choice) -> float:
    """Where in the old song the mix takes over from the untouched file."""
    plan = REGISTRY[choice.name].render(choice.ctx)
    tempo = TempoMap(list(plan.tempo))
    return choice.ctx.out.cue_s + tempo.seconds(plan.start) - tempo.seconds(0)


def lands_at(choice: Choice, plan: RenderPlan | None = None) -> float:
    """Where in the old song the new one takes over. plan: if it isn't what the move would render now."""
    plan = plan or REGISTRY[choice.name].render(choice.ctx)
    tempo = TempoMap(list(plan.tempo))
    return choice.ctx.out.cue_s + tempo.seconds(plan.land) - tempo.seconds(0)


def last_trick(recent: list[str]) -> str | None:
    """The newest move that wasn't a clean one, however many clean mixes ago."""
    return next((m for m in reversed(recent) if m in REGISTRY and REGISTRY[m].tier != "clean"), None)


def tired(name: str, recent: list[str]) -> bool:
    """Did this clean move play last, or twice lately? Then the others are looked at first."""
    return name in recent[-1:] or recent[1 - VARIED :].count(name) >= 2


def voice_stops(choice: Choice, plan: RenderPlan | None = None) -> list[float]:
    """Seconds in the old song where its voice stops, without repeats and handovers between clips."""
    plan, side = plan or REGISTRY[choice.name].render(choice.ctx), choice.ctx.out
    tempo = TempoMap(list(plan.tempo))
    parts: list[tuple[float, float, float, float]] = []  # plan beats, then seconds in the song
    for clip in plan.clips:
        if clip.deck != "a" or clip.source not in ("mix", "vocals") or clip.fn is not None:
            continue
        beats = np.arange(clip.at, clip.at + clip.beats, 0.01)
        on = np.interp(beats, [p[0] for p in clip.gain], [p[1] for p in clip.gain]) > 0.15
        edges = np.flatnonzero(np.diff(np.r_[0, on.astype(int), 0]))
        for first, last in zip(edges[::2], edges[1::2], strict=True):
            ends = clip.at + first * 0.01, clip.at + last * 0.01
            passed = [
                (x - clip.at) * 60 / side.bpm if clip.follow else tempo.seconds(x) - tempo.seconds(clip.at)
                for x in ends
            ]
            begin, until = (side.cue_s + clip.src * 60 / side.bpm + p for p in passed)
            parts.append((*ends, begin, until))
    return [
        until for one in parts for _, off, _, until in (one,)
        if not any(x is not one and x[0] - 0.05 <= off < x[1] - 0.02 for x in parts)
    ]  # fmt: skip


def plan_transition(
    old: Song, new: Song, *, entered_s: float, free_from_s: float, now_s: float,
    plan: PlannedTransition | None, skip: bool,
    last_chance: bool, recent: list[str], stems: Stems, sync_prep_s: float, wild: Roll, seed: int,
    broken: Broken = frozenset(), wild_prep_s: float = 20.0,
    spent: Set[tuple[str, float, float]] = frozenset(), any_bar: bool = False,
) -> Choice | str:  # fmt: skip
    """Settle the move and both cue points. Returns the reason as a string when no point is left.

    spent holds the (move, out, in) spots that didn't sound right. in = ANY_WAY: none does from there.
    any_bar: no phrase start worked, so last_line may bring the new song in on a full bar inside a phrase.
    now_s is where the render thread is in the old song, about 2 s ahead of what is heard. Up to
    free_from_s the transition into the old song still owns it.
    """
    beat_s, bar_s = 60 / old.analysis.bpm, BAR * 60 / old.analysis.bpm
    words = lines.heard(lyrics.voice_map(old.id), old.analysis)
    new_words = lines.sure(lyrics.voice_map(new.id), new.analysis)

    @cache
    def loud(out_s: float) -> float:
        at = round(out_s * SR)
        return points.power(old.audio[max(0, at - round(2 * bar_s * SR)) : at])

    @cache
    def opens(in_s: float) -> float:
        beat = 60 * points.fold_for(old.analysis.bpm, new.analysis.bpm) / new.analysis.bpm * SR
        first = round(in_s * SR)
        return points.opening(new.audio[first : first + round(4 * BAR * beat)], beat)

    @cache
    def usual() -> float:
        return points.power(new.audio[::16])  # enough for a level

    @cache
    def hollow(in_s: float) -> bool:
        """Is the opening a sparse intro, well under the song's own level?"""
        return bool(opens(in_s) < usual() / 2)

    @cache
    def stops(in_s: float) -> bool:
        beat = 60 * points.fold_for(old.analysis.bpm, new.analysis.bpm) / new.analysis.bpm * SR
        return points.rests(new.audio[round(in_s * SR) :], beat)

    @cache
    def waits(t: float) -> float | None:
        """Song beats the new voice has to stay away for when the song comes in here. None: it can't."""
        # Between two sentences, not just at any breath.
        if not points.cuts_vocal(new.analysis, t, words=new_words, leaving=True):
            return 0.0
        if new_words is None or not {"drums", "bass", "vocals", "other"} <= stems[1]:
            return None
        # On again just before a line begins, in the silence after the one before it.
        line = next((until for _, until in new_words.ends if until > t + VOICE_LEAD_S), math.inf)
        beats = (line - VOICE_LEAD_S - t) * new.analysis.bpm / 60
        fold = points.fold_for(old.analysis.bpm, new.analysis.bpm)
        if beats > 8 * BAR * fold:
            return None
        if full_beat(new.id, t, new.analysis.bpm, beats):
            return beats
        # Its beat is too thin to stand alone. The old drums can play on over it for a few bars.
        return beats if beats <= 4 * BAR * fold and {"drums", "other"} <= stems[0] else None

    def way(t: float, why: str) -> Way:
        held = waits(t) or 0.0
        return Way(t, f"{why}, its voice waits {held / BAR:.1f} bars for a new line" if held else why, held)

    def first_phrase() -> Way:
        """When no phrase start will do. Never 0.0 s as such: that is rarely a bar line."""
        return Way(points.mix_in(new.analysis, blend=True)[0], "the first phrase")

    def ways_in(want: float) -> list[Way]:
        """Every phrase the new song may start on: full openings first, then the nearest."""
        found = {
            t for t in points.phrase_starts(new.analysis)
            if points.room(new.duration_s, t) and waits(t) is not None
        }  # fmt: skip

        def rank(t: float) -> tuple[int, bool, float]:
            wait_s = (waits(t) or 0) * 60 / new.analysis.bpm
            far = abs(t - want) + wait_s + 25 * hollow(t) + 25 * weak_landing(t)
            return thin_until(new.id, t, new.analysis.bpm), stops(t), far

        return [way(t, "a phrase start") for t in sorted(found, key=rank)]

    def bars_in(want: float) -> list[Way]:
        """Full bars inside a phrase. Only for when the mix would fail otherwise."""
        phrases = points.phrase_starts(new.analysis)
        found = [
            t for t in new.analysis.downbeats
            if points.room(new.duration_s, t) and waits(t) == 0 and not stops(t)
            and min((abs(t - p) for p in phrases), default=1) > 0.1
            and not thin_until(new.id, t, new.analysis.bpm)
        ]  # fmt: skip
        return [way(t, "a bar inside a phrase") for t in sorted(found, key=lambda t: abs(t - want))]

    @cache
    def weak() -> tuple[float, ...]:
        return tuple(t for t in points.phrase_starts(new.analysis) if hollow(t) or stops(t))

    @cache
    def low() -> np.ndarray:
        return points.bass(points.thinned(new.audio))

    @cache
    def weak_landing(in_s: float) -> float:
        """How weak the song is 4 to 8 s after coming in here, and how long until its words."""
        first, last = in_s + 4, in_s + 8
        own = points.power(new.audio[round(first * SR) : round(last * SR)])
        deep = points.power(low()[round(first * 1500) : round(last * 1500)])
        return points.landing_cost(
            float(10 * np.log10(usual() / own)), float(10 * np.log10(points.power(low()) / deep)),
            lines.talks_after(new_words, in_s),
        )  # fmt: skip

    def soft(out_s: float, in_s: float) -> int:
        """Would the music sink into a quiet opening here? 0 no, 1 a bit, 2 too much."""
        under = 10 * np.log10(loud(out_s) / opens(in_s))
        return int(under > points.SOFT_DB / 2) + int(under > points.SOFT_DB)

    def thin_opening(out_s: float, in_s: float) -> int:
        """0 is a full opening that soon has words. The higher, the later this way in is tried."""
        weak_after = 0 if plan is not None else min(3, int(weak_landing(in_s)))
        return 2 * soft(out_s, in_s) + int(hollow(in_s) or stops(in_s)) + weak_after

    last = recent[1 - VARIED:]
    often = Counter(last)
    ranks: dict[tuple[str, float], int] = {}
    soft_ends: dict[tuple[str, float, float, float], tuple[float, ...]] = {}
    latest_trick = math.inf
    # On a skip the soonest comes first, and with a plan or a lock the timing is settled already.
    weigh = plan is None and not skip and not last_chance

    def on_time(out_s: float) -> bool:
        """Close enough to the planned exit, or before the limit without a plan?"""
        if plan is not None:
            return abs(out_s - plan.out_at_s) <= NEAR_BARS * bar_s
        return out_s <= entered_s + points.MAX_PLAY_S

    def weak_ends(choice: Choice) -> tuple[float, ...]:
        """The line ends this mix leaves on that are only likely."""
        key = choice.name, choice.ctx.out.cue_s, choice.ctx.exit_beat, choice.ctx.in_.cue_s
        if key not in soft_ends:
            try:
                stops = voice_stops(choice) if words is not None else []
            except Exception:  # the mixdown reports a move that breaks, and drops it for this pair only
                stops = []
            soft_ends[key] = tuple(t for t in stops if lines.weak_at(words, t))
        return soft_ends[key]

    def exit_rank(choice: Choice) -> int:
        """0 a good exit, 1 the song sinks there by itself, 2 and 3 the same on a weak line end, 4 outside
        the usual window, 5 that on a weak end. A skip or a lock takes what comes."""
        if skip or last_chance:
            return 0
        weak = 2 * bool(weak_ends(choice))
        if plan is not None:
            return weak if on_time(choice.ctx.out.cue_s) else LATE
        # The voice may run past the cue. Measure where the echo or fade actually lands.
        key = choice.name, choice.ctx.out.cue_s
        if key not in ranks:
            end = lands_at(choice)
            # A filter takes its own share on top of the song's breakdown.
            most = points.SAG_DB / 2 if choice.name == "filter_fade" else points.SAG_DB
            sinks = points.sag(old.audio, round(end * SR), 60 / choice.ctx.out.bpm * SR) > most
            early, late = points.MIN_PLAY_S, points.MAX_PLAY_S
            ranks[key] = int(sinks) if early <= end - entered_s and choice.ctx.out.cue_s - entered_s <= late \
                and end - entered_s <= late + 2 * BAR * beat_s else LATE  # fmt: skip
        return ranks[key] + (weak if ranks[key] < LATE else weak // 2)

    def cost(choice: Choice) -> float:
        """Which of several clean moves that all fit: near the best moment, a strong landing, not worn out."""
        if choice.name in last[-1:]:
            tired = 3.0
        else:
            tired = often[choice.name] * 0.8
        ideal = abs(lands_at(choice) - entered_s - points.SWEET_PLAY_S) / 20
        # The pair itself settles the rest, so two moves that are equally good both get played.
        toss = random.Random(f"{old.id}:{new.id}:{choice.name}").random() * 1.5
        extra = {"bass_swap": -1.0, "drop_on_4": -3.0, "last_line": 0.5}.get(choice.name, 0.0)
        return tired + ideal + toss + extra + weak_landing(choice.ctx.in_.cue_s)

    def entered(ctx: TransitionContext, into: Way) -> TransitionContext:
        """The wait for the voice, counted in beats of the tempo this side was measured at."""
        return replace(ctx, voice_beat=into.voice_beat * ctx.in_.bpm / new.analysis.bpm)

    marks = (*points.title_lines(words, old.track.title), *points.hook_starts(old.analysis))

    def robs(stop: float) -> bool:
        """Would the old voice stop just before a hook or the line with the title?"""
        return not skip and any(-0.3 < mark - stop < 2 * bar_s for mark in marks)

    @cache
    def stop_of(name: str, out_s: float) -> float:
        """About where the old voice ends when this clean move starts at out_s."""
        if words is None or name in ("drop_on_1", "drop_on_4", "bass_swap"):
            return out_s
        if name == "echo_out" and not words.finished(out_s):
            return next((a for a, _ in words.ends if a > out_s), old.duration_s)
        at = out_s + (2 * bar_s if name == "filter_fade" else 0)
        return at if words.finished(at) else next((a for a, _ in words.ends if a > out_s + 0.1), at)

    def worn(name: str) -> bool:
        """Played twice already in the last changes: it waits while another clean move passes."""
        return often[name] >= 2 and not skip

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
        if name == "echo_out" and words:
            # Keep the last phrase before each distinct breath. Earlier ones just render more solo bars.
            breaths: dict[float, tuple[float, str]] = {}
            for point in outs:
                stop = stop_of(name, point[0])
                breaths[stop] = max(point, breaths.get(stop, point))
            outs = list(breaths.values())
        if plan is not None:
            starts = [t for t in points.phrase_starts(new.analysis) if points.room(new.duration_s, t)]
            starts = starts or [first_phrase().at_s]
            in_s = min(starts, key=lambda t: abs(t - plan.in_at_s))
            in_why = "the planned phrase"
        else:
            in_s, in_why = points.mix_in(new.analysis, blend=synced, words=new_words)
        fits = points.room(new.duration_s, in_s)
        if name == "drop_on_4":
            if not points.has_pickup(new.analysis, in_s) or not fits:
                return None, "the new song has no pickup on beat 4"
            if points.cuts_vocal(new.analysis, in_s - 60 / new.analysis.bpm, words=new_words):
                return None, "its pickup cuts a line"
            if thin_opening(outs[0][0], in_s):
                return None, "the new song opens thin there"
            ins = [Way(in_s, in_why)]
        elif move.tier != "clean":  # a trick finds its own way in
            ins = [Way(in_s, in_why) if fits else first_phrase()]
        else:
            ins = [Way(in_s, in_why)] if fits and waits(in_s) == 0 else []
            ins += [w for w in ways_in(in_s) if not ins or abs(w.at_s - in_s) > 0.1]
            ins = ins or [first_phrase()]
        if synced:
            ins = [w for w in ins if new.duration_s - w.at_s >= (bars + 8 + 8) * BAR * 60 / new.analysis.bpm]
            if not ins:
                return None, "the new song is too short to blend into"
        old_until = getattr(move, "old_until", None)
        no = ""
        # A fade has to end on a breath, and those are rare, so it may look at every phrase start.
        fresh = []
        for i, (out_s, out_why) in enumerate(outs):
            late = 20 if move.tier == "clean" and robs(stop_of(name, out_s)) else 0
            if out_s > entered_s + points.MAX_PLAY_S:  # past the limit already: don't wait for a hook as well
                late = 0
            # The usual way in first, unless the music would sink there or it is a sparse intro.
            ways = sorted(ins[:ENTRIES], key=lambda w: thin_opening(out_s, w.at_s)) if len(ins) > 1 else ins
            # An echo waits for a whole sentence. Try the entries at that breath before moving the exit.
            order = i * ENTRIES if name == "echo_out" and words else i
            # Measured line ends first, then weak ones, then whatever comes too late.
            tier = 0
            if not skip and not last_chance:
                tier = int(lines.weak_at(words, stop_of(name, out_s))) + 2 * (not on_time(out_s))
            fresh += [
                (tier, order + j + late, i, out_s, out_why, w) for j, w in enumerate(ways)
                if not {(name, round(out_s, 2), t) for t in (round(w.at_s, 2), ANY_WAY)} & spent
            ]  # fmt: skip
        fresh.sort(key=lambda spot: spot[:3])
        most = len(fresh) if move.tier == "clean" else WILD_SPOTS
        best: Choice | None = None
        rank = LATE + 2
        checked: set[float] = set()
        for *_, out_s, out_why, into in fresh[:most]:
            if out_s in checked:
                continue
            in_s = into.at_s
            ctx = entered(context_for(old, new, out_s, in_s, bars, stems, seed), into)
            ctx = replace(ctx, out=replace(ctx.out, marks=marks), in_=replace(ctx.in_, weak=weak()))
            blocked = points.why_not_synced(ctx) if synced else None
            if name == "echo_out" and words and not words.finished(out_s):
                # Let the current line finish, then echo to the next downbeat.
                pause = stop_of(name, out_s)
                ctx = replace(ctx, exit_beat=(pause - out_s) * ctx.out.bpm / 60)
                out_why += f", line finishes at {pause:.1f}s"
            if blocked is None and old_until and words is not None:
                gone = out_s + old_until(ctx) * 60 / ctx.out.bpm
                if name == "filter_fade" and not words.finished(gone):
                    # The voice finishes its line first, and the filter waits for it.
                    pause = next((a for a, _ in words.ends if a > out_s + bar_s), math.inf)
                    if pause < out_s + 8 * bar_s and {"drums", "bass", "vocals", "other"} <= stems[0]:
                        ctx = replace(ctx, exit_beat=(pause + 0.05 - out_s) * ctx.out.bpm / 60)
                        out_why += f", line finishes at {pause:.1f}s"
                        gone = pause + 0.05
                blocked = None if words.finished(gone) else "it would fade out in the middle of a line"
                if synced and points.singing(old.analysis, out_s, gone, words):
                    sings = in_s + into.voice_beat * 60 / ctx.in_.bpm
                    end = in_s + old_until(ctx) * 60 / ctx.in_bpm
                    if sings < end and points.singing(new.analysis, sings, end, new_words):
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
                reason = f"{why}. Out at {out_why}. Incoming cue {in_s:.1f}s, {into.why}"
                choice = Choice(name, ctx, synced, reason, suits)
                priority = exit_rank(choice)
                if weak_ends(choice):
                    at = ", ".join(f"{t:.1f}s" for t in weak_ends(choice))
                    choice = replace(choice, reason=f"{reason}, on a weak line end at {at}")
                if move.tier != "clean":
                    if priority >= LATE and lands_at(choice) > latest_trick:
                        no = no or "it would keep the old song on too long"
                        continue
                    if not weak_ends(choice):
                        return choice, ""
                    best = best or replace(choice, fit=suits * WEAK_FIT)
                    continue
                if priority == 0:
                    return choice, ""
                checked.add(out_s)
                if priority < rank:
                    best, rank = choice, priority
                continue
            no = no or blocked
        return (best, "") if best else (None, no)

    def spots(bars: int) -> dict[str, Choice]:
        """Every wild move that really has a place to go, with the context it would be rendered with."""
        names = [name for name, move in REGISTRY.items() if move.tier != "clean" and works(name)]
        found = {name: attempt(name, bars, "")[0] for name in names}
        return {name: choice for name, choice in found.items() if choice}

    def roll(clean: Choice, bars: int) -> Choice | None:
        nonlocal latest_trick
        if weigh:  # a trick is no reason to stay past the limit, unless the clean mix does too
            latest_trick = lands_at(clean) + 2 * bar_s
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

    def last_resort(anywhere: bool = True) -> Choice | None:
        """Any bar line and any breath will do here. The rules on voices and holes stay as they are.

        anywhere=False: from a phrase start like every other move, as one of several that fit.
        """
        earliest = max(now_s + CUT_PREP_S, free_from_s) + 2 * beat_s
        exits: dict[float, tuple[float, float]] = {}
        ideal = entered_s + points.SWEET_PLAY_S if plan is None else plan.out_at_s
        for bar in old.analysis.downbeats if anywhere else points.phrase_starts(old.analysis):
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
            if not skip and not last_chance:
                cost += 60 * (stop < entered_s + points.MIN_PLAY_S)
                cost += (points.MAX_PLAY_S - points.SWEET_PLAY_S) * lines.weak_at(words, stop)
            # Of the bars that wait for the same breath, the last one waits least.
            exits[round(stop, 2)] = cost, bar
        want = plan.in_at_s if plan else points.mix_in(new.analysis, blend=False, words=new_words)[0]
        ways = bars_in(want) if any_bar else ways_in(want) or [first_phrase()]
        picks = [
            (i + j + 5 * thin_opening(stop, w.at_s) + 20 * robs(stop), i, stop, bar, w)
            for i, (stop, (_, bar)) in enumerate(sorted(exits.items(), key=lambda x: x[1][0])[:16])
            for j, w in enumerate(ways[:ENTRIES])
        ]
        for _, _, stop, bar, into in sorted(picks, key=lambda pick: pick[:2]):
            if {("last_line", round(bar, 2), t) for t in (round(into.at_s, 2), ANY_WAY)} & spent:
                continue
            ctx = context_for(old, new, bar, into.at_s, 1, stems, seed)
            stops_at = (stop - bar) * ctx.out.bpm / 60
            ctx = replace(entered(ctx, into), exit_beat=stops_at)
            why = "any bar line" if anywhere else "a phrase start"
            why = f"{why}. Its line ends at {stop:.1f}s. Incoming cue {into.at_s:.1f}s, {into.why}"
            if lines.weak_at(words, stop):
                why += f", on a weak line end at {stop:.1f}s"
            return Choice("last_line", ctx, False, why)
        return None

    notes: list[str] = []
    if plan is not None and not skip and plan.transition != "drop_on_1":
        if plan.transition == last_trick(recent):
            notes.append(f"{plan.transition} was planned but it was the last trick")
        elif worn(plan.transition):
            notes.append(f"{plan.transition} was planned but it played twice lately")
        elif works(plan.transition):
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
    turn = [("echo_out", 1), ("filter_fade", 2)]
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
        clean.extend([("filter_fade", 2, "short fade"), ("bass_swap", 4, "short blend")])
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

    clean.insert(len(clean) - 1 if works("drop_on_1") else len(clean), ("last_line", 1, "last resort"))
    clean = [option for option in clean if works(option[0])]
    # One that played twice lately waits for the others, but a bare cut is worse than a third time.
    clean.sort(key=lambda option: (option[0] == "drop_on_1", worn(option[0])))
    selected: Choice | None = None
    for name, bars, why in clean:
        if selected and (name == "drop_on_1" or (name == "last_line" and not weigh)):
            continue
        if name == "last_line":
            choice, no = last_resort(anywhere=selected is None), "no bar line left"
        else:
            choice, no = attempt(name, bars, why)
        if choice is None:
            notes.append(f"no {name}: {no}")
            continue
        if weigh:
            order = exit_rank(choice), worn(name), cost(choice)
            if selected is None or order < (exit_rank(selected), worn(selected.name), cost(selected)):
                selected = choice
            continue
        if selected is None or exit_rank(choice) < exit_rank(selected):
            selected = choice
        if exit_rank(selected) == 0:
            break
    if selected:
        wilder = roll(selected, 1)
        if wilder:
            return wilder
        extra = f" [{'; '.join(notes)}]" if notes else ""
        return replace(selected, reason=selected.reason + extra)
    return "; ".join(notes)
