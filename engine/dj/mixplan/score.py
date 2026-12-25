"""How good a mix that passed is, and which three of a pair to keep. Every number comes with its reason."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass

from dj.contracts import MixRecipe
from dj.engine.transitions.wild.rules import Facts
from dj.mixplan.checks import OFF_GRID_MS, OVER_DB
from dj.mixplan.ear import ear_score

KEEP = 3
# The listener said yes to these by ear (docs/MIX-FEEDBACK.md, "What works").
APPROVED = frozenset({
    "acapella_over_beat", "beat_repeat", "fake_drop", "vocal_handover", "tone_play", "reverse_swell",
    "dembow_flip", "house_flip", "jersey_flip",
})  # fmt: skip
PLAIN = frozenset({"echo_out", "last_line"})  # they fit nearly every pair, so they are heard too often
RATING_STEP = 0.05
RATING_MOST = 0.2
FULL_DB, THIN_DB = 0.0, -9.0  # opening levels worth everything and nothing


@dataclass(frozen=True)
class Rating:
    """One thumb on one recipe. Job N keeps the table; the newest on a recipe counts."""

    recipe_id: str
    transition: str
    up: bool


def blocked(ratings: Iterable[Rating]) -> frozenset[str]:
    """Recipes whose last thumb was down. They are never played again."""
    last = {rating.recipe_id: rating.up for rating in ratings}
    return frozenset(key for key, up in last.items() if not up)


def liking(ratings: Iterable[Rating]) -> dict[str, float]:
    """What the thumbs say about each move, a little per recipe rated, so one tap never bans a move."""
    last = {rating.recipe_id: rating for rating in ratings}
    total: dict[str, float] = {}
    for rating in last.values():
        total[rating.transition] = total.get(rating.transition, 0.0) + (1 if rating.up else -1)
    return {move: max(-RATING_MOST, min(RATING_MOST, RATING_STEP * n)) for move, n in total.items()}


def _part(value: float, worst: float, best: float) -> float:
    return max(0.0, min(1.0, (value - worst) / (best - worst)))


def quality(recipe: MixRecipe, opening_db: float, fit: float, off_plan_s: float,
            facts: Facts | None = None) -> tuple[float, str]:  # fmt: skip
    """(0..1, why), from the measurements only. Ratings come on top when recipes are kept.

    opening_db: checks.opening_db. fit: the move's own opinion. off_plan_s: how far the way out is from
    where the set builder would leave. facts: for the ear score, which sets the base. Without them it is
    the old 0.3.
    """
    values = {check.name: check.value or 0.0 for check in recipe.checks}
    opening = _part(opening_db, THIN_DB, FULL_DB)
    grid = 1 - min(1.0, abs(values["off_grid"]) / OFF_GRID_MS)
    room = 1 - min(1.0, max(0.0, values["clipping"]) / OVER_DB)
    gap = abs(recipe.settings["mix"]["out_bpm"] * recipe.settings["mix"]["fold"]
              / recipe.settings["mix"]["in_bpm"] - 1)  # fmt: skip
    ear, heard = ear_score(known=facts) if facts else (1.0, "")
    score = 0.3 * ear + 0.25 * opening + 0.08 * grid + 0.04 * room
    notes = [f"opening {opening_db:+.1f} dB", f"hits {values['off_grid']:+.0f} ms"]
    if heard:
        notes.append(f"ear {ear:.2f}: {heard}")
    if recipe.tier != "clean":
        score += 0.12 * fit
        notes.append(f"fit {fit:.2f}")
    if recipe.transition in APPROVED:
        score += 0.05
        notes.append("a move approved by ear")
    if recipe.transition in PLAIN:
        score -= 0.06
        notes.append("a move that fits nearly everywhere")
    if gap > 0.1 and recipe.transition != "tempo_jump":
        score -= 0.05
        notes.append(f"{gap:.0%} tempo jump")
    if recipe.settings["mix"]["carry"]:
        score -= 0.02
        notes.append("old drums fill a rest")
    if off_plan_s > 4:
        score -= 0.1 * min(1.0, off_plan_s / 45)
        notes.append(f"{off_plan_s:.0f} s from the best time to leave")
    # A small draw per pair, or pairs that are alike would all get the same trick.
    draw = hashlib.sha256(f"{recipe.from_id}{recipe.to_id}{recipe.transition}".encode()).digest()[0] / 255
    return round(max(0.0, min(1.0, score + 0.1 * draw)), 3), ", ".join(notes)


def keep(passed: list[MixRecipe], ratings: Iterable[Rating] = ()) -> tuple[list[MixRecipe], dict[str, str]]:
    """(kept, best first, with ratings in their score; why each of the others was dropped, by id).

    At most KEEP. A calm mix and a trick each get a place when they pass, because the chaos dial asks for one
    or the other. A second calm move comes next, since most changes are calm and echo_out alone gets samey.
    The same move twice only when nothing else passed.
    """
    ratings = list(ratings)
    bad, likes = blocked(ratings), liking(ratings)

    def total(recipe: MixRecipe) -> float:
        return round(max(0.0, min(1.0, recipe.score + likes.get(recipe.transition, 0.0))), 3)

    ranked = sorted(passed, key=lambda r: (-total(r), r.id))
    free = [recipe for recipe in ranked if recipe.id not in bad]
    chosen: list[MixRecipe] = []
    why: dict[str, str] = {}

    def take(options: Iterable[MixRecipe], reason: str) -> None:
        known = {recipe.id for recipe in chosen}
        found = next((recipe for recipe in options if recipe.id not in known), None)
        if found and len(chosen) < KEEP:
            chosen.append(found)
            why[found.id] = reason

    def new_moves() -> list[MixRecipe]:
        used = {recipe.transition for recipe in chosen}
        return [recipe for recipe in free if recipe.transition not in used]

    calm = [recipe for recipe in free if recipe.tier == "clean"]
    take(calm, "the best calm move")
    take((r for r in free if r.tier != "clean"), "the best trick")
    take((r for r in new_moves() if r.tier == "clean"), "a second calm move")
    while len(chosen) < KEEP and new_moves():
        take(new_moves(), "another move")
    while len(chosen) < min(KEEP, len(free)):
        take(free, "the same move elsewhere, nothing else passed")
    chosen.sort(key=lambda r: (-total(r), r.id))

    def rated(recipe: MixRecipe, text: str) -> str:
        like = likes.get(recipe.transition, 0.0)
        return f"{text}{f' (ratings {like:+.2f})' if like else ''}. {recipe.reason}"

    behind = "Dropped: behind " + ", ".join(sorted({recipe.transition for recipe in chosen}))
    kept = [
        r.model_copy(update={"score": total(r), "reason": rated(r, f"Kept: {why[r.id]}")}) for r in chosen
    ]
    dropped = {
        r.id: rated(r, "Dropped: thumbs down" if r.id in bad else behind) for r in ranked if r.id not in why
    }
    return kept, dropped
