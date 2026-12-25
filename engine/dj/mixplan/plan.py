"""Work out and render the best mixes for likely pairs, ahead of time and out of the way.

Every pair is one job and one file. Workers are processes of their own at idle priority; the one that plays
audio never runs any of this.
"""

from __future__ import annotations

import hashlib
import json
import logging
import multiprocessing
import os
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from multiprocessing.connection import wait
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Any

from dj.analysis.voices import pin
from dj.brain import music
from dj.brain.ratings import Thumbs
from dj.config import Config
from dj.contracts import Analysis, MixRecipe, Track
from dj.engine import points
from dj.engine.points import MIN_PLAY_S
from dj.engine.tracks import Song, StemStore, cached_analysis, load_song
from dj.engine.transitions.wild.rules import Facts
from dj.mixplan import store, versions
from dj.mixplan.checks import judge
from dj.mixplan.recipe import clips_current, render, settings_of, to_recipe
from dj.mixplan.score import Rating, keep, quality
from dj.mixplan.spots import exits, moves, spots
from dj.mixplan.store import PairPlan, Passed, Tried

log = logging.getLogger("dj.mixplan")

CLEAN_TRIES, WILD_TRIES = 10, 3  # renders per move
ENOUGH = 2  # mixes of one move that pass before it gets a rest
FULL_ENOUGH_DB = -4.0  # one that opens at least this full is enough by itself
LEAD_S = 5.0  # a mix touches the old song a few beats before its phrase start
MAX_RETRIES = 3
MAX_HIRES = 5  # new workers a run may start for ones that died
MAX_DEATHS = 2  # workers a pair may take with it before it is left for another day
SONGS_HELD = 3

Said = Callable[[str], None]
Pipe = Any  # a Connection, which goes by another name on Windows


@dataclass
class Shelf:
    """The songs of one process, a few of them in memory."""

    config: Config
    tracks: dict[str, Track]
    songs: dict[str, Song] = field(default_factory=dict)
    hashes: versions.Hashes = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.stems = StemStore(self.config)
        self.held: dict[str, dict[str, str]] = {}
        self.bank = self.config.fxbank_dir
        self.decoders: dict[str, tuple[str, str]] = {}  # id -> (audio hash, what reads it)

    def version(self, tid: str) -> dict[str, str] | None:
        return versions.song_versions(self.config, tid, Path(self.tracks[tid].path), self.hashes)

    def song(self, tid: str, expected: dict[str, str] | None = None) -> Song:
        current = expected or self.version(tid)
        if current is None:
            raise LookupError(f"{tid} is missing")
        if tid in self.songs and self.held[tid] == current:
            self.songs[tid] = self.songs.pop(tid)
            return self.songs[tid]
        self.stems.keep(*(other for other in self.songs if other != tid))
        analysis = cached_analysis(self.config, tid)
        if analysis is None:
            raise LookupError(f"{tid} has no analysis")
        song = load_song(self.tracks[tid], analysis)
        self.songs.pop(tid, None)
        while len(self.songs) >= SONGS_HELD:
            evicted = next(iter(self.songs))
            del self.songs[evicted], self.held[evicted]
        self.held[tid] = current
        self.songs[tid] = song
        self.stems.gains[tid] = song.gain
        return song

    def decoded(self, tid: str, files: dict[str, str]) -> dict[str, str]:
        """The song's versions with the decoder that really reads it. Tried once per file, not per pair."""
        known = self.decoders.get(tid)
        if known is None or known[0] != files["audio"]:
            known = files["audio"], versions.decoder(Path(self.tracks[tid].path))
            self.decoders[tid] = known
        return versions.decoded(files, known[1])

    def measured(self, tid: str) -> dict[str, str] | None:
        """This song's file hashes, once it has everything a recipe needs."""
        with pin(tid, config=self.config):
            return self._measured(tid)

    def _measured(self, tid: str) -> dict[str, str] | None:
        from dj.analysis import lyrics, stems
        from dj.analysis.stems import pitch_classes, stem_levels

        # The analysis readers cache by timestamp, which a replacement can preserve.
        if cached_analysis(self.config, tid) is None or lyrics.load(tid) is None:
            return None
        if not stem_levels(tid) or not pitch_classes(tid):  # written on first use
            return None
        current = self.version(tid)
        # Re-read only after capturing the version that will be published.
        lyrics._load.cache_clear()
        stems._read_levels.cache_clear()
        stems._read_chroma.cache_clear()
        return current


def keys_for(old: dict[str, str], new: dict[str, str], bank: str) -> dict[str, str]:
    """move -> hash of all its outcome depends on."""
    limits = (CLEAN_TRIES, WILD_TRIES, ENOUGH, FULL_ENOUGH_DB)
    choice = versions.code(*versions.CHOICE), versions.code("brain/music"), limits
    made = {}
    for name in moves():
        parts = versions.recipe_versions(name, old, new, bank if name in versions.USES_BANK else None), choice
        made[name] = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]
    return made


def try_move(name: str, key: str, old: Song, new: Song, shelf: Shelf, used: dict[str, str]) -> Tried:
    """Render this move in one spot after another until enough of them pass every check."""
    from dj.engine.transitions import REGISTRY

    stems = shelf.stems.names(old.id), shelf.stems.names(new.id)
    due = exits(old)[0]
    passed: list[Passed] = []
    failed: list[str] = []
    clips: list[dict[str, Any]] = []
    renders = 0
    for spot in spots(name, old, new, stems, shelf.bank):
        if isinstance(spot, str):
            if spot not in failed:
                failed.append(spot)
            continue
        settings = settings_of(spot.choice, old, new, spot.planned_in_s, spot.clips)
        out_s = settings["mix"]["out_s"]
        # Wild moves can choose another source phrase relative to the requested cue.
        entry = spot.choice.ctx.in_
        source = entry.cue_s + settings["move"].get("src", 0.0) * 60 / entry.bpm
        if not any(abs(source - at) < 1e-8 for at in points.phrase_starts(new.analysis)):
            failed.append("off_grid: source outside a phrase start")
            continue
        for clip in spot.clips:
            if clip not in clips:
                clips.append(clip)
        while True:
            played = render(name, settings, old, new, shelf.stems, shelf.bank)
            verdict = judge(name, played, old, new)
            renders += 1
            if verdict.carry <= settings["mix"]["carry"]:
                break
            settings["mix"]["carry"] = verdict.carry  # the new song rests there: old drums stay on
        if verdict.ok:
            recipe = to_recipe(spot.choice, settings, played, used)
            passed.append(Passed(
                recipe=recipe.model_copy(update={"checks": verdict.checks}), opening_db=verdict.opening_db,
                fit=spot.choice.fit, off_plan_s=round(abs(out_s - due), 1),
                # As it comes back from disk (tuples as lists), so a loaded plan equals the one just made.
                facts=json.loads(json.dumps(asdict(verdict.facts))) if verdict.facts else None,
            ))  # fmt: skip
            if len(passed) >= ENOUGH or verdict.opening_db >= FULL_ENOUGH_DB:
                break
        else:
            failed.append(f"out {out_s:.1f}s, in {settings['mix']['in_s']:.1f}s: {verdict.failed}")
        if renders >= (CLEAN_TRIES if REGISTRY[name].tier == "clean" else WILD_TRIES):
            break
    return Tried(move=name, key=key, passed=passed, failed=failed, clips=clips)


def scored(mix: Passed, soonest_s: float) -> MixRecipe:
    """soonest_s: before this the old song has hardly played, so the live engine would rarely ask for it."""
    score, why = quality(
        mix.recipe, mix.opening_db, mix.fit, mix.off_plan_s, Facts(**mix.facts) if mix.facts else None
    )  # fmt: skip
    if mix.recipe.settings["mix"]["leaves_s"] < soonest_s:
        score, why = round(max(0.0, score - 0.3), 3), f"{why}, leaves the old song very early"
    return mix.recipe.model_copy(update={"score": score, "reason": f"{why}. {mix.recipe.reason}"})


Files = dict[str, dict[str, str] | None]  # id -> Shelf.measured


def plan_pair(
    shelf: Shelf, from_id: str, to_id: str, ratings: Sequence[Rating] = (), files: Files | None = None
) -> tuple[PairPlan | None, int]:
    """(the pair's plan, moves worked out now). 0 means it was all there already. None: not measured yet.

    files: what was measured a moment ago. Before saving, both songs are looked at again either way.
    """
    with pin(from_id, to_id, config=shelf.config):
        return _plan_pair(shelf, from_id, to_id, ratings, files or {})


def _plan_pair(
    shelf: Shelf, from_id: str, to_id: str, ratings: Sequence[Rating], files: Files
) -> tuple[PairPlan | None, int]:
    begun = time.perf_counter()
    old, new = (files[tid] if tid in files else shelf.measured(tid) for tid in (from_id, to_id))
    if old is None or new is None:
        return None, 0
    bank = versions.bank_version(shelf.bank)
    before = store.load(shelf.config, from_id, to_id)
    known = {tried.move: tried for tried in before.tried} if before else {}
    left, right = shelf.decoded(from_id, old), shelf.decoded(to_id, new)
    keys = keys_for(left, right, bank)
    retries = {}
    tried, redone = [], 0
    for name, key in keys.items():
        retry = before.retries.get(name) if before else None
        if retry and retry.key == key and retry.errors > MAX_RETRIES:
            retries[name] = retry
            continue
        if name in known and known[name].key == key and clips_current(known[name].clips, shelf.bank):
            tried.append(known[name])
            continue
        redone += 1
        used = versions.recipe_versions(name, left, right, bank if name in versions.USES_BANK else None)
        a, b = shelf.song(from_id, old), shelf.song(to_id, new)
        shelf.stems.keep(from_id, to_id)
        try:
            tried.append(try_move(name, key, a, b, shelf, used))
        except (OSError, MemoryError):
            raise  # a lost drive or a full disk says nothing about the mix: try again next time
        except Exception:
            errors = retry.errors if retry and retry.key == key else 0
            retries[name] = store.Retry(key=key, errors=errors + 1)
            log.exception("%s from %s to %s, attempt %d", name, from_id, to_id, errors + 1)
    analysis = cached_analysis(shelf.config, from_id)
    soonest = music.mix_in_point(analysis) + MIN_PLAY_S - LEAD_S if analysis else 0.0
    thumbs = Thumbs.load(shelf.config.db_path)
    passed = [scored(mix, soonest) for one in tried for mix in one.passed]
    # A thumbs down also holds for the same mix under a new id.
    passed = [recipe for recipe in passed if not thumbs.blocks(recipe)]
    kept, dropped = keep(passed, [*ratings, *thumbs.ratings()])
    if before and not redone and before.kept == kept and before.dropped == dropped:
        return before, 0
    seconds = round(time.perf_counter() - begun, 1) if redone else before.seconds if before else 0.0
    made = PairPlan(
        from_id=from_id, to_id=to_id, seconds=seconds, kept=kept, dropped=dropped,
        tried=tried, retries=retries, decoders=(left["decoder"], right["decoder"]),
    )  # fmt: skip
    if bank != versions.bank_version(shelf.bank) or any(
        not clips_current(t.clips, shelf.bank) for t in tried
    ):
        raise RuntimeError("effects changed during planning")
    if shelf.version(from_id) != old or shelf.version(to_id) != new:
        shelf.songs.clear()
        shelf.held.clear()
        shelf.stems.keep()
        raise RuntimeError("a song was measured again while its mixes were being made")
    store.save(shelf.config, made)
    return made, redone


# --- processes ---


def step_aside() -> None:
    """Idle priority: the player, a game or the browser always goes first."""
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x40)
    else:
        os.nice(19)


def _work(
    pipe: Pipe, config: Config, tracks: dict[str, Track], ratings: Sequence[Rating], hashes: versions.Hashes
) -> None:
    """One worker. Takes pairs until told to stop, and never outlives the program that started it."""
    parent = multiprocessing.parent_process()
    if parent is not None:
        def watch() -> None:
            wait([parent.sentinel])
            os._exit(1)

        threading.Thread(target=watch, daemon=True).start()
    step_aside()
    shelf = Shelf(config, tracks, hashes=hashes)
    while True:
        try:
            pair = pipe.recv()
        except EOFError:
            return
        if pair is None:
            return
        try:
            plan, redone = plan_pair(shelf, pair[0], pair[1], ratings)
            pipe.send((pair, plan.seconds if plan else None, len(plan.kept) if plan else 0, redone, ""))
        except Exception as error:
            log.exception("Planning %s", pair)
            pipe.send((pair, None, 0, 0, f"{type(error).__name__}: {error}"))


@dataclass
class Report:
    pairs: int = 0  # asked for
    done: int = 0  # finished now
    ready: int = 0  # there already
    seconds: float = 0.0
    work_s: float = 0.0  # added up over the workers
    problems: list[str] = field(default_factory=list)

    @property
    def left(self) -> int:
        """Still without a plan of today: unreadable, failed, put aside, or no worker left to do them."""
        return self.pairs - self.done - self.ready


def is_current(shelf: Shelf, before: PairPlan, files: Files) -> bool:
    """Would every move of this plan come out the same today? Looks only, and renders nothing."""
    if any(
        mix.recipe.versions.get("mixplan") != versions.code(*versions.MIXPLAN)
        for trial in before.tried for mix in trial.passed
    ):
        return False
    old, new = files.get(before.from_id), files.get(before.to_id)
    if old is None or new is None:
        return False
    keys = {t.move: t.key for t in before.tried if clips_current(t.clips, shelf.bank)}
    keys.update({name: r.key for name, r in before.retries.items() if r.errors > MAX_RETRIES})
    try:
        left = versions.decoded(old, before.decoders[0])
        right = versions.decoded(new, before.decoders[1])
    except (OSError, ValueError):
        return False
    return keys == keys_for(left, right, versions.bank_version(shelf.bank))


def up_to_date(
    shelf: Shelf, pair: tuple[str, str], ratings: Sequence[Rating], files: Files | None = None
) -> bool:
    """Nothing to do for this pair, or only its choice of three to settle again, which happens here."""
    before = store.load(shelf.config, *pair)
    if before is None:
        return False
    if files is None:
        files = measure(shelf, pair)
    if not is_current(shelf, before, files):
        return False
    # The same files as then, so what read them then reads them now.
    for tid, decoder in zip(pair, before.decoders, strict=True):
        found = files[tid]
        assert found is not None
        shelf.decoders[tid] = found["audio"], decoder
    plan_pair(shelf, pair[0], pair[1], ratings, files)
    return True


def measure(shelf: Shelf, tids: Iterable[str]) -> Files:
    """Every song once. None for one that is locked, gone or not measured yet."""
    found: Files = {}
    for tid in tids:
        if tid not in found:
            try:
                found[tid] = shelf.measured(tid) if tid in shelf.tracks else None
            except (OSError, RuntimeError):  # soundfile's own error for a file it can't open is the second
                found[tid] = None
    return found


def current_plans(config: Config, tracks: Iterable[Track], plans: Sequence[PairPlan]) -> list[PairPlan]:
    """Without the ones whose songs, stems, effects or code have changed since."""
    shelf = Shelf(config, {track.id: track for track in tracks})
    files = measure(shelf, (tid for plan in plans for tid in (plan.from_id, plan.to_id)))
    return [plan for plan in plans if is_current(shelf, plan, files)]


def run(
    config: Config, tracks: Iterable[Track], pairs: Sequence[tuple[str, str]], *, workers: int = 2,
    ratings: Sequence[Rating] = (), say: Said = print,
) -> Report:  # fmt: skip
    """Plan these pairs in this order. Stop it at any moment; the next run carries on."""
    from dj.analysis.cache import track_lock

    begun = time.perf_counter()
    shelf = Shelf(config, {track.id: track for track in tracks})
    report = Report(pairs=len(pairs))
    root = store.folder(config)
    with track_lock(root, timeout=0.0):  # one planner at a time
        store.sweep(config)
        # Every song is hashed once here, and the workers start with what this found.
        files = measure(shelf, (tid for pair in pairs for tid in pair))
        left = []
        for pair in pairs:
            if any(files[tid] is None for tid in pair):
                report.problems.append(f"{pair}: unreadable or not measured yet")
                say(report.problems[-1])
            elif up_to_date(shelf, pair, ratings, files):
                report.ready += 1
            else:
                left.append(pair)
        if left:
            say(f"{report.ready} of {len(pairs)} pairs are ready, {len(left)} to do.")
            _share_out(shelf, left, max(1, workers), ratings, report, say)
    report.seconds = time.perf_counter() - begun
    return report


def _share_out(
    shelf: Shelf, left: list[tuple[str, str]], workers: int, ratings: Sequence[Rating], report: Report,
    say: Said,
) -> None:  # fmt: skip
    # Pairs with the same first song stay with one worker, which then has it in memory.
    context = multiprocessing.get_context("spawn")
    todo = list(reversed(left))
    crew: dict[Pipe, BaseProcess] = {}
    busy: dict[Pipe, tuple[str, str]] = {}
    deaths: Counter[tuple[str, str]] = Counter()

    def named(pair: tuple[str, str]) -> str:
        return " into ".join(shelf.tracks[tid].title for tid in pair)

    def trouble(text: str) -> None:
        report.problems.append(text)
        say(text)

    def give(pipe: Pipe, last: str | None = None) -> None:
        if not todo:
            with suppress(OSError):  # gone already, which is all this asks for
                pipe.send(None)
            return
        others = {pair[0] for pipe_, pair in busy.items() if pipe_ is not pipe}
        near = range(len(todo) - 1, max(-1, len(todo) - 33), -1)
        at = next((i for i in near if todo[i][0] == last), None)
        if at is None:
            at = next((i for i in near if todo[i][0] not in others), len(todo) - 1)
        busy[pipe] = todo.pop(at)
        with suppress(OSError):  # a worker that died in between shows up as a closed pipe
            pipe.send(busy[pipe])

    def hire() -> None:
        ours, theirs = context.Pipe()
        worker = context.Process(
            target=_work, args=(theirs, shelf.config, shelf.tracks, tuple(ratings), shelf.hashes),
            daemon=True,
        )
        try:
            worker.start()
        except (OSError, MemoryError) as error:
            ours.close()
            say(f"No new worker: {type(error).__name__}: {error}")
            return
        finally:
            theirs.close()
        crew[ours] = worker
        give(ours)

    def bury(pipe: Pipe, pair: tuple[str, str]) -> None:
        dead = crew.pop(pipe)
        pipe.close()
        dead.join(2)
        deaths[pair] += 1
        what = f"{named(pair)}: its worker died (exit code {dead.exitcode})"
        if deaths[pair] >= MAX_DEATHS:
            trouble(f"{what} {deaths[pair]} times. Put aside until the next run.")
        else:
            todo.insert(0, pair)  # once more, after everything else
            say(f"{what}. It is tried again at the end.")
        if todo and deaths.total() <= MAX_HIRES:
            hire()

    try:
        for _ in range(min(workers, len(left))):
            hire()
        while busy:
            free: list[Pipe] = list(wait(list(busy)))
            for pipe in free:
                pair = busy.pop(pipe)
                try:
                    _, seconds, kept, _, problem = pipe.recv()
                except (EOFError, OSError):
                    bury(pipe, pair)
                    continue
                if problem or seconds is None:
                    trouble(f"{named(pair)}: {problem or 'not measured yet'}")
                else:
                    report.done += 1
                    report.work_s += seconds
                    say(f"[{report.ready + report.done}/{report.pairs}] {named(pair)}: {kept} kept, "
                        f"{seconds:.0f}s")  # fmt: skip
                give(pipe, pair[0])
        if todo:
            trouble(f"No worker left for {len(todo)} pairs. Run it again to carry on.")
    finally:
        for pipe, hired in crew.items():
            pipe.close()
            hired.join(2)
            if hired.is_alive():
                hired.terminate()


def measured_songs(config: Config, tracks: Iterable[Track]) -> tuple[dict[str, Analysis], list[Track]]:
    """(analyses of the songs that can be planned, the ones that still need `dj analyze` or `dj stems`)."""
    from dj.analysis import lyrics
    from dj.analysis.stems import stems_ready

    ready: dict[str, Analysis] = {}
    waiting = []
    for track in tracks:
        try:
            with pin(track.id, config=config):
                analysis = cached_analysis(config, track.id)
                if not stems_ready(track.id) or lyrics.load(track.id) is None:
                    analysis = None
        except OSError:
            analysis = None
        if analysis is None:
            waiting.append(track)
        else:
            ready[track.id] = analysis
    return ready, waiting
