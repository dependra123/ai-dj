import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dj.config import load_config
from dj.engine import Engine
from dj.server import create_app

GOOD = {"Authorization": "Bearer t"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / ".env"))
    monkeypatch.delenv("DJ_LIBRARY", raising=False)
    return TestClient(create_app(Engine(load_config()), "t"))


def test_state_needs_the_token(client):
    assert client.get("/state").status_code == 401
    assert client.get("/state", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/state", headers=GOOD).json()["playing"] is False


def test_library_can_be_changed(client, tmp_path):
    assert client.get("/library", headers=GOOD).json()["status"] == "unset"
    folder = tmp_path / "my songs"
    missing = client.post("/library", headers=GOOD, json={"path": str(folder)}).json()
    assert missing["status"] == "missing"
    assert client.get("/library", headers=GOOD).json()["status"] == "unset"
    folder.mkdir()
    (folder / "a.opus").write_bytes(b"x")
    assert client.post("/library", headers=GOOD, json={"path": str(folder)}).json()["audio_files"] == 1
    assert client.get("/library", headers=GOOD).json()["path"] == str(folder)


def test_websocket(client):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws?token=nope") as ws:
        ws.receive_json()
    with client.websocket_connect("/ws?token=t") as ws:
        assert ws.receive_json()["type"] == "hello"
        assert ws.receive_json()["type"] == "clock"
