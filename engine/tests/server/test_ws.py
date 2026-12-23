import asyncio
import base64
import json
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.sync.client import connect

from dj.contracts import DecisionEvent, EngineEvent, TelemetryEvent
from dj.server import create_app, guard
from dj.server.hub import Client


def telemetry(engine_ms: float) -> TelemetryEvent:
    return TelemetryEvent.model_validate(
        {
            "type": "telemetry", "engine_ms": engine_ms, "audible_at_ms": engine_ms, "bands": [0.5] * 16,
            "bass": 0, "mid": 0, "high": 0, "rms": 0, "onset": 0,
            "beat": {"index": 0, "phase": 0, "bar_phase": 0, "is_downbeat": True, "is_phrase": True},
            "bpm": 90, "energy": 0, "crossfade": 0, "transition": None,
        }
    )  # fmt: skip


def test_events_during_the_snapshot_are_not_lost(engine):
    idle = engine.state

    def state():
        engine.state = idle  # once
        engine.emit(DecisionEvent(type="decision", kind="x", reason="while you were connecting"))
        return idle()

    client = TestClient(create_app(engine, "t"))
    engine.state = state
    with client.websocket_connect("/ws?token=t") as ws:
        kinds = [ws.receive_json()["type"] for _ in range(4)]
    assert kinds == ["hello", "clock", "queue", "decision"]


def read_until(ws, kind: str) -> dict:
    for _ in range(2000):
        event = json.loads(ws.recv(timeout=5))
        if event["type"] == kind:
            return event
    raise AssertionError(f"no {kind}")


def test_bad_token(engine):
    client = TestClient(create_app(engine, "t"))
    for url in ("/ws", "/ws?token=", "/ws?token=nope"):
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(url) as ws:
            ws.receive_json()


def test_events_are_forwarded_and_replayed_to_new_clients(engine, track_factory, now_playing):
    client = TestClient(create_app(engine, "t"))
    now = now_playing(track_factory(1))
    with client.websocket_connect("/ws?token=t") as ws:
        assert [ws.receive_json()["type"] for _ in range(3)] == ["hello", "clock", "queue"]
        engine.emit(now)
        engine.emit(EngineEvent(root=telemetry(5)))  # the wrapped form works too
        assert ws.receive_json()["type"] == "now_playing"
        assert ws.receive_json()["engine_ms"] == 5
    with client.websocket_connect("/ws?token=t") as ws:
        kinds = [ws.receive_json()["type"] for _ in range(4)]
    assert kinds == ["hello", "clock", "now_playing", "queue"]


async def test_only_the_newest_telemetry_waits():
    client = Client(asyncio.get_running_loop(), max_queued=4)
    client.offer("decision", "d1")
    for number in range(1000):
        client.offer("telemetry", f"t{number}")
    client.offer("decision", "d2")
    assert len(client.queue) == 3
    assert [await client.next() for _ in range(3)] == ["d1", "t999", "d2"]
    assert not client.overflowed.is_set()
    for number in range(10):
        client.offer("decision", str(number))
    await asyncio.sleep(0)
    assert len(client.queue) == 4 and client.overflowed.is_set()


@pytest.fixture
def live(engine):
    """A real server, so a client that stops reading really does push back on the socket."""
    app = create_app(engine, "t", stall_s=1.0, max_queued=32)
    listener = socket.create_server(("127.0.0.1", 0))
    config = guard.config(
        app, per_ip=16, request_s=1.0, ws_per_message_deflate=False, timeout_graceful_shutdown=1
    )
    server = app.state.server = uvicorn.Server(config)
    thread = threading.Thread(target=guard.run, args=(server, listener), daemon=True)
    thread.start()
    try:
        yield app, listener.getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(5)


def deaf_client(port: int) -> socket.socket:
    """Does the WebSocket handshake and then never reads again."""
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    sock.connect(("127.0.0.1", port))
    key = base64.b64encode(b"0123456789abcdef").decode()
    sock.sendall(
        f"GET /ws?token=t HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\n"
        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
    )
    assert sock.recv(32).startswith(b"HTTP/1.1 101")
    return sock


def wait_for(condition, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.mark.parametrize("flood", ["telemetry", "events"])
def test_a_client_that_never_reads(engine, live, flood):
    app, port = live
    hub = app.state.hub
    deaf = deaf_client(port)
    assert wait_for(lambda: len(hub.clients()) == 1, 2)
    stuck = hub.clients()[0]
    with connect(f"ws://127.0.0.1:{port}/ws?token=t") as healthy:
        read_until(healthy, "queue")
        stop = threading.Event()
        deepest = 0
        latest = 0

        def read():
            nonlocal latest
            while not stop.is_set():
                event = json.loads(healthy.recv(timeout=5))
                latest = max(latest, event.get("engine_ms", 0) if event["type"] == "telemetry" else latest)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        big = DecisionEvent(type="decision", kind="x", reason="y" * 100_000)
        number = 0
        end = time.monotonic() + 15
        while stuck in hub.clients() and time.monotonic() < end:
            number += 1
            if flood == "events":
                engine.emit(big)
            for _ in range(20):
                number += 1
                engine.emit(telemetry(number))
            deepest = max(deepest, len(stuck.queue))
            time.sleep(0.005)
        assert stuck not in hub.clients(), "the deaf client was never dropped"
        assert deepest <= 32
        if flood == "telemetry":
            assert deepest <= 2  # nothing piles up, the newest simply replaces the last
        number += 1
        engine.emit(telemetry(number))
        assert wait_for(lambda: latest == number, 5), "the healthy client stopped getting telemetry"
        stop.set()
        engine.emit(telemetry(number))
        reader.join(5)
    deaf.close()


async def test_bounded_before_loop_runs(monkeypatch):
    from dj.server.hub import Hub

    loop = asyncio.get_running_loop()
    hub = Hub()
    client = Client(loop, 4)
    hub.add(client)
    scheduled = []
    schedule = loop.call_soon_threadsafe

    def count(callback, *args, **kwargs):
        scheduled.append(callback)
        return schedule(callback, *args, **kwargs)

    monkeypatch.setattr(loop, "call_soon_threadsafe", count)
    for i in range(600):
        hub.publish("telemetry", str(i))
    assert len(scheduled) <= 1
    assert await client.next() == "599"
    for i in range(600):
        hub.publish("decision", str(i))
    assert len(scheduled) <= 3
    await asyncio.wait_for(client.overflowed.wait(), 1)


def test_clock_off_loop(engine, monkeypatch):
    from dj.server import app

    monkeypatch.setattr(app, "CLOCK_S", 0.02)
    state = engine.state
    on_loop = []

    def check():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            on_loop.append(False)
        else:
            on_loop.append(True)
        return state()

    engine.state = check
    with TestClient(create_app(engine, "t")).websocket_connect("/ws?token=t") as ws:
        assert [ws.receive_json()["type"] for _ in range(4)] == ["hello", "clock", "queue", "clock"]
    assert not any(on_loop)


def test_queue_refresh_cannot_rewind(engine, songs, monkeypatch):
    from dj.contracts import QueueEvent, QueueItem

    app = create_app(engine, "t")
    old, new = [QueueItem(track=t, source="auto", votes=0) for t in songs[1:3]]
    overlay = app.state.desk.overlay

    def overlap(items):
        if items == [old]:
            engine.items = [new]
            engine.emit(QueueEvent(type="queue", items=[new]))
        return overlay(items)

    monkeypatch.setattr(app.state.desk, "overlay", overlap)
    with TestClient(app).websocket_connect("/ws?token=t") as ws:
        for _ in range(3):
            ws.receive_json()
        engine.items = [old]
        app.state.events.queue_changed()
        engine.emit(DecisionEvent(type="decision", kind="end", reason="done"))
        assert ws.receive_json()["items"][0]["track"]["id"] == new.track.id
        assert ws.receive_json()["type"] == "decision"


def test_snapshot_skips_reflected_state_only(engine, songs, now_playing):
    from dj.contracts import NextUpEvent, PlannedTransition, TransitionEvent

    a, b = songs[1:3]
    now = now_playing(a)
    plan = PlannedTransition(
        from_id=a.id, to_id=b.id, transition="drop", out_at_s=1, in_at_s=1, bars=8,
        stretch_ratio=1, tier="clean", reason="test",
    )
    upcoming = NextUpEvent(
        type="next_up", track=b, palette=now_playing(b).palette, transition=plan, starts_in_s=42
    )
    transition = TransitionEvent(
        type="transition", phase="start", name="drop", tier="clean", from_id=a.id, to_id=b.id,
        bars=8, starts_at_ms=0,
    )
    original = engine.state

    def during():
        engine.state = original
        engine.emit(now)
        engine.emit(DecisionEvent(type="decision", kind="x", reason="joining"))
        engine.emit(upcoming)
        engine.emit(transition)
        return original()

    app = create_app(engine, "t")
    engine.state = during
    with TestClient(app).websocket_connect("/ws?token=t") as ws:
        assert [ws.receive_json()["type"] for _ in range(7)] == [
            "hello", "clock", "now_playing", "next_up", "queue", "decision", "transition"
        ]
    engine.emit(now)
    with TestClient(app).websocket_connect("/ws?token=t") as ws:
        assert [ws.receive_json()["type"] for _ in range(4)][-1] == "next_up"


def test_drop_releases_socket(engine, live):
    app, port = live
    hub = app.state.hub
    with deaf_client(port) as sock:
        assert sock.fileno() >= 0
        assert wait_for(lambda: len(hub.clients()) == 1, 2)
        big = DecisionEvent(type="decision", kind="x", reason="y" * 100_000)
        for _ in range(100):
            engine.emit(big)
            time.sleep(0.005)
            if not hub.clients():
                break
        assert wait_for(lambda: not hub.clients(), 2)
        assert wait_for(lambda: not app.state.server.server_state.connections, 2)


def test_ws_outlives_request_deadline(live):
    app, port = live
    with connect(f"ws://127.0.0.1:{port}/ws?token=t") as ws:
        read_until(ws, "queue")
        time.sleep(1.2)
        app.state.events.queue_changed()
        read_until(ws, "queue")

