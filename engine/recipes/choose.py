"""Asks the live engine for its transition. A recipe says which songs and where; the move is the engine's."""

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from dj.contracts import PlannedTransition
from dj.engine import planner, points
from dj.engine.align import lock_drums
from dj.engine.planner import Choice
from dj.engine.tracks import Song, StemStore
from dj.engine.transitions import REGISTRY, RenderPlan, TransitionContext
from dj.mixplan.recipe import settings_of

from .cache import Impossible

CLEAN = ("bass_swap", "last_line", "echo_out", "filter_fade")


def names(stems: StemStore, old: Song, new: Song) -> planner.Stems:
    return stems.names(old.id), stems.names(new.id)


def pinned(
    move: str, old: Song, new: Song, stems: StemStore, out_s: float, in_s: float, bars: int, why: str,
    *, exit_beat: float = 0.0, carry: int = 0, voice_beat: float = 0.0, straight: bool = False,
) -> Choice:  # fmt: skip
    """The engine's move on cues the recipe has settled: the context its own planner would hand it.

    straight: the recipe has read both beats from the drums, so the grid's own rounding is no drift.
    """
    ctx = planner.context_for(old, new, out_s, in_s, bars, names(stems, old, new), 0)
    ctx = replace(ctx, exit_beat=exit_beat, carry=carry, voice_beat=voice_beat)
    synced = bool(getattr(REGISTRY[move], "synced", False))
    if synced and (no := points.why_not_synced(ctx)) and not (straight and ctx.gap <= points.MAX_GAP):
        raise Impossible(f"The engine can't blend these: {no}.")
    return Choice(move, ctx, synced, why)


def asked(
    old: Song, new: Song, stems: StemStore, out_s: float, in_s: float, moves: Sequence[str] = CLEAN,
    entered_s: float = 0.0, free_from_s: float = 0.0,
) -> Choice:  # fmt: skip
    """The live planner's own choice for leaving at out_s, one move after the other until it leaves there."""
    seen: list[str] = []
    spare: Choice | None = None
    for name in moves:
        move = REGISTRY[name]
        wanted = PlannedTransition(
            from_id=old.id, to_id=new.id, transition=name, out_at_s=out_s, in_at_s=in_s,
            bars=planner.BLEND_BARS if getattr(move, "synced", False) else move.min_bars,
            stretch_ratio=1.0, tier=move.tier, reason="the recipe's spot",
        )  # fmt: skip
        found = planner.plan_transition(
            old, new, entered_s=entered_s, free_from_s=free_from_s, now_s=max(0.0, free_from_s - 20),
            plan=wanted, skip=False, last_chance=False, recent=[], stems=names(stems, old, new),
            sync_prep_s=0.0, wild=lambda *_: None, seed=0,
            broken={(other, old.id, new.id) for other in REGISTRY if other != name},
        )  # fmt: skip
        if isinstance(found, str):
            seen.append(found)
            continue
        if found.synced:  # as the live engine does before it renders a blend
            found = replace(found, ctx=lock_drums(found.ctx, old.audio, new.audio)[0])
        if name != "bass_swap":  # the old drums stay under the new song for some bars
            carry = max(found.ctx.carry, 4 if old.analysis.bpm > 130 else 2)
            found = replace(found, ctx=replace(found.ctx, carry=carry))
        if abs(found.ctx.out.cue_s - out_s) < 0.05:
            return found
        seen.append(f"{name} would leave at {found.ctx.out.cue_s:.1f}s")
        spare = spare or found
    if spare:
        return spare
    raise Impossible("The engine finds no transition there: " + "; ".join(seen))


def engine_render(move: str, ctx: TransitionContext, settings: dict[str, Any] | None) -> RenderPlan:
    """The engine's plan, from the move's stored settings where it has any."""
    replay = getattr(REGISTRY[move], "replay", None)
    if replay and settings:
        plan: RenderPlan = replay(ctx, settings)
        return plan
    return REGISTRY[move].render(ctx)


def blend_from(move: str, ctx: TransitionContext, plan: RenderPlan) -> float:
    """The plan beat where the engine starts to change something."""
    if move == "bass_swap":
        return 0.0
    if move == "filter_fade":
        return plan.land - 8
    return min(plan.land, ctx.exit_beat) if move in ("echo_out", "last_line") else plan.land


def leg(
    choice: Choice, old: Song, new: Song, layer: dict[str, Any] | None, moment: float,
    blend: float | None = None,
    bpm: tuple[float, float] | None = None,
    move: dict[str, Any] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Everything that decides the sound, as plain JSON.

    bpm: both songs' tempos, where the recipe needs the new song to run exactly from one mark to another.
    The engine measures them within 0.03 %, which is nothing to the ear, but its stretcher sets the waves of
    a voice differently for it, and an approved clip should come back as it was.
    move: what one of the engine's creative moves would decide by itself, where the recipe has settled it.
    """
    ctx = choice.ctx
    engine = engine_render(choice.name, ctx, move)
    settings = settings_of(choice, old, new, ctx.in_.cue_s, [])
    if move is not None:
        settings["move"] = move
    return {
        "from": old.id, "to": new.id, "move": choice.name, "why": choice.reason,
        "settings": settings,
        "layer": layer, "moment": moment,
        "blend": blend_from(choice.name, ctx, engine) if blend is None else blend, "land": engine.land,
        "bpm": list(bpm) if bpm else None,
    }  # fmt: skip
