"""Joins the parts up: keeps the library in step with the folder and plans every next song.

Threads of its own, and none is ever waited for by the engine:
- `library` scans the folder at the start, after a change of folder, and when files appear or go. New songs
  are measured by a separate low-priority process, so playback never shares Python with it.
- `brain` records what played and asks SetBuilder for the next transition.
- `mixes` keeps the pre-planned mixes in memory up to date.
- `voices` makes better stems while nothing plays.
"""

from __future__ import annotations

import logging
import os
import queue
import random
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from dj import mixplan
from dj.brain import ChaosDial, Library, SetBuilder
from dj.config import REPO_DIR, Config, load_config
from dj.contracts import (
    AppState,
    ErrorEvent,
    NextUpEvent,
    NowPlayingEvent,
    QueueEvent,
    RequestItem,
    SetState,
    TrackId,
)
from dj.engine import Engine
from dj.files import iter_audio_files, library_info, os_path

log = logging.getLogger("dj.session")

POLL_S = 5.0  # how often the folder is looked at
SLOWEST_LOOK_S = 60.0  # a slow drive is looked at less often, but at least this often
BROKEN = ("Not a readable audio file.", "The file name is not valid text.")  # trying again won't help
RETRY_S = 30.0  # wait after a scan that couldn't read everything. Doubles up to an hour.
KEEP_REQUESTS_S = 3 * 3600.0  # after a restart, newer requests go back in the queue and older ones are closed
MIXES_S = 30.0  # how often to look for new pre-planned mixes
LONGEST_REST_S = 600.0  # between tries when they can't be read
SETTLE_S = 15.0  # a request this new may still be on its way into the engine's queue

Signature = dict[str, tuple[int, int]]


class Worker(Protocol):
    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...


def prepare_songs(folder: Path) -> Worker:
    """Measure every new song in another process, at the lowest priority. It quits if we do."""
    program = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "dj"]
    quiet = 0
    if sys.platform == "win32":
        quiet = subprocess.IDLE_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
    # Its output must not reach ours: the app reads READY <port> from stdout.
    return subprocess.Popen(
        [*program, "prepare", str(folder), "--exit-with-parent"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=None if getattr(sys, "frozen", False) else REPO_DIR / "engine", creationflags=quiet,
    )  # fmt: skip


def signature(folder: Path) -> Signature:
    """Every audio file with its size and time, so a change shows without reading any audio."""
    found: Signature = {}
    for path in iter_audio_files(folder):
        try:
            stat = os.stat(os_path(path))
        except OSError:
            continue
        found[str(path)] = (stat.st_size, stat.st_mtime_ns)
    return found


class Session:
    def __init__(
        self,
        config: Config | None = None,
        *,
        engine: Engine | None = None,
        library: Library | None = None,
        prepare: Callable[[Path], Worker] = prepare_songs,
        poll_s: float = POLL_S,
        seed: int | None = None,
    ) -> None:
        self.config = config or load_config()
        self.engine = engine or Engine(self.config, chaos=ChaosDial())
        self.library = library or Library(self.config.db_path)
        self.builder = SetBuilder(self.library)
        self.poll_s = poll_s
        self._prepare = prepare
        self._seed = random.randrange(2**31) if seed is None else seed
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

        # The brain thread's own. Others talk to it through _inbox.
        self._inbox: queue.SimpleQueue[NowPlayingEvent | str] = queue.SimpleQueue()
        self._current: str | None = None
        self._play_id: int | None = None
        self._skips = 0
        self._began: float | None = None
        self._planned: str | None = None  # the song the last plan leads to
        self._blind = False  # that plan was made without the measurements of one of its songs
        self._ahead: tuple[str | None, str] | None = None  # current and next song of the plan the engine has
        self._recheck = 0.0  # when to look for lost requests again
        self._moves: dict[str, str] = {}  # song -> the move that brings it in

        # The library thread's own, but for _folder and _look.
        self._folder = self.config.library
        self._look = threading.Event()
        self._changes = 0  # times songs were added, removed or measured
        self._tried: set[str] = set()
        self._measured: set[str] = set()

    # --- life ---

    def start(self) -> None:
        self.engine.subscribe(self.on_event)
        for name, target in (("library", self._watch), ("brain", self._think), ("voices", self._voices),
                             ("mixes", self._mixes)):  # fmt: skip
            thread = threading.Thread(target=target, daemon=True, name=f"dj-{name}")
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        self._look.set()
        self._inbox.put("stop")
        for thread in self._threads:
            thread.join(3)

    def serve(self, port: int, token: str, *, exit_with_parent: bool = False) -> None:
        from dj.server import serve

        self.start()
        try:
            serve(
                port, token, exit_with_parent=exit_with_parent, engine=self.engine,
                on_library_changed=self.library_changed,
            )  # fmt: skip
        finally:
            self.stop()

    def library_changed(self, folder: Path) -> None:
        self._folder = folder
        self._look.set()

    def on_event(self, wrapped: Any) -> None:
        """Called on the engine's events thread, so it only passes things on."""
        event = getattr(wrapped, "root", wrapped)
        if isinstance(event, NowPlayingEvent):
            self._inbox.put(event)
        elif isinstance(event, NextUpEvent):
            self._moves = {event.track.id: event.transition.transition}
        elif isinstance(event, QueueEvent):
            if event.items and event.items[0].track.id != self._planned:
                self._inbox.put("queue")
        elif isinstance(event, ErrorEvent) and event.code == "track_failed":
            self._inbox.put("failed")

    # --- voices thread ---

    def _voices(self) -> None:
        """Better stems, made while nothing plays. Another process does the work; this only starts and stops
        it, and returns at once without the separator."""
        if "PYTEST_CURRENT_TEST" in os.environ:  # tests must never touch the card or the separator
            return
        from dj.analysis.voices import run_when_idle

        run_when_idle(lambda: not self.engine.state().playing, self._stop)

    # --- mixes thread ---

    def _mixes(self) -> None:
        """Checking the plans reads and hashes whole songs the first time, so it happens here and only after a
        change that has settled: a planner that is still running writes a pair every 15 s or so. Stems
        change only while nothing plays, so playing again counts as a change too. When it fails or a file is
        locked it is tried again, after longer and longer."""
        done: tuple[object, ...] = ()
        attempted = False
        before: tuple[object, ...] | None = None
        plays, was_playing = 0, False
        retry_at, rest = 0.0, MIXES_S
        while not self._stop.is_set():
            try:
                playing = self.engine.state().playing
                plays += playing and not was_playing
                was_playing = playing
                config = replace(self.config, library=self._folder)
                plans = mixplan.stamp(config)
                now = (plans, self._folder, self._changes, plays)
                # At the start there is nothing to wait for.
                settled = now == before or before is None
                if now != before:
                    retry_at, rest = 0.0, MIXES_S
                if now != done and settled and (plans or attempted) and time.monotonic() >= retry_at:
                    attempted = True
                    if mixplan.refresh(config):
                        done = now
                    else:
                        retry_at, rest = time.monotonic() + rest, min(LONGEST_REST_S, 2 * rest)
                    self.engine.mixes_changed()
                before = now
            except Exception:
                log.exception("Reading the planned mixes failed")
            self._stop.wait(MIXES_S)

    # --- brain thread ---

    def _think(self) -> None:
        self._safely("Putting requests back", self._restore_requests)
        self._safely("Planning the opener", self._plan)
        while True:
            try:
                wait = max(0.1, self._recheck - time.monotonic()) if self._recheck else None
                messages = [self._inbox.get(timeout=wait)]
            except queue.Empty:
                self._recheck = 0.0
                self._safely("Closing lost requests", self._close_lost_requests)
                continue
            while True:  # take everything that is waiting, so ten votes make one plan
                try:
                    messages.append(self._inbox.get_nowait())
                except queue.Empty:
                    break
            for message in messages:
                if isinstance(message, NowPlayingEvent):
                    self._safely("Recording a play", partial(self._playing, message))
            if self._stop.is_set():
                self._safely("Closing the last play", self._end_play)
                return
            only_measured = all(message == "measured" for message in messages)
            if only_measured and self._current is not None and not self._blind:
                continue  # the plan already knew its songs
            if "queue" in messages:
                self._ahead = None  # the engine may have dropped the plan it had
            if "failed" in messages:
                self._safely("Closing lost requests", self._close_lost_requests)
                holds = self._planned is not None and self._planned not in self.engine.unplayable()
                if holds and all(message == "failed" for message in messages):
                    continue  # some other song failed
            self._safely("Planning the next song", self._plan)

    def _safely(self, what: str, work: Callable[[], None]) -> None:
        """The engine picks for itself when the brain can't, so a failure here is only logged."""
        try:
            work()
        except Exception:
            log.exception("%s failed", what)

    def _playing(self, event: NowPlayingEvent) -> None:
        if event.track.id == self._current:
            return
        self._end_play()
        self._current = event.track.id
        self._began = time.monotonic() if self._began is None else self._began
        self._play_id = self.library.record_play(event.track.id, self._moves.get(event.track.id))
        self._close_lost_requests()

    def _end_play(self) -> None:
        skips = self.engine.skips
        if self._play_id is not None:
            self.library.end_play(self._play_id, skipped=skips != self._skips)
        self._play_id, self._skips = None, skips

    def _plan(self) -> None:
        state = self.engine.state()
        avoid = self.engine.unplayable()
        recent = self.library.recent_ids()
        waiting = {item.track.id for item in state.queue}
        ask = SetState(
            current_id=TrackId(self._current) if self._current else None,
            position_s=self._position(state),
            elapsed_s=time.monotonic() - self._began if self._began is not None else 0.0,
            target_length_s=None,
            # A song that wouldn't load counts as just played, so something else is chosen.
            recent_ids=[*avoid, *(tid for tid in recent if tid not in avoid)],
            queue_ids=[item.track.id for item in state.queue if item.track.id not in avoid],
            requests=[r for r in self.library.requests() if r.track_id in waiting],
            locked=state.locked,
            seed=self._seed,
        )
        try:
            plan = self.builder.next(ask)
        except LookupError as error:
            log.info("No next song: %s", error)
            self._planned, self._ahead, self._blind = None, None, True
            return
        was_blind, self._planned = self._blind, plan.to_id
        songs = {plan.from_id, plan.to_id}
        self._blind = any(self.library.analysis(tid) is None for tid in songs)
        if self._ahead == (self._current, plan.to_id) and not was_blind:
            return  # the engine has it already, and a new plan would make it render the mix again
        self._ahead = (self._current, plan.to_id)
        self.engine.plan(plan)

    def _position(self, state: AppState) -> float:
        for deck in (state.deck_a, state.deck_b):
            if deck.track_id and deck.track_id.root == self._current:
                return deck.position_s
        return 0.0

    # Requests live in the library. The engine's queue holds the ones still to be played.

    def _restore_requests(self) -> None:
        for request in self.library.requests():
            if _age_s(request) > KEEP_REQUESTS_S:
                self.library.set_request_status(request.id, "rejected")
                continue
            try:
                self.engine.queue(request.track_id, "end", source="request", votes=request.votes)
            except LookupError:
                self.library.set_request_status(request.id, "rejected")

    def _close_lost_requests(self) -> None:
        """A requested file that wouldn't load has left the queue. Close it, so it can be asked for again."""
        asked = self.engine.asked_for()
        for request in self.library.requests():
            if request.track_id in asked:
                continue
            if _age_s(request) > SETTLE_S:
                self.library.set_request_status(request.id, "rejected")
            else:
                self._recheck = time.monotonic() + SETTLE_S

    # --- library thread ---

    def _watch(self) -> None:
        scanned: tuple[Path, Signature] | None = None  # what the database matches
        before: tuple[Path, Signature] | None = None  # what the last look found
        worker: Worker | None = None
        measuring: Path | None = None  # the worker's folder
        looked: Path | None = None
        look_at = again_at = 0.0
        retry_s = RETRY_S
        try:
            while not self._stop.is_set():
                try:
                    folder = self._folder
                    if worker is not None and worker.poll() is None and measuring != folder:
                        worker.terminate()
                        worker, self._tried = None, set()
                    if worker is not None and worker.poll() is not None:
                        worker = None
                        self._inbox.put("measured")
                        self._changes += 1
                    if time.monotonic() >= look_at or looked != folder:
                        looked = folder
                        begun = time.monotonic()
                        ready = folder is not None and library_info(folder).status in ("ok", "empty")
                        now = (folder, signature(folder)) if folder is not None and ready else None
                        took = time.monotonic() - begun
                        look_at = time.monotonic() + min(SLOWEST_LOOK_S, max(self.poll_s, 20 * took))
                        if now is None:
                            scanned, self._tried, again_at = None, set(), 0.0
                        # A file still being copied keeps changing, so wait for two looks that agree.
                        settled = now is not None and now == before
                        if now is not None and not settled:
                            look_at = min(look_at, time.monotonic() + max(min(1.0, self.poll_s), 2 * took))
                            again_at, retry_s = 0.0, RETRY_S
                        elif now is not None and now != scanned and time.monotonic() >= again_at:
                            if self._scan(now[0]):
                                scanned = now
                            else:
                                again_at, retry_s = time.monotonic() + retry_s, min(3600.0, 2 * retry_s)
                        before = now
                        if worker is None and now is not None and settled:
                            worker, measuring = self._measure(now[0]), now[0]
                except Exception:
                    log.exception("Looking at the music folder failed")
                self._look.wait(self.poll_s if self.poll_s < 1 else 1.0)
                self._look.clear()
        finally:
            if worker is not None and worker.poll() is None:
                worker.terminate()

    def _scan(self, folder: Path) -> bool:
        """Bring the database in step with the folder. False if it has to be tried again."""
        report = self.library.scan(folder)
        log.info(
            "Scanned %s: %d songs, %d new, %d gone, %d errors",
            folder, report.track_count, report.added, report.removed, len(report.errors),
        )  # fmt: skip
        if report.added or report.removed or report.updated:
            self._changes += 1
            counts = f"{report.added} new, {report.removed} gone"
            self.engine.note("library", f"{report.track_count} songs: {counts}.")
        if self._current is None or report.removed:
            self._inbox.put("library")
        again = any(error.message not in BROKEN for error in report.errors)
        return not again and library_info(folder).status in ("ok", "empty")

    def _measure(self, folder: Path) -> Worker | None:
        """Start measuring if a song needs it. A failed one waits until the folder comes back."""
        waiting = {t.id for t in self.library.tracks()} - self._measured - self._tried
        done = {tid for tid in waiting if self.library.analysis(tid) is not None}
        self._measured |= done
        missing = waiting - done
        if not missing:
            return None
        self._tried |= missing
        self.engine.note("library", f"Measuring {len(missing)} new song(s) in the background.")
        return self._prepare(folder)


def _age_s(request: RequestItem) -> float:
    try:
        made = datetime.fromisoformat(request.created_at)
    except ValueError:
        return 0.0
    made = made if made.tzinfo else made.replace(tzinfo=UTC)
    return (datetime.now(UTC) - made).total_seconds()
