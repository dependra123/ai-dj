import threading

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import dj.brain
from dj.server import create_app
from dj.server.book import RequestDesk
from dj.server.lan import LanListener, RateLimiter, create_lan_app

ID = "0000000000000002"


class Unlimited(RateLimiter):
    def wait_s(self, key):
        return 0


def lan(engine, desk=None, limiter=None, changed=lambda: None):
    return create_lan_app(engine, desk or RequestDesk(), changed, limiter or Unlimited())


def phone(app, ip):
    return TestClient(app, client=(ip, 5000))


def test_only_the_four_request_routes_exist(engine):
    app = lan(engine)
    routes = {(r.path, method) for r in app.routes if isinstance(r, APIRoute) for method in r.methods}
    assert routes == {("/", "GET"), ("/api/search", "GET"), ("/api/request", "POST"), ("/api/vote", "POST")}
    assert len(app.routes) == 4  # no docs, schema, mounts or WebSocket


def test_no_control_routes_even_with_the_token(engine):
    control = create_app(engine, "t")
    client = TestClient(lan(engine))
    headers = {"Authorization": "Bearer t"}
    for path, methods in control.openapi()["paths"].items():
        for method in methods:
            url = path.replace("{track_id}", ID)
            response = client.request(method.upper(), url, headers=headers, json={})
            assert response.status_code == 404, (method, path)
    for path in ("/ws?token=t", "/docs", "/openapi.json"):
        assert client.get(path).status_code == 404
    assert engine.calls == []


def test_search_request_and_vote(engine, songs):
    changes = []
    app = lan(engine, changed=lambda: changes.append(1))
    ann, bo, cy = phone(app, "10.0.0.1"), phone(app, "10.0.0.2"), phone(app, "10.0.0.3")
    found = ann.get("/api/search", params={"q": "song 2"}).json()
    assert found == [{"id": ID, "title": "Song 2", "artist": "Artist", "duration_s": 180.0}]

    first = ann.post("/api/request", json={"track_id": ID, "name": "Ann"}).json()
    second = bo.post("/api/request", json={"track_id": songs[2].id, "name": "Bo"}).json()
    assert (first["position"], second["position"]) == (1, 2)
    vote = {"request_id": second["request_id"]}
    assert bo.post("/api/vote", json=vote).json()["votes"] == 0  # your own
    assert cy.post("/api/vote", json=vote).json() == {**second, "votes": 1, "position": 1}
    assert cy.post("/api/vote", json=vote).json()["votes"] == 1  # once each
    again = cy.post("/api/request", json={"track_id": ID, "name": "Cy"}).json()
    assert again["request_id"] == first["request_id"] and again["votes"] == 1
    assert [c for c in engine.calls if c[0] == "queue"] == [
        ("queue", ID, "end"),
        ("queue", songs[2].id, "end"),
    ]
    assert changes

    RequestDesk().mark_played(songs[2].id)
    assert [r.status for r in songs.requests] == ["queued", "played"]
    assert cy.post("/api/vote", json=vote).status_code == 404
    missing = {"track_id": "f" * 16, "name": ""}
    assert ann.post("/api/request", json=missing).status_code == 404


def test_nothing_private_reaches_a_phone(engine, songs):
    app = lan(engine)
    client = TestClient(app)
    client.post("/api/request", json={"track_id": songs[0].id, "name": "<b>bad</b>"})
    pages = [
        client.get("/"),
        client.get("/api/search"),
        client.post("/api/request", json={"track_id": "nope"}),
        client.post("/api/request", json={"track_id": ID, "name": "n" * 41}),
    ]
    for response in pages:
        assert "Secret Music" not in response.text and ".opus" not in response.text
        assert "Bearer" not in response.text
    home = pages[0].text
    assert "<img src=x" not in home and "<b>bad</b>" not in home and "<script>x" not in home
    assert "&lt;img src=x onerror=alert(1)&gt; &quot;Quoted&quot; __WAITING__" in home
    assert "&lt;b&gt;bad&lt;/b&gt;" in home
    assert "default-src 'none'" in pages[0].headers["content-security-policy"]
    assert "access-control-allow-origin" not in client.get("/", headers={"Origin": "null"}).headers


def test_other_sites_and_huge_bodies_are_refused(engine, songs):
    client = TestClient(lan(engine))
    form = client.post(
        "/api/request",
        content=f'{{"track_id":"{ID}","name":""}}',
        headers={"Content-Type": "text/plain"},
    )
    assert form.status_code == 415
    assert client.post("/api/request", json={"name": "x" * 10_000}).status_code == 413
    assert engine.calls == []


def test_rate_limit_is_ten_a_minute_per_phone(engine, songs):
    now = [0.0]
    app = lan(engine, limiter=RateLimiter(clock=lambda: now[0]))
    ann, bo = phone(app, "10.0.0.1"), phone(app, "10.0.0.2")
    assert [ann.get("/api/search").status_code for _ in range(10)] == [200] * 10
    blocked = ann.post("/api/request", json={"track_id": ID, "name": "Ann"})
    assert blocked.status_code == 429 and blocked.headers["retry-after"] == "61"
    spoofed = ann.get("/", headers={"X-Forwarded-For": "1.2.3.4"})
    assert spoofed.status_code == 429
    assert bo.get("/api/search").status_code == 200
    assert engine.calls == []
    now[0] = 60.0
    assert ann.get("/api/search").status_code == 200


def test_requests_live_in_the_library(engine, songs):
    TestClient(lan(engine)).post("/api/request", json={"track_id": ID, "name": "Ann"})
    home = TestClient(lan(engine)).get("/").text  # a fresh server, the same library
    assert "asked by Ann" in home


def test_a_request_the_engine_refuses_is_rejected(engine, songs):
    def refuse(track_id, at, *, source="auto", votes=0):
        raise LookupError(track_id)

    engine.queue = refuse
    client = TestClient(lan(engine))
    response = client.post("/api/request", json={"track_id": ID, "name": "Ann"})
    assert response.status_code == 409
    assert [r.status for r in songs.requests] == ["rejected"]


def test_no_lock_is_held_while_calling_the_engine_or_library(engine, songs, monkeypatch):
    desk = RequestDesk()
    checked = []

    def unlocked(wrapped):
        def call(*args, **kwargs):
            assert not desk._lock.locked()
            checked.append(wrapped)
            return wrapped(*args)

        return call

    for name in ("tracks", "track", "requests", "add_request", "vote", "set_request_status"):
        real = getattr(dj.brain.Library, name)
        monkeypatch.setattr(dj.brain.Library, name, unlocked(real))

    def queue(track_id, at, *, source="auto", votes=0):
        # What a real engine may do: tell subscribers from another thread and wait for it.
        other = threading.Thread(target=desk.waiting, daemon=True)
        other.start()
        other.join(2)
        assert not other.is_alive(), "deadlock"

    engine.queue = unlocked(queue)
    client = TestClient(lan(engine, desk))
    assert client.post("/api/request", json={"track_id": ID, "name": "Ann"}).json()["votes"] == 0
    assert client.get("/").status_code == 200
    desk.mark_played(ID)
    desk.ask(engine, songs[2], "Bo", "10.0.0.3")
    desk.vote("r1", "10.0.0.9")
    assert checked


def test_stubs_answer_501_without_detail(songs, unbuilt):
    client = TestClient(lan(unbuilt))
    response = client.post("/api/request", json={"track_id": ID, "name": "Ann"})
    assert response.status_code == 501 and "job" not in response.text
    assert [r.status for r in songs.requests] == ["rejected"]


def test_search_an_empty_library(engine):
    client = TestClient(lan(engine))
    response = client.get("/api/search")
    assert (response.status_code, response.json()) == (200, [])
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("path", ["/", "/api/search"])
def test_listener_serves_over_a_socket(engine, songs, path):
    from urllib.request import urlopen

    listener = LanListener("127.0.0.1", 0)
    listener.bind()
    listener.start(lan(engine))
    try:
        with urlopen(f"http://127.0.0.1:{listener.port}{path}", timeout=5) as response:
            assert response.status == 200
    finally:
        listener.stop()


def test_notification_failure_keeps_success(engine, songs):
    def broken():
        raise RuntimeError("state unavailable")

    app = lan(engine, changed=broken)
    ann, bo = phone(app, "10.0.0.1"), phone(app, "10.0.0.2")
    reply = ann.post("/api/request", json={"track_id": ID, "name": "Ann"})
    assert reply.status_code == 200 and len(engine.calls) == 1
    vote = bo.post("/api/vote", json={"request_id": reply.json()["request_id"]})
    assert vote.status_code == 200 and vote.json()["votes"] == 1


def test_unaccepted_request_is_hidden(engine, songs):
    app = lan(engine)
    ann, bo = phone(app, "10.0.0.1"), phone(app, "10.0.0.2")
    observed = []

    def refuse(track_id, at, *, source="auto", votes=0):
        observed.append("asked by Ann" in bo.get("/").text)
        observed.append(bo.post("/api/vote", json={"request_id": "r0"}).status_code)
        raise LookupError(track_id)

    engine.queue = refuse
    assert ann.post("/api/request", json={"track_id": ID, "name": "Ann"}).status_code == 409
    assert observed == [False, 404]
    assert songs.requests[0].votes == 0


def test_shared_address_votes_and_limit(engine, songs):
    app = lan(engine, limiter=RateLimiter(limit=6))
    ann, bo = phone(app, "10.0.0.1"), phone(app, "10.0.0.1")
    home = ann.get("/")
    bo.get("/")
    vote = {"request_id": ann.post("/api/request", json={"track_id": ID, "name": "Ann"}).json()["request_id"]}
    assert bo.post("/api/vote", json=vote).json()["votes"] == 1
    assert "httponly" in home.headers["set-cookie"].lower()
    assert "samesite=lax" in home.headers["set-cookie"].lower()
    bo.get("/")
    assert bo.post("/api/vote", json=vote).json()["votes"] == 1
    bo.cookies.clear()
    assert bo.get("/").status_code == 429


def test_a_started_song_is_not_left_waiting(engine, songs, now_playing):
    """The engine may start a song before its queue() call has returned."""
    app = create_app(engine, "t")
    engine.queue = lambda track_id, at, **kwargs: engine.emit(now_playing(songs[1]))
    client = phone(lan(engine, app.state.desk), "10.0.0.1")
    assert client.post("/api/request", json={"track_id": ID, "name": "Ann"}).json()["position"] == 0
    assert songs.requests[0].status == "played"


def test_refused_request_stays_hidden(engine, songs, monkeypatch):
    def refuse(track_id, at, *, source="auto", votes=0):
        raise LookupError(track_id)

    def cannot(self, request_id, status):
        raise OSError("database is locked")

    engine.queue = refuse
    monkeypatch.setattr(dj.brain.Library, "set_request_status", cannot)
    client = TestClient(lan(engine), raise_server_exceptions=False)
    client.post("/api/request", json={"track_id": ID, "name": "Ann"})
    assert songs.requests[0].status == "queued"  # the library couldn't be told
    assert "asked by Ann" not in client.get("/").text
    assert client.post("/api/vote", json={"request_id": "r0"}).status_code == 404


def test_unreadable_list_after_commit_keeps_success(engine, songs, monkeypatch):
    def cannot(self):
        raise OSError("database is locked")

    def accept(track_id, at, *, source="auto", votes=0):
        monkeypatch.setattr(dj.brain.Library, "requests", cannot)

    engine.queue = accept
    reply = phone(lan(engine), "10.0.0.1").post("/api/request", json={"track_id": ID, "name": "Ann"})
    assert reply.status_code == 200 and reply.json()["position"] == 0
