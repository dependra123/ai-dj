"""Scaffold server: state, library folder and a clock. Job E fills in the rest of CONTRACTS section 4."""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import socket
import sys
import threading
import time

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware

from dj.config import load_config, save_library, to_path
from dj.contracts import AppState, ClockEvent, HelloEvent, LibraryBody, LibraryInfo
from dj.engine import Engine
from dj.files import library_info

SAMPLE_RATE = 48_000


def create_app(engine: Engine, token: str) -> FastAPI:
    started = time.perf_counter()

    def engine_ms() -> float:
        return (time.perf_counter() - started) * 1000

    def token_ok(given: str) -> bool:
        return secrets.compare_digest(given.encode(), token.encode())

    def require_token(request: Request) -> None:
        scheme, _, given = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token_ok(given):
            raise HTTPException(401, "bad token")

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    # The renderer is on http://localhost:<vite port> in dev and file:// ("null") when built.
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+|null",
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )
    auth = [Depends(require_token)]

    @app.get("/state", dependencies=auth)
    def state() -> AppState:
        return engine.state()

    @app.get("/library", dependencies=auth)
    def get_library() -> LibraryInfo:
        return library_info(load_config().library)

    @app.post("/library", dependencies=auth)
    def set_library(body: LibraryBody) -> LibraryInfo:
        folder = to_path(body.path)
        info = library_info(folder)
        if folder is not None and info.status in ("ok", "empty"):
            save_library(folder)
        return info

    @app.websocket("/ws")
    async def events(ws: WebSocket) -> None:
        if not token_ok(ws.query_params.get("token", "")):
            await ws.close(code=4401)
            return
        await ws.accept()

        async def send_clock() -> None:
            hello = HelloEvent(
                type="hello",
                engine_version="0.1.0",
                sample_rate=SAMPLE_RATE,
                output_latency_ms=0,
                engine_ms=engine_ms(),
            )
            await ws.send_text(hello.model_dump_json())
            while True:
                now = engine.state()
                clock = ClockEvent(
                    type="clock",
                    engine_ms=engine_ms(),
                    output_latency_ms=0,
                    deck_a=now.deck_a,
                    deck_b=now.deck_b,
                )
                await ws.send_text(clock.model_dump_json())
                await asyncio.sleep(1)

        async def wait_for_close() -> None:
            while (await ws.receive())["type"] != "websocket.disconnect":
                pass

        tasks = [asyncio.create_task(send_clock()), asyncio.create_task(wait_for_close())]
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        with contextlib.suppress(Exception):
            await asyncio.gather(*tasks, return_exceptions=True)

    return app


def _exit_when_stdin_closes() -> None:
    """The desktop app holds our stdin open, so end-of-file means it has gone, even after a crash."""

    def watch() -> None:
        with contextlib.suppress(OSError, ValueError):
            while sys.stdin.buffer.read(1):
                pass
        os._exit(0)

    threading.Thread(target=watch, daemon=True, name="parent-watch").start()


def serve(port: int, token: str, *, exit_with_parent: bool = False) -> None:
    """Listen on 127.0.0.1 and print READY <port> as the first line of stdout."""
    listener = socket.create_server(("127.0.0.1", port), backlog=64)
    app = create_app(Engine(load_config()), token)
    if exit_with_parent:
        _exit_when_stdin_closes()
    print(f"READY {listener.getsockname()[1]}", flush=True)
    config = uvicorn.Config(app, log_level="warning", access_log=False)
    uvicorn.Server(config).run(sockets=[listener])
