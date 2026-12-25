"""The control API and WebSocket on 127.0.0.1 (CONTRACTS section 4)."""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import os
import re
import secrets
import socket
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, RootModel

from dj.config import load_config, save_library, to_path
from dj.contracts import (
    AppState,
    ChaosBody,
    ClockEvent,
    ErrorEvent,
    GridBody,
    HelloEvent,
    LibraryBody,
    LibraryInfo,
    LockBody,
    LyricResetEvent,
    LyricWordEvent,
    MatchReport,
    NextUpEvent,
    NowPlayingEvent,
    Ok,
    PlaylistConfirmBody,
    PlaylistImportBody,
    PlaylistImportResult,
    QueueBody,
    QueueEvent,
    TrackDetail,
    TrackListing,
)
from dj.engine import Engine
from dj.files import library_info, os_path
from dj.lifeline import exit_when_stdin_closes
from dj.server import catalog, guard
from dj.server.book import RequestDesk
from dj.server.hub import MAX_QUEUED, Client, Hub
from dj.server.lan import LanListener, create_lan_app
from dj.server.ratings import register as register_ratings

log = logging.getLogger("dj.server")

Next = Callable[[Request], Awaitable[Response]]

SAMPLE_RATE = 48_000
CLOCK_S = 1.0
STALL_S = 10.0  # a client that takes this long to accept one message is dropped
REQUEST_S = 30.0  # to send a whole request; the app is on this PC
DRAIN_S = 3.0  # how long shutdown waits for calls that are changing something
TRACK_ID = re.compile(r"[0-9a-f]{16}")


def wire(event: BaseModel) -> str:
    """A lyric_word leaves out what it doesn't have; every other event keeps its nulls."""
    return event.model_dump_json(exclude_none=isinstance(event, LyricWordEvent))


class Events:
    """Takes events from the engine, remembers what a new client needs, and fans them out."""

    def __init__(self, engine: Engine, hub: Hub, desk: RequestDesk) -> None:
        self.engine, self.hub, self.desk = engine, hub, desk
        self._lock = threading.Lock()
        self._seq: dict[str, int] = {}
        self._queue_ticket = 0
        self._last_queue: QueueEvent | None = None
        self._last_clock: ClockEvent | None = None
        self.now_playing: NowPlayingEvent | None = None
        self.next_up: tuple[NextUpEvent, float] | None = None
        self.lan_error: str | None = None
        self.engine_sends_clock = False
        self._words: list[LyricWordEvent] = []  # sent and not over yet, for a client that joins now
        self._started = time.perf_counter()

    # Telemetry is stamped with the engine's clock, so hello and clock must use the same one.
    def engine_ms(self) -> float:
        clock: Callable[[], float] | None = getattr(self.engine, "engine_ms", None)
        return clock() if clock else (time.perf_counter() - self._started) * 1000

    def latency_ms(self) -> float:
        return float(getattr(self.engine, "output_latency_ms", 0))

    def hello(self) -> HelloEvent:
        return HelloEvent(
            type="hello",
            engine_version="0.1.0",
            sample_rate=getattr(self.engine, "sample_rate", SAMPLE_RATE),
            output_latency_ms=self.latency_ms(),
            engine_ms=self.engine_ms(),
        )

    def clock(self) -> ClockEvent:
        state = self.engine.state()
        return ClockEvent(
            type="clock",
            engine_ms=self.engine_ms(),
            output_latency_ms=self.latency_ms(),
            deck_a=state.deck_a,
            deck_b=state.deck_b,
        )

    def snapshot(self) -> tuple[list[BaseModel], dict[str, int]]:
        """Sample outside the lock. A publication racing a read takes precedence over that read."""
        with self._lock:
            before = self._seq.copy()
        hello, clock = self.hello(), self.clock()
        queue = QueueEvent(type="queue", items=self.desk.overlay(self.engine.state().queue))
        with self._lock:
            reflected = self._seq.copy()
            if self._last_clock and before.get("clock") != reflected.get("clock"):
                clock = self._last_clock
            if self._last_queue and before.get("queue") != reflected.get("queue"):
                queue = self._last_queue
            now, upcoming = self.now_playing, self.next_up
        events: list[BaseModel] = [hello, clock]
        if now:
            events.append(now)
        if upcoming:
            event, at = upcoming
            left = max(0.0, event.starts_in_s - (time.monotonic() - at))
            events.append(event.model_copy(update={"starts_in_s": left}))
        events.append(queue)
        with self._lock:
            events += self._words
        if self.lan_error:
            events.append(ErrorEvent(type="error", code="lan_unavailable", message=self.lan_error))
        return events, reflected

    def _send(self, event: BaseModel, seq: int = 0) -> None:
        if self.hub.clients():
            self.hub.publish(getattr(event, "type", ""), wire(event), seq)

    def publish(self, event: BaseModel) -> None:
        """The engine's subscriber. Called from any thread except the audio callback."""
        if isinstance(event, RootModel):
            event = event.root
        if isinstance(event, QueueEvent):
            self.queue_changed(event)
            return
        played = None
        with self._lock:
            if isinstance(event, NowPlayingEvent):
                old = self.now_playing
                if not old or (old.deck, old.track.id) != (event.deck, event.track.id):
                    self.next_up = None
                    played = event.track.id
                self.now_playing = event
            elif isinstance(event, NextUpEvent):
                self.next_up = (event, time.monotonic())
            elif isinstance(event, LyricWordEvent | LyricResetEvent):
                if isinstance(event, LyricWordEvent):
                    now = self.engine_ms()
                    self._words = [w for w in self._words if w.end_ms > now - 1000] + [event]
                else:
                    self._words = []
                self._send(event)
                return
            elif isinstance(event, ClockEvent):
                self.engine_sends_clock = True
                self._last_clock = event
            else:
                self._send(event)  # transient events never participate in snapshot filtering
                return
            self._seq[event.type] = self._seq.get(event.type, 0) + 1
            self._send(event, self._seq[event.type])
        if played:
            self.desk.mark_played(played)

    def queue_changed(self, event: QueueEvent | None = None) -> None:
        with self._lock:
            self._queue_ticket += 1
            ticket = self._queue_ticket
        items = event.items if event else self.engine.state().queue
        update = QueueEvent(type="queue", items=self.desk.overlay(items))
        with self._lock:
            if ticket > self._seq.get("queue", 0):
                self._seq["queue"] = ticket
                self._last_queue = update
                self._send(update, ticket)


def create_app(
    engine: Engine,
    token: str,
    *,
    lan: LanListener | None = None,
    on_library_changed: Callable[[Path], None] | None = None,
    stall_s: float = STALL_S,
    max_queued: int = MAX_QUEUED,
) -> FastAPI:
    """`on_library_changed` runs on a request thread after a new folder is saved, so it must not block."""
    if not token.strip():
        raise ValueError("A nonblank control token is required")
    hub = Hub()
    desk = RequestDesk()
    events = Events(engine, hub, desk)

    def token_ok(given: str) -> bool:
        return secrets.compare_digest(given.encode(), token.encode())

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.hub = hub
    app.state.desk = desk
    app.state.events = events
    writes = app.state.mutations = guard.Mutations()
    app.state.ratings = register_ratings(app, engine, writes.track)  # the control API only, not phones
    engine.subscribe(events.publish)  # update the current rating before announcing a transition

    @app.middleware("http")
    async def require_token(request: Request, call_next: Next) -> Response:
        scheme, _, given = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token_ok(given):
            return JSONResponse({"detail": "bad token"}, 401)
        # Caught here, inside the CORS middleware: Starlette's own 500 has no CORS header, so the app
        # would see a network failure instead of the reason.
        try:
            return await call_next(request)
        except Exception as error:
            log.exception("%s %s failed", request.method, request.url.path)
            return JSONResponse({"detail": f"Engine error: {error}"}, 500)

    # Added last so it wraps the token check: preflights pass and a 401 still has CORS headers.
    # The renderer is on http://localhost:<vite port> in dev and file:// ("null") when built.
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+|null",
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(NotImplementedError)
    def not_built(request: Request, error: NotImplementedError) -> JSONResponse:
        return JSONResponse({"detail": f"Not built yet ({error})."}, 501)

    @app.get("/state")
    def state() -> AppState:
        now = engine.state()
        return now.model_copy(update={"queue": desk.overlay(now.queue)})

    @app.get("/library")
    def get_library() -> LibraryInfo:
        return library_info(load_config().library)

    @app.post("/library")
    @writes.track
    def set_library(body: LibraryBody) -> LibraryInfo:
        folder = to_path(body.path)
        info = library_info(folder)
        if folder is not None and info.status in ("ok", "empty"):
            save_library(folder)
            if on_library_changed:
                try:
                    on_library_changed(folder)
                except Exception as error:  # the folder is saved either way
                    log.exception("Library change failed")
                    events.publish(ErrorEvent(type="error", code="scan_failed", message=str(error)))
        return info

    @app.get("/tracks")
    def tracks(q: str = "") -> list[TrackListing]:
        return catalog.listing(q)

    def check_id(track_id: str) -> None:
        # The id becomes a folder name in the cache, so nothing else gets through.
        if not TRACK_ID.fullmatch(track_id):
            raise HTTPException(404, "not found")

    @app.get("/tracks/{track_id}")
    def track_detail(track_id: str) -> TrackDetail:
        check_id(track_id)
        track = catalog.find(track_id)
        if track is None:
            raise HTTPException(404, "not found")
        return catalog.detail(track)

    @app.get("/tracks/{track_id}/cover")
    def track_cover(track_id: str) -> FileResponse:
        check_id(track_id)
        try:
            path = catalog.cover(track_id)
            if path is not None and os.path.isfile(os_path(path)):
                return FileResponse(os_path(path))
        except OSError:  # the song's drive has gone
            pass
        raise HTTPException(404, "no cover")

    @app.post("/play")
    @writes.track
    def play() -> Ok:
        engine.play()
        return Ok(ok=True)

    @app.post("/pause")
    @writes.track
    def pause() -> Ok:
        engine.pause()
        return Ok(ok=True)

    @app.post("/skip")
    @writes.track
    def skip() -> Ok:
        engine.skip()
        return Ok(ok=True)

    @app.post("/go-crazy")
    @writes.track
    def go_crazy() -> Ok:
        engine.go_crazy()
        return Ok(ok=True)

    @app.post("/lock")
    @writes.track
    def lock(body: LockBody) -> Ok:
        engine.lock(body.locked)
        return Ok(ok=True)

    @app.post("/chaos")
    @writes.track
    def chaos(body: ChaosBody) -> Ok:
        engine.set_chaos(body.level)
        return Ok(ok=True)

    @app.post("/queue")
    @writes.track
    def queue(body: QueueBody) -> Ok:
        try:
            engine.queue(body.track_id, body.at)
        except LookupError:
            raise HTTPException(404, "unknown track") from None
        return Ok(ok=True)

    @app.post("/grid")
    @writes.track
    def grid(body: GridBody) -> Ok:
        try:
            engine.nudge_grid(body.track_id, body.offset_s, body.downbeat_index)
        except LookupError:
            raise HTTPException(404, "unknown track") from None
        except ValueError as error:  # the beat index is outside the grid
            raise HTTPException(422, f"Can't move the beat grid there: {error}") from None
        return Ok(ok=True)

    @app.post("/playlist/import")
    @writes.track
    def playlist_import(body: PlaylistImportBody) -> PlaylistImportResult:
        from dj import brain

        try:
            imported = brain.import_playlist(body.url)
            report = brain.match_playlist(imported.playlist_id)
        except NotImplementedError:
            raise
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        except Exception as error:  # YT Music or the network
            log.exception("Playlist import failed")
            raise HTTPException(502, f"Couldn't import the playlist: {error}") from None
        return PlaylistImportResult.model_validate({"import": imported, "report": report})

    @app.post("/playlist/confirm")
    @writes.track
    def playlist_confirm(body: PlaylistConfirmBody) -> MatchReport:
        from dj import brain

        try:
            return brain.confirm_match(body.playlist_id, body.position, body.accept)
        except (LookupError, ValueError) as error:
            raise HTTPException(422, str(error)) from None

    @app.get("/api/qr")
    def qr() -> Response:
        url = lan.url() if lan else None
        if url is None:
            reason = (lan.error if lan else None) or "Phone requests are off: no network."
            raise HTTPException(503, reason)
        import qrcode

        png = io.BytesIO()
        qrcode.make(url).save(png, "PNG")
        return Response(png.getvalue(), media_type="image/png")

    @app.websocket("/ws")
    async def socket_events(ws: WebSocket) -> None:
        if not token_ok(ws.query_params.get("token", "")):
            await ws.close(code=4401)
            return
        await ws.accept()
        client = Client(asyncio.get_running_loop(), max_queued)
        # Added before the snapshot is read, so nothing published meanwhile is lost. It is sent after.
        hub.add(client)
        tasks: list[asyncio.Task[object]] = []

        async def send_text(text: str) -> None:
            async with asyncio.timeout(stall_s):
                await ws.send_text(text)

        async def send() -> None:
            snapshot, reflected = await asyncio.to_thread(events.snapshot)
            for event in snapshot:
                await send_text(wire(event))
            while True:
                await send_text(await client.next(reflected))

        async def tick() -> None:
            while True:
                await asyncio.sleep(CLOCK_S)
                if not events.engine_sends_clock:
                    sample = await asyncio.to_thread(events.clock)
                    if not events.engine_sends_clock:
                        client.offer("clock", sample.model_dump_json())

        async def wait_for_close() -> None:
            while (await ws.receive())["type"] != "websocket.disconnect":
                pass

        try:
            jobs = (send(), tick(), wait_for_close(), client.overflowed.wait())
            tasks = [asyncio.create_task(job) for job in jobs]
            sender, _, _, overflow = tasks
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            hub.remove(client)
            for task in tasks:
                task.cancel()
            # Not gather(): it swaps the CancelledError of a cancelled endpoint for a new one.
            if tasks:
                await asyncio.wait(tasks)
            for task in tasks:
                if not task.cancelled():
                    task.exception()  # read it, so asyncio doesn't complain that nobody did
        stalled = sender in done and isinstance(sender.exception(), TimeoutError)
        if stalled or overflow in done:
            log.warning("Dropped a WebSocket client that stopped reading")
            with contextlib.suppress(Exception):
                async with asyncio.timeout(0.25):
                    await ws.close(code=1013)

    return app


def _start_engine(engine: Engine, events: Events) -> None:
    try:
        engine.start()
    except NotImplementedError as error:
        log.warning("Engine not started: %s is not built yet.", error)
    except Exception as error:
        log.exception("Engine failed to start")
        events.publish(ErrorEvent(type="error", code="engine_start_failed", message=str(error)))


def serve(
    port: int,
    token: str,
    *,
    exit_with_parent: bool = False,
    lan: LanListener | None = None,
    engine: Engine | None = None,
    on_library_changed: Callable[[Path], None] | None = None,
    drain_s: float = DRAIN_S,
) -> None:
    """Listen on 127.0.0.1 and print READY <port> as the first line of stdout."""
    engine = engine or Engine(load_config())
    lan = lan or LanListener()
    app = create_app(engine, token, lan=lan, on_library_changed=on_library_changed)
    listener = socket.create_server(("127.0.0.1", port), backlog=guard.BACKLOG)
    events: Events = app.state.events
    lan.bind()
    events.lan_error = lan.error
    if exit_with_parent:
        exit_when_stdin_closes()
    print(f"READY {listener.getsockname()[1]}", flush=True)
    writes: guard.Mutations = app.state.mutations
    lan.start(create_lan_app(engine, app.state.desk, events.queue_changed, mutations=writes))
    threading.Thread(target=_start_engine, args=(engine, events), daemon=True, name="engine-start").start()
    config = guard.config(
        app,
        per_ip=guard.MAX_CONNECTIONS,
        request_s=REQUEST_S,
        ws_per_message_deflate=False,  # localhost: compressing 60 Hz telemetry only costs time
        timeout_graceful_shutdown=2,
    )
    try:
        guard.run(guard.ControlServer(config, writes, drain_s), listener)
    finally:
        writes.close(drain_s)
        lan.stop()
        if not writes.drain():
            log.warning("Stopping the engine with a call into it still running")
        with contextlib.suppress(NotImplementedError):
            engine.stop()
