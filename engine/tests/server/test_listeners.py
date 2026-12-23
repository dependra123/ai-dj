"""What a badly behaved client on the network can do to a listener."""

import socket
import struct
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection

import pytest

from dj.config import ENGINE_DIR
from dj.server import guard
from dj.server.book import RequestDesk
from dj.server.lan import PER_ADDRESS, LanListener, create_lan_app

RESETS = 1500  # the Proactor loop lost its listener within about 450


def reset_many(port: int) -> None:
    failed = 0
    for _ in range(RESETS):
        sock = socket.socket()
        sock.settimeout(1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))  # close with a reset
        try:
            sock.connect(("127.0.0.1", port))
        except OSError:  # a full backlog is fine
            failed += 1
            assert failed < 10, "the listener stopped accepting"
        sock.close()


def status(port: int, path: str = "/", source: str = "127.0.0.1", headers: dict | None = None) -> int:
    connection = HTTPConnection("127.0.0.1", port, timeout=5, source_address=(source, 0))
    try:
        connection.request("GET", path, headers=headers or {})
        return connection.getresponse().status
    finally:
        connection.close()


def closed_within(sock: socket.socket, seconds: float) -> bool:
    sock.settimeout(seconds)
    try:
        return sock.recv(1) == b""
    except TimeoutError:
        return False
    except OSError:
        return True


@pytest.fixture
def lan(engine):
    listener = LanListener("127.0.0.1", 0, request_s=1.0)
    listener.bind()
    app = create_lan_app(engine, RequestDesk(), lambda: None)
    listener.start(app)
    assert status(listener.port) == 200
    yield listener
    listener.stop()


def test_phone_listener_survives_resets(lan):
    reset_many(lan.port)
    assert status(lan.port, source="127.0.0.2") == 200
    assert lan.url() is None or lan.url().endswith(f":{lan.port}/")
    assert lan.error is None


def test_control_listener_survives_resets():
    code = (
        "from dj.server import serve\n"
        "from dj.server.lan import LanListener\n"
        "serve(0, 't', exit_with_parent=True, lan=LanListener('127.0.0.1', 0))\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code],
        cwd=ENGINE_DIR,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    watchdog = threading.Timer(30, child.kill)
    watchdog.start()
    try:
        port = int(child.stdout.readline().split()[1])
        good = {"Authorization": "Bearer t"}
        assert status(port, "/state", headers=good) == 200
        reset_many(port)
        assert status(port, "/state", headers=good) == 200
    finally:
        watchdog.cancel()
        child.kill()


def test_one_device_cannot_lock_the_others_out(lan):
    idle = [socket.create_connection(("127.0.0.1", lan.port)) for _ in range(70)]
    try:
        assert status(lan.port, source="127.0.0.2") == 200
        assert sum(closed_within(s, 0.01) for s in idle) >= 70 - PER_ADDRESS
        assert all(closed_within(s, 3) for s in idle), "idle connections are closed"
        assert status(lan.port) == 200
    finally:
        for sock in idle:
            sock.close()


@pytest.mark.parametrize(
    "start",
    [b"GET / HT", b"POST /api/vote HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: 50\r\n\r\n"],
)
def test_a_request_that_never_finishes_is_closed(lan, start):
    with socket.create_connection(("127.0.0.1", lan.port)) as sock:
        sock.sendall(start)
        began = time.monotonic()
        while not closed_within(sock, 3):  # an error reply may come first
            assert time.monotonic() - began < 4
        assert time.monotonic() - began < 4


def test_hundreds_of_sockets_do_not_break_the_loop(lan):
    # More than select() takes, from many addresses so the per-address cap is not what saves it.
    idle = []
    try:
        for n in range(700):
            sock = socket.socket()
            sock.bind((f"127.0.{1 + n // 200}.{1 + n % 200}", 0))
            sock.settimeout(5)
            sock.connect(("127.0.0.1", lan.port))
            idle.append(sock)
        time.sleep(2)  # past request_s, so they have all gone
        assert status(lan.port) == 200
        assert len(idle) > guard.MAX_CONNECTIONS
    finally:
        for sock in idle:
            sock.close()


def test_keepalive_blank_line_expires(lan):
    with socket.create_connection(("127.0.0.1", lan.port), timeout=3) as sock:
        from http.client import HTTPResponse

        for _ in range(2):
            sock.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
            response = HTTPResponse(sock)
            response.begin()
            assert response.status == 200
            response.read()
        sock.sendall(b"\r\n")
        assert closed_within(sock, 2)


def test_several_browsers_per_address(lan):
    idle = [socket.create_connection(("127.0.0.1", lan.port)) for _ in range(12)]
    try:
        assert status(lan.port) == 200
    finally:
        for sock in idle:
            sock.close()

