"""Nothing may call into the engine once it has been stopped."""

import threading
from http.client import HTTPConnection

import pytest
from fastapi.testclient import TestClient

from dj.server import catalog, create_app, guard, serve
from dj.server.lan import LanListener, create_lan_app

ID = "0000000000000002"
ASK = {"track_id": ID, "name": "Ann"}


def test_changes_are_refused_once_shutdown_starts(engine, songs, monkeypatch):
    app = create_app(engine, "t")
    writes = app.state.mutations
    phones = TestClient(create_lan_app(engine, app.state.desk, lambda: None, mutations=writes))
    find = catalog.find

    def shut_down_meanwhile(track_id):
        writes.close(0)  # after the phone's request arrived, before it changes anything
        return find(track_id)

    monkeypatch.setattr(catalog, "find", shut_down_meanwhile)
    assert phones.post("/api/request", json=ASK).status_code == 503
    assert TestClient(app).post("/play", headers={"Authorization": "Bearer t"}).status_code == 503
    assert engine.calls == [] and not songs.requests
    assert writes.drain()


@pytest.mark.parametrize("stuck", [False, True])
def test_engine_is_stopped_after_the_calls_into_it(engine, songs, monkeypatch, stuck):
    servers = []
    run = guard.run

    def keep(server, listener):  # both listeners come through here
        servers.append(server)
        run(server, listener)

    monkeypatch.setattr(guard, "run", keep)
    started, resume = threading.Event(), threading.Event()

    def queue(track_id, at, *, source="auto", votes=0):
        started.set()
        resume.wait(20)
        engine.calls.append("queued")

    engine.queue = queue
    engine.start = lambda: None
    engine.stop = lambda: engine.calls.append("stop")
    lan = LanListener("127.0.0.1", 0)
    options = {"engine": engine, "lan": lan, "drain_s": 0.3 if stuck else 10}
    serving = threading.Thread(target=serve, args=(0, "t"), kwargs=options, daemon=True)
    serving.start()

    def ask():
        phone = HTTPConnection("127.0.0.1", lan.port, timeout=10)
        phone.request("POST", "/api/request", b'{"track_id":"%s","name":"Ann"}' % ID.encode(),
                      {"Content-Type": "application/json"})  # fmt: skip
        phone.close()

    try:
        while len(servers) < 2:
            assert serving.is_alive()
            serving.join(0.02)
        asking = threading.Thread(target=ask, daemon=True)
        asking.start()
        assert started.wait(5)
        next(s for s in servers if isinstance(s, guard.ControlServer)).should_exit = True
        if not stuck:
            serving.join(2)  # longer than both listeners need: only the running call holds it up
            assert serving.is_alive() and engine.calls == []
            resume.set()
        serving.join(8)
        assert not serving.is_alive(), "a stuck call must not stop the app closing"
        assert engine.calls == (["stop"] if stuck else ["queued", "stop"])
    finally:
        resume.set()
        for server in servers:
            server.should_exit = True
