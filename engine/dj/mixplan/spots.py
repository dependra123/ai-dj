"""Where one move could go in one pair: the live planner's own answer, asked again for spot after spot."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Set
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from dj.brain import music
from dj.contracts import PlannedTransition
from dj.engine import lines, planner, points
from dj.engine.align import lock_drums
from dj.engine.dsp import SR
from dj.engine.grid import BAR
from dj.engine.planner import Choice, Stems
from dj.engine.tracks import Song
from dj.engine.transitions import REGISTRY
from dj.mixplan.recipe import bank_clip

SKIPPED = ("drop_on_1",)  # a bare cut: rejected by ear
LAST_LINE = "last_line"
MOST_ENTRIES = 3
MOST_EXITS = 8
OPENING_S = 2.0
LATEST_ENTRY = 0.4  # of the song
RISER_BARS = 2


class Spot(NamedTuple):
    choice: Choice
    planned_in_s: float  # the cue before the drums were lined up
    clips: list[dict[str, Any]]


def moves() -> list[str]:
    """Every move worth trying, in a fixed order."""
    return [n for n, move in REGISTRY.items() if n not in SKIPPED and getattr(move, "enabled", True)]


def seed_for(from_id: str, to_id: str, name: str) -> int:
    text = f"{from_id}{to_id}{name}".encode()
    return int.from_bytes(hashlib.sha256(text).digest()[:4]) >> 2


def came_in(song: Song) -> float:
    """Where the song on air most likely started."""
    return music.mix_in_point(song.analysis)


def latest(old: Song) -> float:
    """The live engine wants the new song in by then, so a clean mix that lands later would never play."""
    return came_in(old) + points.MAX_PLAY_S + 2 * BAR * 60 / old.analysis.bpm


def exits(old: Song) -> list[float]:
    """Phrase starts to leave on, the set builder's own choice first, then its neighbours."""
    entered = came_in(old)
    due, _ = music.mix_out_point(old.analysis, entered, False, old.duration_s)
    soonest, last = entered + points.MIN_PLAY_S, latest(old)
    starts = [t for t in points.phrase_starts(old.analysis) if soonest <= t <= last] or [due]
    return sorted(starts, key=lambda t: abs(t - due))[:MOST_EXITS]


def entries(new: Song) -> list[float]:
    """Phrase starts to come in on: the set builder's choice, then the ones that open fullest.

    A sparse entry makes any trick feel weak (docs/MIX-FEEDBACK.md, sample 10).
    """
    first = music.mix_in_point(new.analysis)
    words = lines.voice_map(new.id, new.analysis, entering=True)
    size = round(OPENING_S * SR)

    def loud(t: float) -> float:
        part = new.audio[round(t * SR) : round(t * SR) + size]
        return float(np.mean(np.square(part, dtype=np.float64))) if len(part) else 0.0

    def clear(t: float) -> bool:
        # Between two sentences, not just at any breath, as the planner wants it.
        return points.room(new.duration_s, t) and not points.cuts_vocal(
            new.analysis, t, words=words, leaving=True
        )

    starts = [t for t in points.phrase_starts(new.analysis) if clear(t)]
    early = [t for t in starts if t <= max(music.MAX_ENTRY_S, new.duration_s / 4)]
    # A song that sings over all its early phrase starts can still come in further on.
    usable = early or [t for t in starts if t <= LATEST_ENTRY * new.duration_s]
    if clear(first):
        usable = [t for t in usable if abs(t - first) > 1 and loud(t) > 1.25 * loud(first)]
        return [first, *sorted(usable, key=loud, reverse=True)[: MOST_ENTRIES - 1]]
    return [*sorted(usable, key=loud, reverse=True)[: MOST_ENTRIES - 1], first]


def spots(name: str, old: Song, new: Song, stems: Stems, bank: Path) -> Iterator[Spot | str]:
    """Different places for this move, likeliest first. A string says why one gave nothing."""
    seed = seed_for(old.id, new.id, name)
    outs, ins = exits(old), entries(new)
    seen: set[tuple[float, float, float]] = set()
    asked = sorted((i + j, i, j) for i in range(len(outs)) for j in range(len(ins)))
    for _, i, j in asked:
        found = _ask(name, old, new, stems, seed, outs[i], ins[j], _spent(seen, name))
        if isinstance(found, str):
            yield found.split("; no ")[0].removeprefix(f"{name} was planned but ").strip() or "no other spot"
            continue
        ctx = found.ctx
        # The wild moves look for their own landing from the cue on, so two cues can mean the same mix.
        spot = round(ctx.out.cue_s, 2), round(ctx.in_.cue_s, 2), round(ctx.exit_beat, 2)
        if spot in seen:
            continue
        seen.add(spot)
        if REGISTRY[name].tier == "clean" and planner.lands_at(found) > latest(old):
            yield "lands after the song's time is up"
            continue
        planned = ctx.in_.cue_s
        if ctx.out.cue_s not in points.phrase_starts(old.analysis) or planned not in points.phrase_starts(
            new.analysis
        ):
            yield "off_grid: cue outside a phrase start"
            continue
        if found.synced:
            lined_up = _line_up(found, old, new)
            if lined_up is None:
                yield "no longer fits once the drums are lined up"
                continue
            found = lined_up
        clips: list[dict[str, Any]] = []
        if name == "tempo_jump":  # a climb needs one thing that grows
            riser = bank_clip("bridge", "riser", RISER_BARS, ctx.in_bpm, seed, bank)
            if riser:
                clips = [riser]
        yield Spot(found, planned, clips)


def _spent(seen: set[tuple[float, float, float]], name: str) -> Set[tuple[str, float, float]]:
    return {(name, out, in_) for out, in_, _ in seen}


def _ask(
    name: str, old: Song, new: Song, stems: Stems, seed: int, out_s: float, in_s: float,
    spent: Set[tuple[str, float, float]],
) -> Choice | str:  # fmt: skip
    entered = came_in(old)
    move = REGISTRY[name]
    wanted = PlannedTransition(
        from_id=old.id, to_id=new.id, transition=name, out_at_s=out_s, in_at_s=in_s,
        bars=planner.BLEND_BARS if getattr(move, "synced", False) else move.min_bars,
        stretch_ratio=1.0, tier=move.tier, reason="",
    )  # fmt: skip
    return planner.plan_transition(
        old, new, entered_s=entered, free_from_s=entered, now_s=entered,
        plan=None if name == LAST_LINE else wanted,  # it has a search of its own, over every bar line
        skip=False, last_chance=False, recent=[], stems=stems, sync_prep_s=0.0, wild=lambda *_: None,
        seed=seed, any_bar=False,
        broken={(other, old.id, new.id) for other in REGISTRY if other != name}, spent=spent,
    )  # fmt: skip


def _line_up(choice: Choice, old: Song, new: Song) -> Choice | None:
    """Both songs' drums together, as the live engine does before it renders a blend."""
    ctx, _ = lock_drums(choice.ctx, old.audio, new.audio)
    words = lines.voice_map(new.id, new.analysis, entering=True)
    wild = REGISTRY[choice.name].tier != "clean"
    if ctx.in_.cue_s not in points.phrase_starts(new.analysis):
        return None
    if wild or not points.cuts_vocal(new.analysis, ctx.in_.cue_s, words=words):
        choice = replace(choice, ctx=ctx)
    if wild and not planner.fit(choice.name, choice.ctx) > 0:
        return None
    return choice
