import json
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

import dj.analysis
import dj.art
import dj.brain
from dj.config import ENGINE_DIR, load_config
from dj.contracts import (
    MatchReport,
    NextUpEvent,
    PlannedTransition,
    PlaylistImport,
    QueueItem,
)
from dj.engine import Engine
from dj.server import create_app, serve
from dj.server.book import RequestDesk
from dj.server.lan import LanListener

GOOD = {"Authorization": "Bearer t"}
ORIGIN = "http://localhost:5173"
ID = "0000000000000002"


def client_for(engine, **kwargs):
    return TestClient(create_app(engine, "t", **kwargs))


def test_every_route_rejects_a_bad_token(engine):
    app = create_app(engine, "t")
    client = TestClient(app)
    paths = app.openapi()["paths"]  # every HTTP route, whether or not the schema is served
    assert sum(map(len, paths.values())) == 17
    for path, methods in paths.items():
        for method in methods:
            url = path.replace("{track_id}", ID)
            for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "t"}):
                response = client.request(method.upper(), url, headers=headers, json={})
                assert response.status_code == 401, (method, path, headers)
    assert client.get("/nothing").status_code == 401
    assert engine.calls == []


def test_cors_for_the_app_but_not_for_other_sites(engine):
    client = client_for(engine)
    for origin in (ORIGIN, "http://127.0.0.1:41000", "null"):
        preflight = {"Origin": origin, "Access-Control-Request-Method": "POST"}
        response = client.options("/play", headers=preflight)
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        denied = client.get("/state", headers={"Origin": origin})
        assert denied.status_code == 401
        assert denied.headers["access-control-allow-origin"] == origin
    other = client.get("/state", headers={"Origin": "https://example.com", **GOOD})
    assert "access-control-allow-origin" not in other.headers


def test_controls_reach_the_engine(engine):
    client = client_for(engine)
    posts = [
        ("/play", None),
        ("/pause", None),
        ("/skip", None),
        ("/go-crazy", None),
        ("/lock", {"locked": True}),
        ("/chaos", {"level": 3}),
        ("/queue", {"track_id": ID, "at": "next"}),
        ("/grid", {"track_id": ID, "offset_s": -0.01, "downbeat_index": 2}),
    ]
    for path, body in posts:
        response = client.post(path, headers=GOOD, json=body)
        assert response.json() == {"ok": True}, path
    assert engine.calls == [
        ("play",),
        ("pause",),
        ("skip",),
        ("go_crazy",),
        ("lock", True),
        ("chaos", 3),
        ("queue", ID, "next"),
        ("grid", ID, -0.01, 2),
    ]
    assert client.post("/chaos", headers=GOOD, json={"level": 4}).status_code == 422
    assert client.post("/queue", headers=GOOD, json={"track_id": "x", "at": "next"}).status_code == 422
    assert client.post("/lock", headers=GOOD, json={}).status_code == 422


def test_stubs_answer_501(monkeypatch):
    client = client_for(Engine(load_config()))
    for path in ("/play", "/pause", "/skip", "/go-crazy"):
        response = client.post(path, headers=GOOD)
        assert response.status_code == 501, path
        assert "job B" in response.json()["detail"]


def test_real_empty_library():
    client = client_for(Engine(load_config()))
    assert client.get("/tracks", headers=GOOD).json() == []
    assert client.get(f"/tracks/{ID}", headers=GOOD).status_code == 404


def test_tracks_and_detail(engine, songs, monkeypatch):
    monkeypatch.setattr(dj.art, "extract_cover", lambda path: None)
    client = client_for(engine)
    listing = client.get("/tracks", headers=GOOD, params={"q": "song 2"}).json()
    assert [x["track"]["id"] for x in listing] == [ID]
    assert listing[0]["palette"] is None
    detail = client.get(f"/tracks/{ID}", headers=GOOD).json()
    assert detail["track"]["title"] == "Song 2"
    assert detail["analysis"] is detail["waveform"] is None
    assert detail["palette"]["track_id"] == ID  # no cover: the art module's default

    cache = load_config().track_cache(ID)
    cache.mkdir(parents=True)
    version = dj.analysis.ANALYSIS_VERSION
    wave = {"track_id": ID, "version": version, "duration_s": 1.0, "peaks": [0.5], "low": [0.1]}
    (cache / "waveform.json").write_text(json.dumps(wave))
    (cache / "analysis.json").write_text("{broken")
    detail = client.get(f"/tracks/{ID}", headers=GOOD).json()
    assert detail["waveform"] == wave
    assert detail["analysis"] is None
    assert client.get("/tracks/ffffffffffffffff", headers=GOOD).status_code == 404
    assert client.get("/tracks/..%5C..", headers=GOOD).status_code == 404


def test_cover(engine, songs, monkeypatch):
    client = client_for(engine)
    monkeypatch.setattr(dj.art, "extract_cover", lambda path: None)
    assert client.get(f"/tracks/{ID}/cover", headers=GOOD).status_code == 404
    cache = load_config().track_cache(ID)
    cache.mkdir(parents=True)
    (cache / "cover.jpg").write_bytes(b"\xff\xd8jpeg")
    response = client.get(f"/tracks/{ID}/cover", headers=GOOD)
    assert response.content == b"\xff\xd8jpeg"
    assert response.headers["content-type"] == "image/jpeg"


def test_playlist(engine, monkeypatch):
    imported = PlaylistImport(
        playlist_id="p", name="Mine", imported_at=datetime.now(UTC).isoformat(), items=[]
    )
    report = MatchReport(playlist_id="p", matched=[], fuzzy=[], missing=[])
    monkeypatch.setattr(dj.brain, "import_playlist", lambda url: imported)
    monkeypatch.setattr(dj.brain, "match_playlist", lambda playlist_id: report)
    monkeypatch.setattr(dj.brain, "confirm_match", lambda playlist_id, position, accept: report)
    client = client_for(engine)
    result = client.post("/playlist/import", headers=GOOD, json={"url": "abc"}).json()
    assert set(result) == {"import", "report"}
    assert result["import"]["name"] == "Mine"
    body = {"playlist_id": "p", "position": 0, "accept": True}
    assert client.post("/playlist/confirm", headers=GOOD, json=body).json() == report.model_dump()

    def offline(url):
        raise ConnectionError("no network")

    monkeypatch.setattr(dj.brain, "import_playlist", offline)
    assert client.post("/playlist/import", headers=GOOD, json={"url": "abc"}).status_code == 502


def test_new_library_is_reported(engine, tmp_path):
    changes = []
    folder = tmp_path / "songs"
    client = client_for(engine, on_library_changed=changes.append)
    client.post("/library", headers=GOOD, json={"path": str(folder)})  # not there yet
    assert changes == []
    folder.mkdir()
    client.post("/library", headers=GOOD, json={"path": str(folder)})
    assert changes == [folder]

    def broken(path):
        raise RuntimeError("boom")

    client = client_for(engine, on_library_changed=broken)
    assert client.post("/library", headers=GOOD, json={"path": str(folder)}).status_code == 200


def test_engine_failure_is_readable_from_the_app(engine):
    def boom():
        raise RuntimeError("audio device unplugged")

    engine.play = boom
    response = client_for(engine).post("/play", headers={**GOOD, "Origin": ORIGIN})
    assert response.status_code == 500
    assert "audio device unplugged" in response.json()["detail"]
    assert response.headers["access-control-allow-origin"] == ORIGIN


def test_palette_file_and_its_vibe_are_used(engine, songs, monkeypatch, now_playing):
    def not_again(cover):
        raise AssertionError("cached, so never worked out again")

    monkeypatch.setattr(dj.art, "palette", not_again)
    now = now_playing(songs[1])
    cache = load_config().track_cache(ID)
    cache.mkdir(parents=True)
    version = dj.art.PALETTE_VERSION
    saved = {"version": version, "palette": now.palette.model_dump(), "vibe": now.vibe.model_dump()}
    saved["palette"]["version"] = version
    (cache / "palette.json").write_text(json.dumps(saved))
    client = client_for(engine)
    detail = client.get(f"/tracks/{ID}", headers=GOOD).json()
    assert (detail["palette"], detail["vibe"]) == (saved["palette"], saved["vibe"])
    listing = client.get("/tracks", headers=GOOD, params={"q": "song 2"}).json()
    assert listing[0]["palette"] == saved["palette"]


def test_cover_on_a_missing_drive_is_404(engine, songs, monkeypatch):
    def gone(path):
        raise OSError(21, "The device is not ready")

    monkeypatch.setattr(dj.art, "extract_cover", gone)
    assert client_for(engine).get(f"/tracks/{ID}/cover", headers=GOOD).status_code == 404


def test_requests_show_on_the_queue_until_played(engine, songs, now_playing):
    app = create_app(engine, "t")
    client = TestClient(app)
    engine.items = [QueueItem(track=songs[1], source="auto", votes=0)]
    RequestDesk().ask(engine, songs[1], "Sam", "phone")
    assert client.get("/state", headers=GOOD).json()["queue"][0]["source"] == "request"
    engine.emit(now_playing(songs[1]))
    assert [r.status for r in songs.requests] == ["played"]
    assert client.get("/state", headers=GOOD).json()["queue"][0]["source"] == "auto"
    RequestDesk().ask(engine, songs[1], "Sam", "phone")
    engine.emit(now_playing(songs[1]))  # the same song reported again
    assert [r.status for r in songs.requests] == ["played", "queued"]


def test_qr(engine):
    lan = LanListener("127.0.0.1", 0)
    lan.bind()
    lan.url = lambda: "http://192.168.0.2:8765/"
    response = client_for(engine, lan=lan).get("/api/qr", headers=GOOD)
    assert response.content.startswith(b"\x89PNG")
    lan.stop()


def test_taken_port_is_reported_not_fatal(engine):
    first = LanListener("127.0.0.1", 0)
    first.bind()
    second = LanListener("127.0.0.1", first.port)
    second.bind()
    assert second.error and str(first.port) in second.error
    app = create_app(engine, "t", lan=second)
    app.state.events.lan_error = second.error
    client = TestClient(app)
    qr = client.get("/api/qr", headers=GOOD)
    assert qr.status_code == 503 and "port" in qr.json()["detail"]
    assert client.get("/state", headers=GOOD).status_code == 200
    with client.websocket_connect("/ws?token=t") as ws:
        events = [ws.receive_json() for _ in range(4)]
    assert events[-1]["code"] == "lan_unavailable"
    first.stop()


SERVE = """
import sys
from dj.server import serve
from dj.server.lan import LanListener
heavy = {"torch", "librosa", "demucs", "beat_this", "faster_whisper", "PIL", "qrcode", "ytmusicapi"}
assert not heavy & set(sys.modules), heavy & set(sys.modules)
serve(0, "t", exit_with_parent=True, lan=LanListener("127.0.0.1", 0))
"""


def test_serve_prints_ready_first_and_quits_with_its_parent():
    child = subprocess.Popen(
        [sys.executable, "-c", SERVE], cwd=ENGINE_DIR, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    watchdog = threading.Timer(20, child.kill)
    watchdog.start()
    try:
        first = child.stdout.readline().decode().strip()
        assert first.startswith("READY "), first
        time.sleep(0.2)
        child.stdin.close()
        assert child.wait(10) == 0
    finally:
        watchdog.cancel()
        child.kill()


def test_blank_token_refused(engine):
    for token in ("", " \t"):
        with pytest.raises(ValueError, match="token"):
            create_app(engine, token)
    lan = LanListener("127.0.0.1", 0)
    with pytest.raises(ValueError, match="token"):
        serve(0, " ", engine=engine, lan=lan)
    assert lan.url() is None, "nothing was bound"


def test_grid_outside_the_beats(engine):
    def outside(track_id, offset_s, downbeat_index):
        raise ValueError(f"beat {downbeat_index} is outside the grid")

    engine.nudge_grid = outside
    body = {"track_id": ID, "offset_s": 0.0, "downbeat_index": 9999}
    response = client_for(engine).post("/grid", headers=GOOD, json=body)
    assert response.status_code == 422
    assert "beat 9999 is outside the grid" in response.json()["detail"]


def test_cache_versions(engine, songs, now_playing, monkeypatch):
    import dj.analysis

    track = songs[1]
    now = now_playing(track)
    cache = load_config().track_cache(ID)
    cache.mkdir(parents=True)
    palette = now.palette.model_dump()
    palette["version"] = 0
    saved = {"version": 0, "palette": palette, "vibe": now.vibe.model_dump()}
    (cache / "palette.json").write_text(json.dumps(saved))
    wave = {"track_id": ID, "version": 0, "duration_s": 1, "peaks": [0.5], "low": [0.1]}
    (cache / "waveform.json").write_text(json.dumps(wave))
    fixture = ENGINE_DIR.parent / "contracts/fixtures/analysis_click120.json"
    analysis = dict(json.loads(fixture.read_bytes()), track_id=ID, version=0)
    (cache / "analysis.json").write_text(json.dumps(analysis))
    monkeypatch.setattr(dj.art, "extract_cover", lambda path: None)
    client = client_for(engine)
    detail = client.get(f"/tracks/{ID}", headers=GOOD).json()
    assert client.get("/tracks?q=song%202", headers=GOOD).json()[0]["palette"] is None
    assert detail["analysis"] is detail["waveform"] is None
    assert detail["palette"] is None or detail["palette"]["version"] == dj.art.PALETTE_VERSION
    monkeypatch.delattr(dj.analysis, "ANALYSIS_VERSION", raising=False)
    monkeypatch.delattr(dj.art, "PALETTE_VERSION", raising=False)
    detail = client.get(f"/tracks/{ID}", headers=GOOD).json()
    assert all(detail[k] is not None for k in ("analysis", "waveform", "palette"))


def test_replay_on_other_deck(engine, songs, now_playing):
    app = create_app(engine, "t")
    now = now_playing(songs[1])
    engine.emit(now)
    app.state.desk.ask(engine, songs[1], "Sam", "phone")
    upcoming = NextUpEvent(
        type="next_up",
        track=songs[2],
        palette=now.palette,
        transition=PlannedTransition(
            from_id=songs[1].id, to_id=songs[2].id, transition="drop", out_at_s=1, in_at_s=1, bars=8,
            stretch_ratio=1, tier="clean", reason="test",
        ),
        starts_in_s=42,
    )  # fmt: skip
    engine.emit(upcoming)
    engine.emit(now)  # the engine saying it again
    assert songs.requests[0].status == "queued"
    assert app.state.events.next_up is not None, "a repeat must not clear the plan"
    engine.emit(now.model_copy(update={"deck": "b"}))  # the same song, started again
    assert songs.requests[0].status == "played"
    assert app.state.events.next_up is None

