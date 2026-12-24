"""Thumbs and favourites (job N): what was liked, what is never played again, and the saved mixes.

"The same mix": the same two songs and move, leaving the old song, coming into the new one, dropping and
landing within SAME_S of the same places, and about as long in seconds. Ids and audio hashes change on
a replan or a code change, and bar counts and tempos on a half or double tempo re-analysis; these don't. A
grid nudge moves them by much less, phrases are eight bars apart.

SQLite and rendering: call from a server, control or worker thread, never the audio or render thread.
"""

from __future__ import annotations

import io
import json
import logging
import math
import sqlite3
import uuid
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dj.brain.db import connect, utc_now
from dj.config import Config
from dj.contracts import Favourite, MixRecipe, Track

if TYPE_CHECKING:  # the engine is only loaded when a mix is rebuilt or compared
    from dj.engine.mixdown import Rendered
    from dj.engine.planner import Choice
    from dj.engine.tracks import Song, StemStore
    from dj.engine.transitions import TransitionContext
    from dj.mixplan import Rating, Replayed

log = logging.getLogger("dj.ratings")

SAME_S = 2.5  # about a bar, and fixed: a re-analysed tempo must not change what matches
FAVOURITE_BONUS = 0.15  # of the set builder's score, whose weights add up to 1
PREVIEW_S = 8.0  # of each song around a favourite being listened to
BLOCKED_MESSAGE = "You gave this mix a thumbs down, so it won't play."
CHANGED_MESSAGE = "This mix no longer sounds the same, so it won't play."
BUSY_MESSAGE = "A file for this mix couldn't be read just now. Try again."

# Own tables beside job C's, created when missing, so nothing already in the database is touched.
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS ratings(
        id INTEGER PRIMARY KEY, at TEXT NOT NULL, mix_key TEXT NOT NULL, spot TEXT NOT NULL,
        up INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS favourites(
        id TEXT PRIMARY KEY, mix_key TEXT NOT NULL, name TEXT NOT NULL, recipe TEXT NOT NULL,
        files TEXT NOT NULL, created_at TEXT NOT NULL, broken TEXT)""",
)


@dataclass(frozen=True)
class Spot:
    """What makes two mixes the same one to a listener. Times are seconds in each song's file."""

    from_id: str
    to_id: str
    transition: str
    bars: int
    out_s: float
    in_s: float
    drop_s: float  # where in the new song the move drops
    land_s: float  # where in the old song it lands
    bar_s: float

    def same(self, other: Spot) -> bool:
        pair = (self.from_id, self.to_id, self.transition)
        if pair != (other.from_id, other.to_id, other.transition):
            return False
        return all(
            abs(a - b) <= SAME_S
            for a, b in (
                (self.out_s, other.out_s), (self.in_s, other.in_s),
                (self.drop_s, other.drop_s), (self.land_s, other.land_s),
                (self.bars * self.bar_s, other.bars * other.bar_s),
            )
        )  # fmt: skip


def spot_of(
    from_id: str, to_id: str, transition: str, bars: int, out_s: float, out_bpm: float, in_s: float,
    in_bpm: float, move: dict[str, Any],
) -> Spot:  # fmt: skip
    return Spot(
        from_id, to_id, transition, bars, out_s, in_s,
        drop_s=in_s + float(move.get("src", 0.0)) * 60 / in_bpm,
        land_s=out_s + float(move.get("land", 0.0)) * 60 / out_bpm,
        bar_s=4 * 60 / out_bpm,
    )  # fmt: skip


def recipe_spot(recipe: MixRecipe) -> Spot:
    mix = recipe.settings["mix"]
    return spot_of(
        recipe.from_id, recipe.to_id, recipe.transition, recipe.bars, mix["out_s"], mix["out_bpm"],
        mix["in_s"], mix["in_bpm"], recipe.settings["move"],
    )  # fmt: skip


def context_spot(transition: str, ctx: TransitionContext) -> Spot:
    """For a mix that has no recipe: one the engine planned itself."""
    from dj.engine.transitions import REGISTRY

    decide = getattr(REGISTRY[transition], "settings", None)
    return spot_of(
        ctx.out.track_id, ctx.in_.track_id, transition, ctx.bars, ctx.out.cue_s, ctx.out.bpm,
        ctx.in_.cue_s, ctx.in_.bpm, decide(ctx) if decide else {},
    )  # fmt: skip


@dataclass(frozen=True)
class LiveMix:
    """What the engine hands over for a mix it has put on the timeline. Holds no audio.

    ctx is the one that was rendered: drum lock applied, and the carry the rules asked for.
    """

    transition: str
    ctx: TransitionContext
    synced: bool
    reason: str
    planned_in_s: float  # the incoming cue before the drums were lined up
    old: Track
    new: Track
    audio_hash: str
    recipe: MixRecipe | None = None  # when the mix was played from one

    @classmethod
    def of(
        cls, choice: Choice, planned_in_s: float, old: Song, new: Song, made: Rendered,
        recipe: MixRecipe | None = None,
    ) -> LiveMix:  # fmt: skip
        from dj.mixplan.recipe import audio_hash

        sound = (recipe.audio_hash if recipe else None) or audio_hash(made)
        return cls(
            choice.name, choice.ctx, choice.synced, choice.reason, planned_in_s, old.track, new.track,
            sound, recipe,
        )  # fmt: skip

    def spot(self) -> Spot:
        return recipe_spot(self.recipe) if self.recipe else context_spot(self.transition, self.ctx)


@contextmanager
def _db(path: Path) -> Iterator[sqlite3.Connection]:
    with connect(path) as db:
        for statement in SCHEMA:
            db.execute(statement)
        yield db


@dataclass(frozen=True)
class _Thumb:
    key: str
    spot: Spot
    up: bool
    order: int


class Thumbs:
    """One read of the database: what the ratings say now."""

    def __init__(self, thumbs: list[_Thumb], favourites: list[tuple[Favourite, str]]) -> None:
        self._thumbs = thumbs  # oldest first
        self._favourites = favourites

    @classmethod
    def load(cls, db_path: Path) -> Thumbs:
        """A row that can't be read is skipped and left where it is."""
        if not db_path.is_file():
            return cls([], [])
        with _db(db_path) as db:
            thumbs = [
                _Thumb(row["mix_key"], spot, bool(row["up"]), row["id"])
                for row in db.execute("SELECT * FROM ratings ORDER BY id")
                if (spot := _read_spot(row))
            ]
            favourites = [
                (kept[0], row["mix_key"])
                for row in db.execute("SELECT * FROM favourites ORDER BY created_at DESC, rowid DESC")
                if (kept := _read_favourite(row))
            ]
        return cls(thumbs, favourites)

    @classmethod
    def load_or(cls, db_path: Path, last: Thumbs) -> Thumbs:
        """For whoever must carry on: `last`, the thumbs read before, when they can't be read now."""
        try:
            return cls.load(db_path)
        except Exception:
            log.exception("Reading the ratings")
            return last

    def rating_of(self, spot: Spot) -> bool | None:
        """The newest thumb on any mix that is the same as this one."""
        return next((t.up for t in reversed(self._thumbs) if t.spot.same(spot)), None)

    def blocks_spot(self, spot: Spot) -> bool:
        return self.rating_of(spot) is False

    def blocks(self, recipe: MixRecipe) -> bool:
        return self.blocks_spot(recipe_spot(recipe))

    def blocks_context(self, transition: str, ctx: TransitionContext) -> bool:
        # Working out a move's settings costs a little, so only near a thumbs down.
        pair = ctx.out.track_id, ctx.in_.track_id, transition
        near = any(
            not t.up and (t.spot.from_id, t.spot.to_id, t.spot.transition) == pair
            and abs(t.spot.out_s - ctx.out.cue_s) <= SAME_S
            for t in self._thumbs
        )  # fmt: skip
        return near and self.blocks_spot(context_spot(transition, ctx))

    def ratings(self) -> list[Rating]:
        """For mixplan, oldest first. `recipe_id` here names the mix, so each mix counts once."""
        from dj.mixplan import Rating

        latest = {t.key: t for t in self._thumbs}  # oldest first, so the newest of a mix wins
        return [
            Rating(t.key, t.spot.transition, t.up) for t in sorted(latest.values(), key=lambda t: t.order)
        ]

    def likes(self) -> dict[str, float]:
        """move -> a small push up or down, from mixplan's own scoring rule."""
        from dj.mixplan.score import liking

        return liking(self.ratings())

    def nudged(self, move: str, fit: float) -> float:
        """A wild move's fit after the thumbs. 0 means no fit and stays that way; a fit never becomes 0."""
        return 0.0 if fit <= 0 else max(0.01, min(1.0, fit + self.likes().get(move, 0.0)))

    def usable(self) -> list[Favourite]:
        """Favourites that are not flagged and not thumbed down, newest first."""
        return [
            found for found, _ in self._favourites
            if not found.problem and not self.blocks(found.recipe)
        ]  # fmt: skip

    def favourite_pairs(self) -> frozenset[tuple[str, str]]:
        return frozenset((f.recipe.from_id, f.recipe.to_id) for f in self.usable())


def favourite_bonus(from_id: str | None, to_id: str, pairs: Collection[tuple[str, str]]) -> float:
    """What the set builder adds to a candidate. It only ranks songs that are allowed to play."""
    return FAVOURITE_BONUS if from_id and (from_id, to_id) in pairs else 0.0


def allowed_recipe(ask: Callable[[frozenset[str]], MixRecipe | None], thumbs: Thumbs) -> MixRecipe | None:
    """`ask(down)` is best_recipe with everything else filled in. Also turns down a thumbed-down mix that a
    replan has given a new id."""
    down: set[str] = set()
    while (found := ask(frozenset(down))) is not None and thumbs.blocks(found):
        if found.id in down:
            return None
        down.add(found.id)
    return found


# --- ratings ------------------------------------------------------------------------------------


def _read_spot(row: sqlite3.Row) -> Spot | None:
    try:
        spot = Spot(**json.loads(row["spot"]))
        numbers = spot.bars, spot.out_s, spot.in_s, spot.drop_s, spot.land_s, spot.bar_s
        if not all(math.isfinite(value) for value in numbers):
            raise ValueError("not a time")
    except Exception:
        log.exception("Skipping an unreadable rating")
        return None
    return spot


def _rate(db: sqlite3.Connection, spot: Spot, up: bool) -> tuple[int, str]:
    def keys() -> Iterator[str]:
        for row in db.execute("SELECT mix_key, spot FROM ratings ORDER BY id DESC"):
            if (other := _read_spot(row)) and other.same(spot):
                yield row["mix_key"]
        # A renamed favourite outlives its thumb, and is still this mix.
        for row in db.execute("SELECT * FROM favourites ORDER BY created_at DESC, rowid DESC"):
            if (kept := _read_favourite(row)) and recipe_spot(kept[0].recipe).same(spot):
                yield row["mix_key"]

    key = next(keys(), None) or uuid.uuid4().hex[:16]
    row_id = db.execute(
        "INSERT INTO ratings(at, mix_key, spot, up) VALUES (?, ?, ?, ?)",
        (utc_now(), key, json.dumps(asdict(spot)), int(up)),
    ).lastrowid
    assert row_id is not None
    return row_id, key


def _take_back(db: sqlite3.Connection, row: int, favourite_id: str | None, name: str | None) -> bool:
    """True when the favourite stays because it was renamed (its name is no longer `name`)."""
    db.execute("DELETE FROM ratings WHERE id = ?", (row,))
    if not favourite_id:
        return False
    if name is None:
        db.execute("DELETE FROM favourites WHERE id = ?", (favourite_id,))
        return False
    db.execute("DELETE FROM favourites WHERE id = ? AND name = ?", (favourite_id, name))
    return db.execute("SELECT 1 FROM favourites WHERE id = ?", (favourite_id,)).fetchone() is not None


def rate(db_path: Path, spot: Spot, up: bool) -> tuple[int, str]:
    """(row, mix key). The row is what undo() takes back."""
    with _db(db_path) as db:
        return _rate(db, spot, up)


def undo(db_path: Path, row: int, favourite_id: str | None = None) -> None:
    """Take one rating back, with the favourite it made. The rating before it counts again."""
    with _db(db_path) as db:
        _take_back(db, row, favourite_id, None)


@dataclass(frozen=True)
class Change:
    row: int | None  # the new rating
    favourite: str | None  # where it was saved
    new: bool  # the favourite was made just now
    kept: bool  # the old thumb's favourite stayed, because it was renamed


def change_thumb(
    config: Config, old: Track, new: Track, spot: Spot, up: bool | None, old_row: int | None = None,
    old_favourite: str | None = None, recipe: MixRecipe | None = None,
) -> Change:  # fmt: skip
    """Replace the thumb `old_row` (and the favourite it made, unless renamed) with `up`, or with nothing
    when `up` is None. `recipe` is saved as a favourite. One transaction: all of it happens, or none."""
    files = _recipe_files(config, recipe, old, new) if recipe else None
    row = favourite_id = None
    made = kept = False
    with _db(config.db_path) as db:
        key = ""
        if up is not None:  # before the old one goes, so a change of mind stays the same mix
            row, key = _rate(db, spot, up)
        if old_row is not None:
            kept = _take_back(db, old_row, old_favourite, _default_name(old, new))
        if recipe and files:
            favourite_id, made = _save(db, recipe, key, files, _default_name(old, new))
    return Change(row, favourite_id, made, kept)


# --- what a favourite was made from --------------------------------------------------------------

_hashes: dict[Path, tuple[tuple[int, ...], str]] = {}


def _content(path: Path) -> str:
    from dj.mixplan import versions

    try:
        stamp = versions._stamp(path)  # also sees a rewrite that keeps size and date
        found = _hashes.get(path)
        if found is None or found[0] != stamp:
            found = _hashes[path] = stamp, versions.content(path)
    except OSError:
        return ""
    return found[1]


def song_files(config: Config, track: Track, stems: list[str]) -> dict[str, str]:
    """The song's file, beat grid, level and the stems this mix uses. "" for what is missing."""
    from dj.analysis.voices import generation
    from dj.engine.tracks import cached_analysis

    analysis = cached_analysis(config, track.id)
    grid = level = ""
    if analysis:
        grid = json.dumps([analysis.beats, analysis.downbeats, analysis.phrases])
        level = repr(analysis.gain_db_to_target)
    folder = generation(track.id, config) / "stems"
    return {
        "audio": _content(Path(track.path)),
        "grid": grid,
        "level": level,
        "stems": " ".join(_content(folder / f"{name}.flac") for name in stems),
    }


def _stems_used(recipe: MixRecipe) -> tuple[list[str], list[str]]:
    mix = recipe.settings["mix"]
    return mix["stems_from"], mix["stems_to"]


def _recipe_files(config: Config, recipe: MixRecipe, old: Track, new: Track) -> dict[str, Any]:
    stems_from, stems_to = _stems_used(recipe)
    return {
        "from": song_files(config, old, stems_from) | {"title": old.title},
        "to": song_files(config, new, stems_to) | {"title": new.title},
    }


def _changed(config: Config, recipe: MixRecipe, files: dict[str, Any], track_of: TrackOf) -> str | None:
    """A plain sentence about the first thing that is no longer as it was."""
    ids = recipe.from_id, recipe.to_id
    for side, tid, stems in zip(("from", "to"), ids, _stems_used(recipe), strict=True):
        was = files[side]
        name = was["title"]
        track = track_of(tid)
        now = song_files(config, track, stems) if track else None
        if now is None or not now["audio"]:
            return f"{name} is missing from your music folder."
        if now["audio"] != was["audio"]:
            return f"The file for {name} has changed."
        if now["grid"] != was["grid"]:
            return f"The beat grid of {name} has changed."
        if now["level"] != was["level"]:
            return f"The measured level of {name} has changed."
        if now["stems"] != was["stems"]:
            return f"The stems of {name} have changed."
    return None


TrackOf = Callable[[str], Track | None]


def library_tracks(config: Config) -> TrackOf:
    from dj.brain.library import Library

    return Library(config.db_path).track


# --- favourites ----------------------------------------------------------------------------------


def _favourite(row: sqlite3.Row) -> Favourite:
    return Favourite(
        id=row["id"], name=row["name"], recipe=MixRecipe.model_validate_json(row["recipe"]),
        created_at=row["created_at"], problem=row["broken"],
    )  # fmt: skip


def _read_favourite(row: sqlite3.Row) -> tuple[Favourite, dict[str, Any]] | None:
    """(favourite, what it was made from), or None for a row that can't be read. It stays in the database."""
    try:
        kept = _favourite(row)
        files = json.loads(row["files"])
        for side in ("from", "to"):
            _ = [files[side][part] for part in ("title", "audio", "grid", "level", "stems")]
        recipe_spot(kept.recipe)
        _stems_used(kept.recipe)
        float(kept.recipe.settings["mix"]["leaves_s"])
    except Exception:
        log.exception("Skipping an unreadable favourite, %s", row["id"])
        return None
    return kept, files


def _default_name(old: Track, new: Track) -> str:
    return f"{old.title} into {new.title}"


def _save(
    db: sqlite3.Connection, recipe: MixRecipe, key: str, files: dict[str, Any], name: str
) -> tuple[str, bool]:
    for row in db.execute("SELECT * FROM favourites WHERE mix_key = ?", (key,)):
        if not (found := _read_favourite(row)):
            continue
        kept, were = found
        if kept.recipe.audio_hash == recipe.audio_hash and not row["broken"] and were == files:
            return str(row["id"]), False
    made = uuid.uuid4().hex[:16]
    db.execute(
        "INSERT INTO favourites(id, mix_key, name, recipe, files, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (made, key, name, recipe.model_dump_json(), json.dumps(files), utc_now()),
    )
    return made, True


def save_favourite(config: Config, recipe: MixRecipe, key: str, old: Track, new: Track) -> tuple[str, bool]:
    """(id, whether it is new). One that is saved already and still plays is kept as it is. A flagged or
    different-sounding one is left alone too, and the new sound is saved beside it."""
    files = _recipe_files(config, recipe, old, new)
    with _db(config.db_path) as db:
        return _save(db, recipe, key, files, _default_name(old, new))


def favourites(config: Config, track_of: TrackOf | None = None) -> list[Favourite]:
    """Newest first, with `problem` brought up to date. Reads files, so not for a thread in a hurry."""
    track_of = track_of or library_tracks(config)
    thumbs = Thumbs.load(config.db_path)
    with _db(config.db_path) as db:
        rows = db.execute("SELECT * FROM favourites ORDER BY created_at DESC, rowid DESC").fetchall()
    found = []
    for row in rows:
        if not (read := _read_favourite(row)):
            continue
        kept, files = read
        problem = _changed(config, kept.recipe, files, track_of) or row["broken"]
        if not problem and thumbs.blocks(kept.recipe):
            problem = BLOCKED_MESSAGE
        found.append(kept.model_copy(update={"problem": problem}))
    return found


def favourite(config: Config, favourite_id: str, track_of: TrackOf | None = None) -> Favourite:
    found = next((f for f in favourites(config, track_of) if f.id == favourite_id), None)
    if found is None:
        raise LookupError("That favourite is gone.")
    return found


def rename(db_path: Path, favourite_id: str, name: str) -> None:
    name = " ".join(name.split())[:120]
    if not name:
        raise ValueError("A favourite needs a name.")
    with _db(db_path) as db:
        if not db.execute("UPDATE favourites SET name = ? WHERE id = ?", (name, favourite_id)).rowcount:
            raise LookupError("That favourite is gone.")


def delete(db_path: Path, favourite_id: str) -> None:
    with _db(db_path) as db:
        if not db.execute("DELETE FROM favourites WHERE id = ?", (favourite_id,)).rowcount:
            raise LookupError("That favourite is gone.")


def _set_broken(db_path: Path, favourite_id: str, problem: str | None) -> None:
    with _db(db_path) as db:
        db.execute("UPDATE favourites SET broken = ? WHERE id = ?", (problem, favourite_id))


# --- rebuilding and replaying --------------------------------------------------------------------


def _load_songs(config: Config, old: Track, new: Track) -> tuple[Song, Song, StemStore]:
    """Both songs as the engine would load them after a restart."""
    from dj.engine.tracks import StemStore, cached_analysis, load_song

    songs = []
    for track in (old, new):
        analysis = cached_analysis(config, track.id)
        if analysis is None:
            raise LookupError(f"{track.title} has no analysis.")
        songs.append(load_song(track, analysis))
    stems = StemStore(config)
    stems.gains = {song.id: song.gain for song in songs}
    return songs[0], songs[1], stems


def rebuild(config: Config, mix: LiveMix) -> MixRecipe | None:
    """Recover a live mix only if it fits the current songs and renders the same samples."""
    from dj.analysis.voices import pin
    from dj.engine.planner import Choice
    from dj.mixplan import versions
    from dj.mixplan.recipe import DoesNotFit, _still_fits, audio_hash, render, settings_of, to_recipe

    if mix.recipe:
        return mix.recipe
    try:
        with pin(mix.old.id, mix.new.id, config=config):
            old, new, stems = _load_songs(config, mix.old, mix.new)
            choice = Choice(mix.transition, mix.ctx, mix.synced, mix.reason)
            settings = settings_of(choice, old, new, mix.planned_in_s, [])
            played = render(mix.transition, settings, old, new, stems)
            if audio_hash(played.made) != mix.audio_hash:
                log.warning("%s from %s can't be rebuilt", mix.transition, mix.old.id)
                return None
            recipe = to_recipe(choice, settings, played, {"move": versions.move_code(mix.transition)})
            _still_fits(recipe, old, new)
            return recipe
    except DoesNotFit:
        return None
    except Exception:
        log.exception("Rebuilding %s from %s", mix.transition, mix.old.id)
        return None


_reported: set[str] = set()  # favourites whose passing trouble has been logged


def _passing(error: Exception) -> bool:
    """replay() turns all errors into DoesNotFit. A locked file or busy machine says nothing of the mix."""
    return isinstance(error.__cause__, OSError | RuntimeError)


def replay_favourite(
    config: Config,
    old: Song,
    new: Song,
    stems: StemStore,
    after_s: float = 0.0,
    *,
    eligible: Callable[[MixRecipe], bool] | None = None,
) -> tuple[Favourite, Replayed] | None:
    """For the engine's control thread: this pair's newest favourite that still comes out the same and can
    still be reached. One that doesn't is flagged and left as it is. One that can't be tried just now is
    left unflagged for next time."""
    from dj.mixplan import DoesNotFit, replay

    for found in Thumbs.load(config.db_path).usable():
        recipe = found.recipe
        if (recipe.from_id, recipe.to_id) != (old.id, new.id):
            continue
        if eligible and not eligible(recipe):
            continue
        if recipe.settings["mix"]["leaves_s"] < after_s:
            continue
        try:
            played = replay(recipe, old, new, stems)
        except DoesNotFit as error:
            if not _passing(error):
                log.warning("Favourite %s: %s", found.id, error)
                _set_broken(config.db_path, found.id, CHANGED_MESSAGE)
            elif found.id not in _reported:
                _reported.add(found.id)
                log.warning("Favourite %s, will try again: %r", found.id, error.__cause__)
            continue
        _reported.discard(found.id)
        return found, played
    return None


def preview(config: Config, favourite_id: str, track_of: TrackOf | None = None) -> bytes:
    """A WAV of the favourite with a little of each song around it. ValueError says why it can't."""
    import numpy as np
    import soundfile as sf

    from dj.engine.dsp import SR
    from dj.mixplan import DoesNotFit, replay

    track_of = track_of or library_tracks(config)
    found = favourite(config, favourite_id, track_of)
    if found.problem and found.problem not in (BLOCKED_MESSAGE, CHANGED_MESSAGE):
        raise ValueError(found.problem)
    old_track, new_track = track_of(found.recipe.from_id), track_of(found.recipe.to_id)
    assert old_track and new_track  # else there would be a problem
    try:
        old, new, stems = _load_songs(config, old_track, new_track)
        made = replay(found.recipe, old, new, stems).made
    except DoesNotFit as error:
        log.warning("Favourite %s: %s (%r)", favourite_id, error, error.__cause__)
        if _passing(error):
            raise ValueError(BUSY_MESSAGE) from None
        _set_broken(config.db_path, favourite_id, CHANGED_MESSAGE)
        raise ValueError(CHANGED_MESSAGE) from None
    except (OSError, RuntimeError) as error:
        log.warning("Favourite %s: %s", favourite_id, error)
        raise ValueError(BUSY_MESSAGE) from None
    except LookupError as error:  # no analysis: not the favourite's fault, and not gone either
        raise ValueError(str(error)) from None
    _set_broken(config.db_path, favourite_id, None)
    around = round(PREVIEW_S * SR)
    audio = np.concatenate(
        [old.audio[max(0, made.a_from - around) : made.a_from], made.audio,
         new.audio[made.b_to : made.b_to + around]]
    )  # fmt: skip
    wav = io.BytesIO()
    sf.write(wav, np.clip(audio, -1, 1), SR, format="WAV", subtype="PCM_16")
    return wav.getvalue()
