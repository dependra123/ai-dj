"""lyric_word over the WebSocket, on made-up words."""

from fastapi.testclient import TestClient

from dj.contracts import LyricResetEvent, LyricWordEvent
from dj.server import create_app


def word(text: str, start_ms: float, **extra) -> LyricWordEvent:
    return LyricWordEvent.model_validate(
        {
            "type": "lyric_word", "track_id": "0000000000000001", "line_id": "a", "word": text,
            "start_ms": start_ms, "end_ms": start_ms + 500, "title": False, "hook": False, "echo": False,
            **extra,
        }
    )  # fmt: skip


def test_a_new_client_gets_the_words_still_to_come_and_none_that_were_reset(engine):
    app = create_app(engine, "t")
    soon = engine.engine_ms() + 60_000
    engine.emit(word("gone", soon))
    engine.emit(LyricResetEvent(type="lyric_reset"))
    engine.emit(word("zumei", soon, repeat_index=1))
    engine.emit(word("brolt", soon + 600))
    with TestClient(app).websocket_connect("/ws?token=t") as ws:
        got = [ws.receive_json() for _ in range(5)]
    assert [e["type"] for e in got] == ["hello", "clock", "queue", "lyric_word", "lyric_word"]
    assert [e["word"] for e in got[3:]] == ["zumei", "brolt"]
    assert got[3]["repeat_index"] == 1
    assert "punch" not in got[3] and "repeat_index" not in got[4]


def test_words_and_resets_reach_a_connected_client(engine):
    with TestClient(create_app(engine, "t")).websocket_connect("/ws?token=t") as ws:
        for _ in range(3):
            ws.receive_json()
        engine.emit(word("zumei", engine.engine_ms() + 1000))
        engine.emit(LyricResetEvent(type="lyric_reset"))
        first, second = ws.receive_json(), ws.receive_json()
    assert (first["type"], second) == ("lyric_word", {"type": "lyric_reset"})
