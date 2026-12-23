"""How both listeners run uvicorn, so that no client can take one down or tie it up.

The loop is a selector loop on purpose. Windows' default Proactor loop closes the listening socket for good
when a client resets during accept. The price is that select() dies past 512 sockets, so connections are
capped, and the backlog is kept small because a whole backlog can be accepted before the cap sees it.
"""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import wraps
from typing import Any

import uvicorn
from fastapi import HTTPException
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol
from uvicorn.protocols.websockets.websockets_sansio_impl import WebSocketsSansIOProtocol

BACKLOG = 32
MAX_CONNECTIONS = 128


class Mutations:
    """Counts the calls that change things, so shutdown can wait for them before stopping the engine.

    The worker threads count themselves: cancelling a request's task doesn't stop its thread.
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._active = 0
        self._deadline: float | None = None

    @contextmanager
    def running(self) -> Iterator[None]:
        with self._condition:
            if self._deadline is not None:
                raise HTTPException(503, "Server is shutting down.")
            self._active += 1
        try:
            yield
        finally:
            with self._condition:
                self._active -= 1
                self._condition.notify_all()

    def track[**P, T](self, fn: Callable[P, T]) -> Callable[P, T]:
        @wraps(fn)
        def tracked(*args: P.args, **kwargs: P.kwargs) -> T:
            with self.running():
                return fn(*args, **kwargs)

        return tracked

    def close(self, timeout: float) -> None:
        """Refuse new changes, and give the running ones `timeout` seconds. The first call sets the clock."""
        with self._condition:
            if self._deadline is None:
                self._deadline = time.monotonic() + timeout

    def drain(self) -> bool:
        with self._condition:
            assert self._deadline is not None
            return self._condition.wait_for(lambda: self._active == 0, self._deadline - time.monotonic())


class ControlServer(uvicorn.Server):
    """Refuses changes from the moment it starts to shut down."""

    def __init__(self, config: uvicorn.Config, mutations: Mutations, drain_s: float) -> None:
        super().__init__(config)
        self.mutations, self.drain_s = mutations, drain_s

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        self.mutations.close(self.drain_s)
        await super().shutdown(sockets)


class BoundedClose(WebSocketsSansIOProtocol):
    """After the endpoint ends, don't wait forever for a peer to drain the write buffer."""

    async def run_asgi(self) -> None:
        try:
            await super().run_asgi()
        finally:
            if not self.disconnected:
                self.loop.call_later(0.25, self.transport.abort)


def config(app: Any, *, per_ip: int, request_s: float, **options: Any) -> uvicorn.Config:
    """Allow `per_ip` connections from one address, and `request_s` to send each whole request."""

    class Guarded(HttpToolsProtocol):
        _deadline: asyncio.TimerHandle | None = None

        def _disarm(self) -> None:
            if self._deadline is not None:
                self._deadline.cancel()
                self._deadline = None

        def _arm(self) -> None:
            self._disarm()
            self._deadline = self.loop.call_later(request_s, self.transport.abort)

        def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
            super().connection_made(transport)
            ip = self.client[0] if self.client else ""
            open_now: list[Any] = list(self.connections)
            same = sum(1 for c in open_now if c.client and c.client[0] == ip)
            if len(open_now) > MAX_CONNECTIONS or same > per_ip:
                transport.abort()
            else:
                self._arm()

        def connection_lost(self, exc: Exception | None) -> None:
            self._disarm()
            super().connection_lost(exc)

        def data_received(self, data: bytes) -> None:
            # Uvicorn cancels keep-alive even for a blank line that the parser ignores.
            if self._deadline is None:
                self._arm()
            super().data_received(data)

        def on_message_begin(self) -> None:
            if self._deadline is None:  # pipelined request in the same packet
                self._arm()
            super().on_message_begin()

        def on_message_complete(self) -> None:
            self._disarm()
            super().on_message_complete()

        def handle_websocket_upgrade(self) -> None:
            self._disarm()
            super().handle_websocket_upgrade()

    options.setdefault("ws", BoundedClose)
    return uvicorn.Config(
        app, http=Guarded, backlog=BACKLOG, log_level="warning", access_log=False, **options
    )


def run(server: uvicorn.Server, listener: socket.socket) -> None:
    asyncio.run(server.serve(sockets=[listener]), loop_factory=asyncio.SelectorEventLoop)
