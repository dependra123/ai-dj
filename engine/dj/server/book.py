"""Song requests from phones. The library stores them; this only remembers who has voted."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from dj.contracts import LanRequestResult, QueueItem, RequestItem, Track
from dj.engine import Engine
from dj.server import catalog

log = logging.getLogger("dj.server")

MAX_PENDING = 100


class ListFull(Exception):
    pass


class Busy(Exception):
    """Another phone is asking for the same song this instant."""


class RequestDesk:
    def __init__(self) -> None:
        # Guards the sets only. Never held while calling the engine or the library: either may call
        # back into the server from another thread.
        self._lock = threading.Lock()
        self._voted: set[tuple[str, str]] = set()
        self._adding: set[str] = set()
        self._refused: set[str] = set()  # request ids the engine wouldn't queue

    def _result(self, item: RequestItem) -> LanRequestResult:
        """Position 1 is next. 0 if it is no longer waiting, or the list can't be read just now."""
        order = (i for i, r in enumerate(self._or_nothing(self.waiting), 1) if r.id == item.id)
        return LanRequestResult(request_id=item.id, position=next(order, 0), votes=item.votes)

    def _stored(self) -> list[RequestItem]:
        """The library's list, less anything the engine refused."""
        items = catalog.requests()
        with self._lock:
            return [r for r in items if r.id not in self._refused]

    def waiting(self) -> list[RequestItem]:
        """What phones and the desktop may see: only requests the engine has accepted."""
        # The library has the row before queue() returns, so leave out additions overlapping the read.
        with self._lock:
            pending = self._adding.copy()
        items = self._stored()
        with self._lock:
            pending |= self._adding
        return [r for r in items if r.track_id not in pending]

    def ask(self, engine: Engine, track: Track, name: str, phone: str) -> LanRequestResult:
        waiting = self.waiting()
        existing = next((r for r in waiting if r.track_id == track.id), None)
        if existing:
            return self.vote(existing.id, phone, engine)
        with self._lock:
            if track.id in self._adding:
                raise Busy
            self._adding.add(track.id)
        try:
            waiting = self._stored()
            if any(r.track_id == track.id for r in waiting):
                raise Busy  # another phone finished between the first read and the reservation
            if len(waiting) >= MAX_PENDING:
                raise ListFull
            item = catalog.add_request(track.id, name)
            try:
                engine.queue(track.id, "end", source="request", votes=item.votes)
            except Exception:
                with self._lock:
                    self._refused.add(item.id)
                catalog.set_request_status(item.id, "rejected")
                raise
            with self._lock:  # asking counts as your vote
                self._voted.add((item.id, phone))
        finally:
            with self._lock:
                self._adding.discard(track.id)
        return self._result(item)

    def vote(self, request_id: str, phone: str, engine: Engine | None = None) -> LanRequestResult:
        """One vote per phone. LookupError if the request isn't waiting."""
        item = next((r for r in self.waiting() if r.id == request_id), None)
        if item is None:
            raise LookupError(request_id)
        key = (request_id, phone)
        with self._lock:
            first = key not in self._voted
            self._voted.add(key)
        if first:
            try:
                item = catalog.vote(request_id)
            except Exception:
                with self._lock:
                    self._voted.discard(key)
                raise
            if engine:
                engine.set_votes(item.track_id, item.votes)
        return self._result(item)

    def _or_nothing(self, read: Callable[[], list[RequestItem]]) -> list[RequestItem]:
        """For what must go on even if the library can't answer."""
        try:
            return read()
        except NotImplementedError:
            return []
        except Exception:
            log.exception("Couldn't read requests")
            return []

    def mark_played(self, track_id: str) -> None:
        # Not waiting(): the engine may start a song before its queue() call has returned.
        for item in self._or_nothing(self._stored):
            if item.track_id == track_id:
                try:
                    catalog.set_request_status(item.id, "played")
                except Exception:
                    log.exception("Couldn't mark a request as played")

    def overlay(self, items: list[QueueItem]) -> list[QueueItem]:
        """Show phone requests and their votes on the engine's queue."""
        if not items:
            return items
        votes = {r.track_id: r.votes for r in self._or_nothing(self.waiting)}

        def shown(item: QueueItem) -> QueueItem:
            if item.track.id not in votes:
                return item
            return item.model_copy(update={"source": "request", "votes": votes[item.track.id]})

        return [shown(item) for item in items]
