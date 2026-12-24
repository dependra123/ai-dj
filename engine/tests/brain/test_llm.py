"""The LLM clients against a fake server on this computer. No real API is ever called."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from dj.brain import gemini, llm

KEY = "sk-test-not-a-real-key"
MODELS = {
    "data": [
        {"id": "moonshot-v1-8k", "created": 99},
        {"id": "kimi-k2-0905-preview", "created": 5},
        {"id": "kimi-k2.5", "created": 3},
        {"id": "kimi-k2-thinking", "created": 9},
        {"id": "kimi-latest", "created": 100},
    ]
}


def answer(content: str = "{}", finish: str = "stop") -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }


class Fake:
    def __init__(self) -> None:
        self.replies: list[tuple[int, dict[str, Any]]] = []
        self.seen: list[tuple[str, str, dict[str, Any] | None]] = []  # path, auth, body
        self.url = ""
        self.slept: list[float] = []

    def client(self, tmp_path: Path, **kwargs: Any) -> llm.Client:
        now = [0.0]

        def sleep(seconds: float) -> None:
            self.slept.append(seconds)
            now[0] += seconds

        settings = llm.Settings(key=KEY, base_url=self.url)
        return llm.Client(settings, tmp_path / "usage.log", sleep=sleep, clock=lambda: now[0], **kwargs)


@pytest.fixture
def fake() -> Iterator[Fake]:
    state = Fake()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            state.seen.append((self.path, self.headers.get("Authorization", ""), body))
            status, data = state.replies.pop(0)
            payload = json.dumps(data).encode()
            self.send_response(status)
            if status == 302:
                self.send_header("Location", state.url + "/elsewhere")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_POST = do_GET

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}/v1"
    yield state
    server.shutdown()
    server.server_close()


def test_picks_current_k2_and_waits_between_calls(fake: Fake, tmp_path: Path) -> None:
    fake.replies = [(200, MODELS), (200, answer('{"a": 1}'))]
    client = fake.client(tmp_path)
    model = client.model()
    assert model == "kimi-k2.5"
    reply = client.chat(model, "system", "user")
    assert (reply.text, reply.tokens) == ('{"a": 1}', 120)
    assert fake.slept == [llm.GAP_S]
    assert [x[0] for x in fake.seen] == ["/v1/models", "/v1/chat/completions"]
    assert all(x[1] == f"Bearer {KEY}" for x in fake.seen)
    body = fake.seen[1][2]
    assert body and body["thinking"] == {"type": "disabled"} and "temperature" not in body
    assert client.usage.today() == 120
    assert KEY not in (tmp_path / "usage.log").read_text()
    assert KEY not in repr(llm.Settings(key=KEY))


def test_model_choice() -> None:
    assert llm.pick_model(MODELS["data"], "kimi-latest") == "kimi-latest"
    assert llm.pick_model(MODELS["data"], "moonshot") == "moonshot-v1-8k"
    newest = [{"id": "kimi-k2-0711-preview", "created": 1}, {"id": "kimi-k2-0905-preview", "created": 2}]
    assert llm.pick_model(newest) == "kimi-k2-0905-preview"
    with pytest.raises(llm.LLMStop, match="no model matching"):
        llm.pick_model([{"id": "other"}])


def test_backs_off_on_429_then_gives_up(fake: Fake, tmp_path: Path) -> None:
    limited = (429, {"error": {"type": "rate_limit_reached_error", "message": "slow down"}})
    fake.replies = [limited, limited, (200, answer())]
    assert fake.client(tmp_path).chat("m", "s", "u").tokens == 120
    assert [s for s in fake.slept if s] == [21.0, 42.0]
    fake.replies = [limited] * 5
    with pytest.raises(llm.LLMStop, match="rate limited"):
        fake.client(tmp_path).chat("m", "s", "u")
    assert not fake.replies


@pytest.mark.parametrize(
    ("status", "kind", "said"),
    [
        (429, "exceeded_current_quota_error", "Insufficient balance"),
        (402, "x", "Insufficient balance"),
        (401, "invalid_authentication_error", "refused"),
    ],
)
def test_stops_at_once_and_hides_the_key(
    fake: Fake, tmp_path: Path, status: int, kind: str, said: str
) -> None:
    fake.replies = [(status, {"error": {"type": kind, "message": f"bad {KEY}"}})]
    with pytest.raises(llm.LLMStop, match=said) as caught:
        fake.client(tmp_path).chat("m", "s", "u")
    assert KEY not in str(caught.value) and len(fake.seen) == 1


def test_one_request_failures(fake: Fake, tmp_path: Path) -> None:
    fake.replies = [(500, {}), (200, answer(finish="length")), (302, {})]
    client = fake.client(tmp_path)
    for said in ("HTTP 500", "cut off", "HTTP 302"):
        with pytest.raises(llm.LLMError, match=said):
            client.chat("m", "s", "u")
    assert len(fake.seen) == 3  # the redirect was not followed


def test_daily_limit(fake: Fake, tmp_path: Path) -> None:
    client = fake.client(tmp_path, day_tokens=5000)
    client.usage.add("m", 4000, 0, 4000)
    with pytest.raises(llm.LLMStop, match="Daily limit"):
        client.chat("m", "s", "u")
    assert not fake.seen


def test_key_and_url_checks(tmp_path: Path) -> None:
    with pytest.raises(llm.LLMStop, match="No TAG_LLM_KEY") as caught:
        llm.Client(llm.Settings(), tmp_path / "u.log")
    assert "\n" not in str(caught.value)
    with pytest.raises(llm.LLMStop, match="https"):
        llm.Client(llm.Settings(key=KEY, base_url="http://example.com/v1"), tmp_path / "u.log")


def test_env_from_a_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DJ_LLM_ENV", "TAG_BACKEND", "TAG_LLM", "LIVE_LLM", "TAG_LLM_KEY", "TAG_LLM_BASE_URL",
                 "KIMI_LLM_KEY", "KIMI_LLM_BASE_URL", "GEMINI_36_FLASH_RPD"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    main, tree = tmp_path / "main", tmp_path / "main" / ".worktrees" / "p"
    tree.mkdir(parents=True)
    (tree / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'p'}\n")
    (main / ".env").write_text(
        "TAG_LLM_KEY='abc'\nTAG_LLM=kimi-k2\nKIMI_LLM_KEY=moon\nGEMINI_36_FLASH_RPD=7\n"
    )
    found = llm.load_settings(tree)
    assert (found.backend, found.key, found.base_url) == ("gemini", "abc", llm.DEFAULT_BASE_URL)
    assert found.limits[llm.PAIR_MODEL] == llm.Limits(5, 250_000, 7)
    assert found.limits[llm.PASS1_MODELS[1]] == llm.Limits(15, 250_000, 500)
    monkeypatch.setenv("TAG_BACKEND", "kimi")
    kimi = llm.load_settings(tree)
    assert (kimi.key, kimi.tag_llm, kimi.base_url) == ("moon", "kimi-k2", llm.KIMI_BASE_URL)
    assert llm.load_settings(tree, backend="gemini").key == "abc"
    monkeypatch.setenv("DJ_LLM_ENV", str(tmp_path / "none"))
    assert llm.load_settings(tree).key == ""


LITE = llm.PASS1_MODELS[0]
NOON = datetime(2026, 12, 24, 20, tzinfo=UTC)


def client(server: Fake, tmp_path: Path, lite: llm.Limits | None = None) -> gemini.Gemini:
    now = [0.0]

    def sleep(seconds: float) -> None:
        server.slept.append(seconds)
        now[0] += seconds

    settings = llm.Settings(key=KEY, base_url=server.url)
    if lite:
        settings.limits[LITE] = lite
    return gemini.Gemini(settings, tmp_path, sleep=sleep, clock=lambda: now[0], now=lambda: NOON)


def limited(quota: str = "PerMinute") -> tuple[int, Any]:
    details = [{"violations": [{"quotaId": f"Requests{quota}PerModel"}]}, {"retryDelay": "19s"}]
    return 429, [{"error": {"code": 429, "message": f"slow {KEY}", "details": details}}]


def test_pacific_midnight() -> None:
    assert gemini.pacific_day(datetime(2026, 12, 24, 7, 59, tzinfo=UTC)) == date(2026, 12, 23)
    assert gemini.next_reset(NOON) == datetime(2026, 12, 25, 8, tzinfo=UTC)
    assert gemini.next_reset(datetime(2026, 7, 1, 12, tzinfo=UTC)) == datetime(2026, 7, 2, 7, tzinfo=UTC)
    # the days the clocks change: midnight still has the old offset
    assert gemini.next_reset(datetime(2026, 3, 7, 20, tzinfo=UTC)) == datetime(2026, 3, 8, 8, tzinfo=UTC)
    assert gemini.next_reset(datetime(2026, 10, 31, 20, tzinfo=UTC)) == datetime(2026, 11, 1, 7, tzinfo=UTC)


def test_budget_stops_at_90_percent_and_resets(tmp_path: Path) -> None:
    now = [NOON]
    budget = gemini.Budget(tmp_path / "usage.json", lambda: now[0])
    for _ in range(9):
        budget.take("m", 10)
    with pytest.raises(llm.ModelStop, match="9 of 9 requests.*midnight Pacific"):
        budget.take("m", 10)
    budget.take("other", 10)
    now[0] = datetime(2026, 12, 25, 8, 1, tzinfo=UTC)
    budget.take("m", 10)
    assert budget.today().models["m"].requests == 1


def test_limiter_keeps_80_percent() -> None:
    now, slept = [0.0], []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    limiter = gemini.Limiter(llm.Limits(5, 1000, 20), sleep=sleep, clock=lambda: now[0])
    for _ in range(4):
        limiter.acquire(10)
    assert not slept
    limiter.acquire(10)
    assert slept == [60.0]
    limiter.acquire(700)
    limiter.acquire(700)  # over 800 together
    assert slept == [60.0, 60.0]


def test_waits_what_the_429_says(fake: Fake, tmp_path: Path) -> None:
    fake.replies = [limited(), (200, answer('{"a": 1}'))]
    client_ = client(fake, tmp_path)
    assert client_.chat(LITE, "s", "u") == llm.Reply('{"a": 1}', 120)
    assert fake.slept == [19.0]
    count = client_.budget.today().models[LITE]
    assert (count.requests, count.tokens) == (2, 120)
    assert fake.seen[0][0] == "/v1/chat/completions" and fake.seen[0][1] == f"Bearer {KEY}"
    fake.replies = [limited()] * 4
    with pytest.raises(llm.ModelStop, match="after 3 retries") as caught:
        client_.chat(LITE, "s", "u")
    assert not fake.replies and KEY not in str(caught.value)


def test_server_errors_are_retried_with_growing_waits(fake: Fake, tmp_path: Path) -> None:
    fake.replies = [(500, {}), limited(), (503, {}), (200, answer())]
    client_ = client(fake, tmp_path)
    assert client_.chat(LITE, "s", "u").tokens == 120
    assert fake.slept == [10.0, 19.0, 30.0]
    assert client_.budget.today().models[LITE].requests == 4
    fake.slept.clear()
    fake.replies = [(502, {}), (503, {}), (504, {}), (503, {})]
    with pytest.raises(llm.LLMError, match="HTTP 503"):
        client_.chat(LITE, "s", "u")
    assert not fake.replies and fake.slept == [10.0, 30.0, 60.0]
    assert client_.budget.today().models[LITE].requests == 8


def test_the_count_moves_to_the_data_folder(tmp_path: Path) -> None:
    now = lambda: NOON  # noqa: E731
    old, new = tmp_path / "logs.json", tmp_path / "data.json"
    before = gemini.Budget(old, now)
    before.take("m", 500)
    before.take("m", 500)
    kept = old.read_bytes()
    budget = gemini.Budget(new, now, old)
    assert budget.today().models["m"].requests == 2
    budget.take("m", 500)
    assert gemini.Budget(new, now).today().models["m"].requests == 3
    assert gemini.Budget(new, now, old).today().models["m"].requests == 3  # not added twice
    assert old.read_bytes() == kept


def test_daily_quota_and_budget_send_nothing_more(fake: Fake, tmp_path: Path) -> None:
    fake.replies = [limited("PerDay")]
    with pytest.raises(llm.ModelStop, match="quota is used up"):
        client(fake, tmp_path).chat(LITE, "s", "u")
    with pytest.raises(llm.ModelStop, match="budget is used up"):
        client(fake, tmp_path).chat(LITE, "s", "u")  # remembered on disk
    with pytest.raises(llm.LLMError, match="more than one minute allows"):
        client(fake, tmp_path, lite=llm.Limits(15, 1000, 500)).chat(LITE, "s", "u")
    assert len(fake.seen) == 1


def test_bad_key_stops_everything(fake: Fake, tmp_path: Path) -> None:
    fake.replies = [(400, {"error": {"message": f"API key not valid: {KEY}"}}), (501, {})]
    with pytest.raises(llm.LLMStop, match="refused TAG_LLM_KEY") as caught:
        client(fake, tmp_path).chat(LITE, "s", "u")
    assert KEY not in str(caught.value) and not isinstance(caught.value, llm.ModelStop)
    with pytest.raises(llm.LLMError, match="HTTP 501"):
        client(fake, tmp_path).chat(LITE, "s", "u")
