"""The live question: is there a ready mix for this pair? Answered from memory."""

from __future__ import annotations

import logging
import math
import os
import threading
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import BaseModel, ConfigDict, PositiveFloat, PositiveInt

from dj.config import Config, load_config
from dj.contracts import MixRecipe
from dj.engine import points
from dj.engine.tracks import FolderTracks, cached_analysis
from dj.engine.transitions import REGISTRY
from dj.files import os_path
from dj.mixplan import store, versions
from dj.mixplan.checks import NAMES
from dj.mixplan.recipe import REPEAT_FIELDS, clips_current, recipe_id
from dj.mixplan.spots import moves

log = logging.getLogger("dj.mixplan")

LOOK_BACK = 9  # changes. With this one that makes ten
MOST = 2  # times a move may have played in those, while something else fits


class Mix(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    out_s: float
    out_beat: float
    out_bpm: PositiveFloat
    in_s: float
    in_beat: float
    in_bpm: PositiveFloat
    planned_in_s: float
    bars: PositiveInt
    fold: PositiveFloat
    seed: int
    synced: bool
    exit_beat: float
    carry: int
    voice_beat: float
    gain_from: PositiveFloat
    gain_to: PositiveFloat
    stems_from: list[str]
    stems_to: list[str]
    leaves_s: float
    entry_s: float


class Settings(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    mix: Mix
    move: dict[str, Any]
    clips: list[dict[str, Any]]


def _validate(
    r: MixRecipe, pair: tuple[str, str], song: Callable[[str, str], dict[str, str]],
    phrases: dict[str, set[float]], bank: Path, index: str,
) -> None:
    name = r.transition
    if (r.from_id, r.to_id) != pair or name not in moves() or r.tier != REGISTRY[name].tier:
        raise ValueError("wrong pair or unavailable transition")
    if len(r.checks) != len(NAMES) or {c.name for c in r.checks} != set(NAMES) or any(
        not c.ok or c.value is None or not math.isfinite(c.value) for c in r.checks
    ):
        raise ValueError("incomplete or failed checks")
    a, b = pair
    expected = versions.recipe_versions(
        name, song(a, r.versions.get("decoder_from", "")), song(b, r.versions.get("decoder_to", "")),
        index if name in versions.USES_BANK else None,
    )  # fmt: skip
    if r.versions != expected:
        raise ValueError("stale versions")
    settings = Settings.model_validate(r.settings)
    mix = settings.mix
    if (mix.out_s, mix.in_s, mix.planned_in_s, mix.seed, mix.bars) != (
        r.out_at_s, r.in_at_s, r.in_at_s, r.seed, r.bars
    ) or mix.out_s not in phrases[a] or mix.in_s not in phrases[b]:
        raise ValueError("inconsistent cues or settings")
    if not r.audio_hash or len(r.audio_hash) != 32 or r.id != recipe_id(a, b, name, r.settings, r.audio_hash):
        raise ValueError("settings or audio hash changed")
    if getattr(REGISTRY[name], "replay", None):
        if name == "beat_repeat" and not REPEAT_FIELDS <= settings.move.keys():
            raise ValueError("obsolete beat repeat settings")
        if settings.move.get("move") != name or not {
            "src", "land", "feel_ms", "mute_from", "nudge_ms"
        } <= settings.move.keys():
            raise ValueError("missing move settings")
        source = mix.in_s + settings.move["src"] * 60 / mix.in_bpm
        if not any(abs(source - at) < 1e-8 for at in phrases[b]):
            raise ValueError("invalid source phrase")
    elif settings.move:
        raise ValueError("unexpected move settings")
    if settings.move.get("bridge") is not None or (settings.clips and name not in versions.USES_BANK):
        raise ValueError("unexpected bridge")
    if r.clips != [c["id"] for c in settings.clips] or not clips_current(settings.clips, bank):
        raise ValueError("effects changed")


@dataclass(frozen=True, slots=True)
class Entry:
    """A recipe as the snapshot holds it: what choosing needs, and the rest as text.

    Ten thousand parsed recipes are a quarter of a million small objects, and each full garbage collection
    has to walk them all while every other thread waits.
    """

    id: str
    transition: str
    tier: str
    score: float
    leaves_s: float
    text: bytes

    @classmethod
    def of(cls, recipe: MixRecipe, text: bytes = b"") -> Entry:
        return cls(recipe.id, recipe.transition, recipe.tier, recipe.score,
                   recipe.settings["mix"]["leaves_s"], text)  # fmt: skip

    def recipe(self) -> MixRecipe:
        return MixRecipe.model_validate_json(self.text)


class Book:
    """Build away from playback. Readers see either the previous snapshot or the complete new one."""

    def __init__(self, config: Config, hashes: versions.Hashes | None = None) -> None:
        self.config = config
        self.hashes: versions.Hashes = {} if hashes is None else hashes
        self.locked: list[str] = []  # what the last refresh couldn't read just then. Worth another try
        self._pairs: dict[tuple[str, str], tuple[Entry, ...]] = {}

    def warm(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        songs, phrases = {}, {}
        locked: list[str] = []
        bank = self.config.fxbank_dir
        index = versions.bank_version(bank)
        shelf = FolderTracks(self.config.library)
        for track in shelf.tracks():
            tid = track.id
            try:
                version = versions.song_versions(self.config, tid, Path(track.path), self.hashes, True)
                analysis = cached_analysis(self.config, tid)
            except OSError as error:  # locked or on a drive that went away: only this song is left out
                locked.append(tid)
                log.warning("Leaving out %s (%s)", tid, type(error).__name__)
                continue
            if version and analysis:
                songs[tid] = version
                phrases[tid] = set(points.phrase_starts(analysis))

        if shelf.skipped:
            locked.append("the library")

        @cache
        def decoded(tid: str, decoder: str) -> dict[str, str] | None:
            try:
                return versions.decoded(songs[tid], decoder)
            except (KeyError, OSError, ValueError):
                return None  # asked once per song and refresh: a hanging ffmpeg costs seconds

        def song(tid: str, decoder: str) -> dict[str, str]:
            found = decoded(tid, decoder)
            if found is None:
                raise ValueError(f"{tid} is missing or can't be read")
            return found

        ready: dict[tuple[str, str], tuple[Entry, ...]] = {}
        for pair, recipe in store.kept_recipes(self.config, locked):
            try:
                _validate(recipe, pair, song, phrases, bank, index)
            except Exception as error:
                if isinstance(error, OSError) and not isinstance(error, FileNotFoundError):
                    locked.append(recipe.id)
                log.warning("Skipping recipe %r (%s)", recipe.id, str(error).partition("\n")[0])
            else:
                ready[pair] = *ready.get(pair, ()), Entry.of(recipe, recipe.model_dump_json().encode())
        self._pairs, self.locked = ready, locked

    def current(self, from_id: str, to_id: str) -> list[MixRecipe]:
        return [entry.recipe() for entry in self._pairs.get((from_id, to_id), ())]

    def playable(self, from_id: str, to_id: str) -> list[Entry]:
        """Only the moves that are switched on right now."""
        return [
            entry for entry in self._pairs.get((from_id, to_id), ())
            if entry.transition in REGISTRY and getattr(REGISTRY[entry.transition], "enabled", True)
        ]


def _ranked(
    entries: Sequence[Entry], chaos: int, recent: Sequence[str], after_s: float, down: Collection[str]
) -> list[Entry]:
    """Best first. A move that has had its turns is left out while another one fits."""
    options = [
        entry for entry in entries
        if (chaos > 0 or entry.tier == "clean") and entry.id not in down and entry.leaves_s >= after_s
    ]
    if not options:
        return []
    often = Counter(recent[-LOOK_BACK:])
    # When every move has had its turns, the one heard least comes round first.
    least = max(MOST - 1, min(often[entry.transition] for entry in options))

    def worth(entry: Entry) -> tuple[bool, float, str]:
        score = entry.score - 0.1 * often[entry.transition]
        if recent and recent[-1] == entry.transition:
            score -= 0.2
        return chaos > 0 and entry.tier != "clean", score, entry.id

    return sorted((e for e in options if often[e.transition] <= least), key=worth, reverse=True)


def choose(
    recipes: Sequence[MixRecipe], chaos: int, recent: Sequence[str], after_s: float = 0.0,
    down: Collection[str] = (),
) -> MixRecipe | None:  # fmt: skip
    """The best of a pair's recipes for this moment. The arguments are best_recipe's."""
    ranked = _ranked([Entry.of(recipe) for recipe in recipes], chaos, recent, after_s, down)
    return next((recipe for recipe in recipes if recipe.id == ranked[0].id), None) if ranked else None


_book: Book | None = None
_writers = threading.Lock()
_asking = threading.Lock()  # guards the two counts, never held while building
_asked = 0  # refreshes asked for so far
_covered = 0  # of those, how many the last finished build came after
_complete = False  # did that build work, with nothing left out? Only used while holding _writers
_hashes: versions.Hashes = {}  # from one refresh to the next. Only used while holding _writers


def stamp(config: Config) -> tuple[object, ...]:
    """Changes when plans or the effects bank do. Empty while nothing is planned. Reads no file."""
    try:
        with os.scandir(os_path(store.folder(config) / "pairs")) as files:
            plans = sorted((f.name, f.stat().st_mtime_ns) for f in files if f.name.endswith(".json"))
    except FileNotFoundError:
        return ()
    try:
        bank = os.stat(os_path(config.fxbank_dir / "index.json")).st_mtime_ns
    except FileNotFoundError:
        bank = 0
    return (hash(tuple(plans)), bank) if plans else ()


def refresh(config: Config | None = None) -> bool:
    """Called by the background library or planning worker after a change. config: if not what .env says.

    Returns once a snapshot that was begun after this call is in place. Calls that wait for the same build
    share the next one. When building fails, the previous snapshot stays: replay checks the sound anyway.
    False: that happened, or something was locked and left out, so it is worth trying again.
    """
    global _asked, _book, _complete, _covered
    with _asking:
        _asked += 1
        mine = _asked
    with _writers:
        if _covered >= mine:
            return _complete
        with _asking:
            upto = _asked
        try:
            fresh = Book(config or load_config(), _hashes)
            fresh.refresh()
        except Exception:
            log.exception("Cannot refresh planned mixes, keeping the last ones")
            _complete = False
        else:
            _book, _complete = fresh, not fresh.locked
        _covered = upto
        return _complete


def warm(config: Config | None = None) -> bool:
    """Build the first snapshot on a background thread at startup."""
    return refresh(config)


def best_recipe(
    from_id: str, to_id: str, chaos: int, recent: Sequence[str], *, after_s: float = 0.0,
    down: Collection[str] = (),
) -> MixRecipe | None:  # fmt: skip
    """The best ready mix from one song into the next, or None. Never renders and never waits.

    chaos: 0 gives calm mixes only. Above 0 a trick comes first when there is one, so pass the level only
    when the chaos dial has said this change goes wild, and 0 when it hasn't.
    recent: names of the moves played so far, newest last. A move played twice in the last nine changes
    waits while another one fits.
    after_s: where in the old song there is still time to act. Mixes that begin before it are left out.
    down: ids of recipes with a thumbs down.
    """
    book = _book
    if book is None:
        return None
    try:
        ranked = _ranked(book.playable(from_id, to_id), chaos, recent, after_s, down)
        return ranked[0].recipe() if ranked else None
    except Exception:
        return None


class Candidates(NamedTuple):
    calm: MixRecipe | None  # the backup, to line up first
    tricks: list[MixRecipe]  # best first


def candidates(
    from_id: str, to_id: str, recent: Sequence[str], *, after_s: float = 0.0, down: Collection[str] = (),
    failed: Collection[str] = (),
) -> Candidates:  # fmt: skip
    """The ready mixes for a pair, for an engine that lines up a calm one and then looks for a trick.

    The other arguments are best_recipe's. A trick that has had its turns is left out while another trick or
    the calm mix fits, so the tricks are what best_recipe would give one after another with chaos on.
    failed: ids of recipes that couldn't be replayed. Ask again with a longer list for the next calm one.
    Answers from memory and never raises. Nothing ready is Candidates(None, []).
    """
    book = _book
    if book is None:
        return Candidates(None, [])
    try:
        entries = [e for e in book.playable(from_id, to_id) if e.id not in failed]
        calm = _ranked(entries, 0, recent, after_s, down)
        tricks = [e for e in _ranked(entries, 1, recent, after_s, down) if e.tier != "clean"]
        return Candidates(calm[0].recipe() if calm else None, [e.recipe() for e in tricks])
    except Exception:
        return Candidates(None, [])
