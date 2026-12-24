"""A finished choice <-> a MixRecipe, and a MixRecipe -> the same samples again.

`settings` has three parts, all plain JSON:
  move   what the move decided (move.settings(ctx)); empty for the clean moves, which decide nothing
  mix    both cues, tempos, bars, seed, voice exit and entry, old drums and gains.
         Also leaves_s and entry_s, measured on the result: where the old song is first touched, and where
         the new one comes in for good
  clips  effects-bank sounds by what was asked of the bank, never by path
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from dj.analysis.voices import pin
from dj.config import load_config
from dj.contracts import MixRecipe
from dj.engine import points
from dj.engine.dsp import SR
from dj.engine.mixdown import Rendered, StemLoader, mixdown
from dj.engine.planner import Choice
from dj.engine.tracks import Song, StemStore
from dj.engine.transitions import REGISTRY, RenderPlan, Side, TransitionContext
from dj.mixplan.versions import content

GAIN_SLACK = 1e-6
# The engine defaults an absent bed to unity. Earlier rolls without the last word cannot replay.
REPEAT_FIELDS = {
    "land", "roll", "hit", "groove", "lift", "voice_end", "last", "src", "voice_from", "snare_bar",
}


class DoesNotFit(Exception):
    """The songs or the bank are no longer what the recipe was made from."""


@dataclass(frozen=True)
class Replayed:
    ctx: TransitionContext
    made: Rendered
    outgoing: np.ndarray  # the old song's share of made.audio, for the checks


def settings_of(
    choice: Choice, old: Song, new: Song, planned_in_s: float, clips: list[dict[str, Any]]
) -> dict[str, Any]:
    """Everything that decides the sound, once and for all. Goes through JSON so a replay gets the same."""
    ctx, move = choice.ctx, REGISTRY[choice.name]
    decide = getattr(move, "settings", None)
    made = {
        "move": decide(ctx) if decide else {},
        "mix": {
            "out_s": ctx.out.cue_s, "out_beat": ctx.out.cue_beat, "out_bpm": ctx.out.bpm,
            "in_s": ctx.in_.cue_s, "in_beat": ctx.in_.cue_beat, "in_bpm": ctx.in_.bpm,
            "planned_in_s": planned_in_s,  # before the drums were lined up
            "bars": ctx.bars, "fold": ctx.in_.fold, "seed": ctx.seed, "synced": choice.synced,
            "exit_beat": ctx.exit_beat, "carry": ctx.carry, "voice_beat": ctx.voice_beat,
            "gain_from": old.gain, "gain_to": new.gain,
            "stems_from": sorted(ctx.out.stems), "stems_to": sorted(ctx.in_.stems),
        },
        "clips": clips,
    }  # fmt: skip
    plain: dict[str, Any] = json.loads(json.dumps(made, default=float))
    return plain


def context_of(settings: dict[str, Any], old: Song, new: Song) -> TransitionContext:
    mix = settings["mix"]
    for song, was in ((old, mix["gain_from"]), (new, mix["gain_to"])):
        if abs(song.gain - was) > GAIN_SLACK:
            raise DoesNotFit(f"{song.id} is played at another level now")
    left = Side(
        old.id, old.analysis, old.grid, mix["out_s"], mix["out_beat"], mix["out_bpm"], 1.0,
        frozenset(mix["stems_from"]),
    )  # fmt: skip
    right = Side(
        new.id, new.analysis, new.grid, mix["in_s"], mix["in_beat"], mix["in_bpm"], mix["fold"],
        frozenset(mix["stems_to"]),
    )  # fmt: skip
    return TransitionContext(
        left, right, mix["bars"], mix["seed"], mix["exit_beat"], mix["carry"], mix["voice_beat"]
    )


def bank_clip(slot: str, kind: str, bars: int, bpm: float, seed: int, bank: Path) -> dict[str, Any] | None:
    """What to ask the bank for, and the clip that answers. None when nothing in the bank fits."""
    from dj.ai.fxbank import pick, store

    bpm = round(bpm, 2)  # as pick() does
    try:
        clip, _ = pick.choose(store.load_index(bank), kind, bars, bpm, None, seed)
    except LookupError:
        return None
    source = content(Path(clip.path))
    fitted = pick.render(bank, kind, bars, bpm, None, seed)
    return {
        "slot": slot, "id": clip.id, "kind": kind, "bars": bars, "bpm": bpm, "seed": seed,
        "source": source, "fitted": content(Path(fitted.audio_path)),
        "hit_at_s": fitted.hit_at_s, "start_offset_s": fitted.start_offset_s,
    }


def clips_current(clips: list[dict[str, Any]], bank: Path) -> bool:
    return all(
        bank_clip(c["slot"], c["kind"], c["bars"], c["bpm"], c["seed"], bank) == c for c in clips
    )


def _with_clips(settings: dict[str, Any], bank: Path) -> dict[str, Any]:
    """The move's settings with every clip as a file that is there right now."""
    from dj.ai.fxbank import FxBank

    move = dict(settings["move"])
    for asked in settings["clips"]:
        now = bank_clip(asked["slot"], asked["kind"], asked["bars"], asked["bpm"], asked["seed"], bank)
        if now != asked:
            raise DoesNotFit(f"the effects bank no longer gives {asked['id']}")
        found = FxBank(bank).pick(asked["kind"], asked["bars"], asked["bpm"], None, asked["seed"])
        # pick() has turned it down already.
        move[asked["slot"]] = {
            "path": found.audio_path, "hit_at_s": found.hit_at_s, "start_offset_s": found.start_offset_s,
            "gain_db": 0.0,
        }  # fmt: skip
    return move


def _plan(name: str, settings: dict[str, Any], ctx: TransitionContext, bank: Path | None) -> RenderPlan:
    move = REGISTRY[name]
    again = getattr(move, "replay", None)
    if again:
        plan: RenderPlan = again(ctx, _with_clips(settings, bank or load_config().fxbank_dir))
        return plan
    return move.render(ctx)


def render(
    name: str, settings: dict[str, Any], old: Song, new: Song, stems: StemLoader, bank: Path | None = None
) -> Replayed:
    """The mix these settings stand for, through the live engine's own mixdown."""
    ctx = context_of(settings, old, new)
    plan = _plan(name, settings, ctx, bank)
    outgoing: list[np.ndarray] = []
    load = stems
    if not isinstance(stems, StemStore):  # mixdown asks from several threads at once
        sources = {
            (old.id if c.deck == "a" else new.id, c.source) for c in plan.clips if c.source != "mix"
        }
        loaded: dict[Any, np.ndarray] = {key: stems(*key) for key in sources}

        def cached(tid: str, name: str) -> np.ndarray:
            return loaded[tid, name]

        load = cached

    made = mixdown(plan, ctx, old.audio, new.audio, load, outgoing, draft=False)
    return Replayed(ctx, made, outgoing[0])


def preview(
    recipe: MixRecipe, old: Song, new: Song, bank: Path | None = None
) -> tuple[TransitionContext, RenderPlan]:  # fmt: skip
    """What replay() would render, without the sound. Takes milliseconds. Raises DoesNotFit as replay does."""
    _still_fits(recipe, old, new)
    try:
        ctx = context_of(recipe.settings, old, new)
        return ctx, _plan(recipe.transition, recipe.settings, ctx, bank)
    except (OSError, RuntimeError, LookupError, ValueError) as error:
        raise DoesNotFit("cannot reproduce the saved mix") from error


def replay(recipe: MixRecipe, old: Song, new: Song, stems: StemLoader, bank: Path | None = None) -> Replayed:
    """The recipe's mix again, sample for sample. Raises DoesNotFit when it can't be.

    `stems` must be a StemStore whose `gains` hold both songs' gains, as the live engine's does.
    """
    _still_fits(recipe, old, new)
    config = getattr(stems, "config", None)
    try:
        with pin(old.id, new.id, config=config or load_config()):
            played = render(recipe.transition, recipe.settings, old, new, stems, bank)
    except (OSError, RuntimeError, LookupError, ValueError) as error:
        raise DoesNotFit("cannot reproduce the saved mix") from error
    if audio_hash(played.made) != recipe.audio_hash:
        raise DoesNotFit("the rendered audio or its joins changed")
    return played


def _still_fits(recipe: MixRecipe, old: Song, new: Song) -> None:
    if (old.id, new.id) != (recipe.from_id, recipe.to_id):
        raise DoesNotFit("the recipe is for two other songs")
    # Its beats and tempos are numbers of their own, so a grid that was moved since would go unnoticed.
    mix = recipe.settings.get("mix", {})
    for song, key in ((old, "out_s"), (new, "planned_in_s")):
        if mix.get(key) not in points.phrase_starts(song.analysis):
            raise DoesNotFit(f"{key} is no phrase start of {song.id} any more")
    if recipe.transition == "beat_repeat" and not REPEAT_FIELDS <= recipe.settings.get("move", {}).keys():
        raise DoesNotFit("obsolete beat repeat settings")


def audio_hash(made: Rendered) -> str:
    """The samples, and where they join both songs."""
    digest = hashlib.sha256(f"{made.a_from}:{made.b_to}:{made.audio.shape}".encode())
    digest.update(np.ascontiguousarray(made.audio))
    return digest.hexdigest()[:32]


def entered_at(made: Rendered, ctx: TransitionContext) -> float:
    """Song time where the new song comes in for good, counted back from where it plays on untouched."""
    whole = [c.at for c in made.plan.clips if c.deck == "b" and c.source == "mix" and not c.fn]
    beats = made.plan.tail_end - min([*whole, made.plan.land])
    return max(0.0, made.b_to / SR - beats * 60 / ctx.in_bpm)


def landed_at(made: Rendered, ctx: TransitionContext) -> float:
    """Song time of the new song at the moment it takes over."""
    return max(0.0, made.b_to / SR - (made.plan.tail_end - made.plan.land) * 60 / ctx.in_bpm)


def recipe_id(from_id: str, to_id: str, transition: str, settings: dict[str, Any], sound: str) -> str:
    """The same sound has the same id whenever it is made, and whatever it scored."""
    parts = [from_id, to_id, transition, settings, sound]
    text = json.dumps(parts, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def to_recipe(
    choice: Choice, settings: dict[str, Any], played: Replayed, versions: dict[str, str]
) -> MixRecipe:
    """Without checks and score: those come once it has been judged. Completes `settings`."""
    ctx, made = played.ctx, played.made
    settings["mix"] |= {"leaves_s": made.a_from / SR, "entry_s": entered_at(made, ctx)}
    sound = audio_hash(made)
    from_id, to_id = ctx.out.track_id, ctx.in_.track_id
    return MixRecipe(
        id=recipe_id(from_id, to_id, choice.name, settings, sound), from_id=from_id, to_id=to_id,
        transition=choice.name, tier=REGISTRY[choice.name].tier, out_at_s=ctx.out.cue_s,
        in_at_s=max(0.0, settings["mix"]["planned_in_s"]), lands_at_s=made.b_to / SR, bars=ctx.bars,
        stretch_ratio=ctx.out.bpm / ctx.in_bpm if choice.synced else 1.0, seed=ctx.seed, settings=settings,
        clips=[clip["id"] for clip in settings["clips"]], versions=versions, checks=[], score=0.0,
        reason=choice.reason, audio_hash=sound, created_at=datetime.now(UTC).isoformat(),
    )  # fmt: skip
