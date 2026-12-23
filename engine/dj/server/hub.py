"""Bounded WebSocket fan-out, including the handoff from engine threads."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections import deque

MAX_QUEUED = 256


class Client:
    """Queue before waking the loop, so a slow loop can't accumulate one callback per event."""

    def __init__(self, loop: asyncio.AbstractEventLoop, max_queued: int = MAX_QUEUED) -> None:
        self.loop = loop
        self._lock = threading.Lock()
        self.queue: deque[tuple[str, str, int]] = deque(maxlen=max_queued)
        self._ready = asyncio.Event()
        self.overflowed = asyncio.Event()
        self._full = False
        self._telemetry: str | None = None

    def offer(self, kind: str, text: str, seq: int = 0) -> None:
        with self._lock:
            if self._full:
                return
            if kind == "telemetry":
                if self._telemetry is not None:
                    self._telemetry = text
                    return
                if len(self.queue) == self.queue.maxlen:
                    return
                self._telemetry, text = text, ""
            if len(self.queue) == self.queue.maxlen:
                self._full = True
                self.loop.call_soon_threadsafe(self.overflowed.set)
                return
            self.queue.append((kind, text, seq))
            if len(self.queue) == 1:
                self.loop.call_soon_threadsafe(self._ready.set)

    async def next(self, reflected: dict[str, int] | None = None) -> str:
        while True:
            await self._ready.wait()
            with self._lock:
                kind, text, seq = self.queue.popleft()
                if not self.queue:
                    self._ready.clear()
                if kind == "telemetry":
                    assert self._telemetry is not None
                    text, self._telemetry = self._telemetry, None
            if not seq or not reflected or seq > reflected.get(kind, 0):
                return text


class Hub:
    def __init__(self) -> None:
        self._clients: set[Client] = set()
        self._lock = threading.Lock()

    def add(self, client: Client) -> None:
        with self._lock:
            self._clients.add(client)

    def remove(self, client: Client) -> None:
        with self._lock:
            self._clients.discard(client)

    def clients(self) -> list[Client]:
        with self._lock:
            return list(self._clients)

    def publish(self, kind: str, text: str, seq: int = 0) -> None:
        for client in self.clients():
            with contextlib.suppress(RuntimeError):  # its loop has closed
                client.offer(kind, text, seq)

