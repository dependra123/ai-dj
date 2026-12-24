"""The Gemini backend: a rate limiter per model, a daily budget per model, and the client that obeys both.

Today's count lives in llm_usage.json in the data folder and starts again at midnight Pacific.
The settings give no daily token limit, so the budget is counted in requests; the token estimate is
held against the per-minute one.
"""

from __future__ import annotations

import http.client
import re
import threading
import time
import urllib.error
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from pathlib import Path

from pydantic import BaseModel

from dj.analysis.cache import read_model, write_model
from dj.brain.llm import (
    BadAnswer,
    Limits,
    LLMError,
    LLMStop,
    ModelStop,
    Reply,
    Settings,
    Transport,
)

# Held back from the limits
RATE_SHARE = 0.8  # of RPM and TPM
DAY_PERCENT = 90  # of RPD
MINUTE_S = 60.0
RETRIES = 3  # after a 429
DOWN_WAITS_S = (10.0, 30.0, 60.0)  # before each retry of a server error
DOWN_CODES = (500, 502, 503, 504)
TIMEOUT_S = 180.0  # the pairing request is large
MAX_TOKENS = 16_384
OUTPUT_GUESS = 2000


def _offset(utc: datetime) -> timedelta:
    """Pacific time's offset by the US rule, as Windows has no zone database without tzdata."""

    def sunday(month: int, nth: int, hour: int) -> datetime:
        first = date(utc.year, month, 1)
        day = 1 + (6 - first.weekday()) % 7 + 7 * (nth - 1)
        return datetime(utc.year, month, day, hour, tzinfo=UTC)

    summer = sunday(3, 2, 10) <= utc < sunday(11, 1, 9)  # 2 am local, both ways
    return timedelta(hours=-7 if summer else -8)


def pacific_day(utc: datetime) -> date:
    return (utc + _offset(utc)).date()


def next_reset(utc: datetime) -> datetime:
    """The next midnight Pacific, in UTC."""
    midnight = datetime.combine(pacific_day(utc) + timedelta(days=1), day_time(), tzinfo=UTC)
    return midnight - _offset(midnight + timedelta(hours=8))


class Count(BaseModel):
    requests: int = 0
    tokens: int = 0
    spent: bool = False  # the server said today's quota is gone


class Day(BaseModel):
    day: str
    models: dict[str, Count] = {}


class Budget:
    def __init__(
        self, path: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC), old: Path | None = None
    ) -> None:
        """`old` is where the count used to be kept. It is read, never changed."""
        self.path, self._old = path, old
        self._now = now
        self._lock = threading.Lock()

    def today(self) -> Day:
        day = pacific_day(self._now()).isoformat()
        total = Day(day=day)
        for path in (self.path, self._old):
            found = read_model(path, Day) if path else None
            if not found or found.day != day:
                continue
            for model, count in found.models.items():
                have = total.models.setdefault(model, Count())
                have.requests = max(have.requests, count.requests)
                have.tokens = max(have.tokens, count.tokens)
                have.spent = have.spent or count.spent
        return total

    def resume(self) -> str:
        local = next_reset(self._now()).astimezone()
        return f"midnight Pacific ({local:%Y-%m-%d %H:%M} here)"

    def _stop(self, model: str, why: str) -> ModelStop:
        resume = self.resume()
        return ModelStop(f"{why} It can resume after {resume}.", resume)

    def take(self, model: str, rpd: int) -> None:
        """Count one request before it is sent, or refuse it."""
        cap = rpd * DAY_PERCENT // 100
        with self._lock:
            day = self.today()
            count = day.models.setdefault(model, Count())
            if count.spent or count.requests >= cap:
                raise self._stop(model, f"Today's budget is used up ({count.requests} of {cap} requests).")
            count.requests += 1
            write_model(self.path, day)

    def add(self, model: str, tokens: int) -> None:
        with self._lock:
            day = self.today()
            day.models.setdefault(model, Count()).tokens += tokens
            write_model(self.path, day)

    def spend(self, model: str) -> ModelStop:
        with self._lock:
            day = self.today()
            day.models.setdefault(model, Count()).spent = True
            write_model(self.path, day)
        return self._stop(model, "The server says today's quota is used up.")


class Limiter:
    """A sliding minute of requests and tokens, shared by one model's requests in flight."""

    def __init__(self, limits: Limits, *, sleep: Callable[[float], None], clock: Callable[[], float]) -> None:
        self.requests = max(1, int(limits.rpm * RATE_SHARE))
        self.tokens = int(limits.tpm * RATE_SHARE)
        self._sleep, self._clock = sleep, clock
        self._lock = threading.Lock()
        self._sent: list[list[float]] = []  # [when, tokens]
        self._until = 0.0

    def acquire(self, tokens: int) -> list[float]:
        """Wait for room. `tokens` must be at most `self.tokens`."""
        while True:
            with self._lock:
                now = self._clock()
                self._sent = [x for x in self._sent if now - x[0] < MINUTE_S]
                wait = self._until - now
                if wait <= 0:
                    if (
                        len(self._sent) < self.requests
                        and sum(x[1] for x in self._sent) + tokens <= self.tokens
                    ):
                        entry = [now, float(tokens)]
                        self._sent.append(entry)
                        return entry
                    wait = self._sent[0][0] + MINUTE_S - now
            self._sleep(max(wait, 0.05))

    def pause(self, seconds: float) -> None:
        with self._lock:
            self._until = max(self._until, self._clock() + seconds)


def retry_delay(text: str, header: str | None) -> float:
    """Seconds to wait after a 429: what the error body says, else Retry-After, else half a minute."""
    found = re.search(r'"retryDelay"\s*:\s*"([\d.]+)(s)"', text) or re.search(
        r"retry in ([\d.]+)\s*(ms|s)", text, re.I
    )
    try:
        if found:
            seconds = float(found[1]) / (1000 if found[2].lower() == "ms" else 1)
        else:
            seconds = float(header or 30)
    except ValueError:
        seconds = 30.0
    return min(600.0, max(1.0, seconds))


class Gemini(Transport):
    def __init__(
        self,
        settings: Settings,
        data_dir: Path,
        old_logs: Path | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        timeout: float = TIMEOUT_S,
    ) -> None:
        super().__init__(settings, timeout)
        old = old_logs / "llm_usage.json" if old_logs else None
        self.budget = Budget(data_dir / "llm_usage.json", now, old)
        self.limiters = {
            model: Limiter(limits, sleep=sleep, clock=clock) for model, limits in settings.limits.items()
        }

    def chat(self, model: str, system: str, user: str) -> Reply:
        """One JSON answer. Safe to call from several threads."""
        limiter = self.limiters[model]
        guess = (len(system) + len(user)) // 3 + OUTPUT_GUESS
        if guess > limiter.tokens:
            raise LLMError(f"About {guess} tokens, more than one minute allows ({limiter.tokens}).")
        body = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"},
            "max_tokens": MAX_TOKENS,
        }
        limited = down = 0  # retries so far, after a 429 and after a server error
        while True:
            entry = limiter.acquire(guess)
            self.budget.take(model, self._settings.limits[model].rpd)
            try:
                data = self._send("/chat/completions", body)
                break
            except urllib.error.HTTPError as error:
                try:
                    text = error.read(20_000).decode("utf-8", errors="replace")
                except (OSError, http.client.HTTPException):
                    text = ""
                detail = self._clean(text) or self._clean(str(error.reason))
                if error.code in (401, 403) or (error.code == 400 and "api key" in text.lower()):
                    name = self._settings.key_name
                    raise LLMStop(f"The server refused {name} ({error.code}): {detail}") from None
                if error.code == 404:
                    raise ModelStop(f"The server does not know {model}: {detail}") from None
                if error.code in DOWN_CODES and down < len(DOWN_WAITS_S):
                    limiter.pause(DOWN_WAITS_S[down])
                    down += 1
                    continue
                if error.code != 429:
                    raise LLMError(f"HTTP {error.code}: {detail}") from None
                if re.search(r"per ?day|daily", text, re.I):
                    raise self.budget.spend(model) from None
                if limited == RETRIES:
                    raise ModelStop(f"Still rate limited after {RETRIES} retries: {detail}") from None
                limiter.pause(retry_delay(text, error.headers.get("Retry-After")))
                limited += 1
            except (OSError, http.client.HTTPException, ValueError) as error:
                raise LLMError(self._clean(f"No usable answer: {error}")) from None
        try:
            choice = data["choices"][0]
            answer = str(choice["message"]["content"] or "")
            finished = choice.get("finish_reason")
        except (KeyError, IndexError, TypeError, AttributeError) as error:
            raise LLMError("The answer was not a chat completion.") from error
        counts = data.get("usage") or {}
        total = int(counts.get("total_tokens") or (len(system) + len(user) + len(answer)) // 3)
        entry[1] = float(total)
        self.budget.add(model, total)
        if finished == "length":
            raise BadAnswer("The answer was cut off.")
        return Reply(answer, total)
