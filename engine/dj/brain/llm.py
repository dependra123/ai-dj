"""Settings and the OpenAI-compatible transport for the set brain (job P). Standard library only.

`Client` here is the Kimi backend (TAG_BACKEND=kimi); the default, Gemini, is in `dj.brain.gemini`.

Settings come from real environment variables, else the `.env` at the repo root. The key is only ever put
in the Authorization header: not in repr, logs or error messages. Calls block for up to a minute and sleep
between each other, so they never belong on the engine or audio threads.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dj.config import REPO_DIR, _read_env_file
from dj.files import os_path

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
KIMI_BASE_URL = "https://api.moonshot.ai/v1"
PASS1_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
PAIR_MODEL = "gemini-3.6-flash"
FAMILY = "kimi-k2"
# Tier 0
GAP_S = 21.0
DAY_TOKENS = 1_500_000
TIMEOUT_S = 60.0
BACKOFF_S = (21.0, 42.0, 84.0, 168.0)
MAX_TOKENS = 8192


class LLMError(Exception):
    """This one request failed. The next one may work."""


class LLMStop(LLMError):
    """No point going on: no key, no balance, refused, or out of tokens or patience."""


class ModelStop(LLMStop):
    """This model is done for this run; another one may carry on. `resume` says when to try again."""

    def __init__(self, message: str, resume: str = "") -> None:
        super().__init__(message)
        self.resume = resume


class BadAnswer(LLMError):
    """The model answered, but not with what was asked for. Worth one more try."""


@dataclass(frozen=True)
class Limits:
    rpm: int
    tpm: int
    rpd: int


def _default_limits() -> dict[str, Limits]:
    lite = Limits(15, 250_000, 500)
    return {PASS1_MODELS[0]: lite, PASS1_MODELS[1]: lite, PAIR_MODEL: Limits(5, 250_000, 20)}


def limit_name(model: str) -> str:
    """gemini-3.5-flash-lite -> GEMINI_35_FLASH_LITE, the start of its RPM, TPM and RPD settings."""
    return model.upper().replace(".", "").replace("-", "_")


@dataclass(frozen=True)
class Settings:
    tag_llm: str = ""
    live_llm: str = ""
    key: str = field(default="", repr=False)
    base_url: str = DEFAULT_BASE_URL
    backend: str = "gemini"
    limits: dict[str, Limits] = field(default_factory=_default_limits)

    @property
    def key_name(self) -> str:
        return "KIMI_LLM_KEY" if self.backend == "kimi" else "TAG_LLM_KEY"

    @property
    def url_name(self) -> str:
        return "KIMI_LLM_BASE_URL" if self.backend == "kimi" else "TAG_LLM_BASE_URL"


def env_paths(repo: Path = REPO_DIR) -> list[Path]:
    """Where `.env` may be: DJ_LLM_ENV alone if set, else this checkout, then the main one of a worktree."""
    override = os.environ.get("DJ_LLM_ENV")
    if override:
        return [Path(override)]
    paths = [repo / ".env"]
    try:  # in a worktree .git is a file: "gitdir: <main>/.git/worktrees/<name>"
        kind, _, target = (repo / ".git").read_text(encoding="utf-8").partition(":")
    except OSError:
        return paths
    gitdir = Path(target.strip())
    if kind == "gitdir" and gitdir.parent.name == "worktrees":
        paths.append(gitdir.parents[2] / ".env")
    return paths


def load_settings(repo: Path = REPO_DIR, backend: str = "") -> Settings:
    """`backend` overrides TAG_BACKEND."""
    values: dict[str, str] = {}
    for path in env_paths(repo):
        if path.is_file():
            values = _read_env_file(path)
            break

    def setting(name: str) -> str:
        return (os.environ.get(name) or values.get(name, "")).strip().strip("\"'").strip()

    backend = (backend or setting("TAG_BACKEND") or "gemini").lower()
    if backend not in ("gemini", "kimi"):
        raise LLMStop("TAG_BACKEND must be gemini or kimi.")
    kimi = backend == "kimi"
    limits = _default_limits()
    for model, default in limits.items():
        found = []
        for part in ("rpm", "tpm", "rpd"):
            name = f"{limit_name(model)}_{part.upper()}"
            value = setting(name) or str(getattr(default, part))
            if not value.isdecimal() or int(value) < 1:
                raise LLMStop(f"{name} must be a whole number above 0.")
            found.append(int(value))
        limits[model] = Limits(*found)
    return Settings(
        tag_llm=setting("TAG_LLM"),
        live_llm=setting("LIVE_LLM"),
        key=setting("KIMI_LLM_KEY" if kimi else "TAG_LLM_KEY"),
        base_url=setting("KIMI_LLM_BASE_URL" if kimi else "TAG_LLM_BASE_URL")
        or (KIMI_BASE_URL if kimi else DEFAULT_BASE_URL),
        backend=backend,
        limits=limits,
    )


def pick_model(listed: list[dict[str, Any]], wanted: str = "") -> str:
    """`wanted` if the server has that exact id, else the newest model of that family (default Kimi K2)."""
    ids = [str(m["id"]) for m in listed if isinstance(m, dict) and m.get("id")]
    if wanted in ids:
        return wanted
    family = wanted or FAMILY

    def rank(model: dict[str, Any]) -> tuple[bool, int, float, str]:
        name = str(model["id"])
        version = re.match(r"kimi-k2\.(\d+)", name)
        plain = not re.search(r"thinking|turbo|code|vision", name)
        try:
            created = float(model.get("created") or 0)
        except (TypeError, ValueError):
            created = 0.0
        return plain, int(version[1]) if version else 0, created, name

    found = [
        m
        for m in listed
        if isinstance(m, dict)
        and str(m.get("id", "")).startswith(family)
        and (family != FAMILY or re.match(r"kimi-k2(?![0-9])", str(m["id"])))
    ]
    if not found:
        raise LLMStop(f"The server has no model matching {family!r}. It lists: {', '.join(ids) or 'none'}.")
    return str(max(found, key=rank)["id"])


@dataclass(frozen=True)
class Reply:
    text: str
    tokens: int


class UsageLog:
    """One line per request. Also what the daily token limit is counted from."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def today(self) -> int:
        day = datetime.now().date().isoformat()
        try:
            lines = Path(os_path(self.path)).read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return 0
        found = (re.search(r" total=(\d+)", line) for line in lines if line.startswith(day))
        return sum(int(m[1]) for m in found if m)

    def add(self, model: str, prompt: int, completion: int, total: int, note: str = "") -> None:
        os.makedirs(os_path(self.path.parent), exist_ok=True)
        now = datetime.now().isoformat(timespec="seconds")
        with open(os_path(self.path), "a", encoding="utf-8") as file:
            file.write(f"{now} {model} prompt={prompt} completion={completion} total={total}{note}\n")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would hand the key to wherever it points."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class Transport:
    """One HTTPS request with the key in its header, and nowhere else."""

    def __init__(self, settings: Settings, timeout: float) -> None:
        if not settings.key:
            raise LLMStop(f"No {settings.key_name}: add it to {env_paths()[-1]} (see .env.example).")
        url = urlsplit(settings.base_url)
        local = url.hostname in ("127.0.0.1", "localhost", "::1")
        if url.scheme != "https" and not (local and url.scheme == "http"):
            raise LLMStop(f"{settings.url_name} must start with https:// (http only for this computer).")
        handlers: list[urllib.request.BaseHandler] = [_NoRedirect()]
        if local:
            handlers.append(urllib.request.ProxyHandler({}))
        self._open = urllib.request.build_opener(*handlers).open
        self._settings = settings
        self._base = settings.base_url.rstrip("/")
        self._timeout = timeout

    def _clean(self, text: str) -> str:
        return " ".join(text.replace(self._settings.key, "***").split())[:200]

    def _send(self, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
        request = urllib.request.Request(
            self._base + path,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "ai-dj"},
        )
        request.add_unredirected_header("Authorization", f"Bearer {self._settings.key}")
        with self._open(request, timeout=self._timeout) as response:
            data = json.loads(response.read())
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        return data


class Client(Transport):
    """Kimi: one request at a time, 21 s apart, with a daily token limit."""

    def __init__(
        self,
        settings: Settings,
        usage: Path,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = TIMEOUT_S,
        day_tokens: int = DAY_TOKENS,
    ) -> None:
        super().__init__(settings, timeout)
        self.usage = UsageLog(usage)
        self._sleep, self._clock = sleep, clock
        self._day_tokens = day_tokens
        self._one = threading.Lock()  # one request at a time
        self._last: float | None = None

    def model(self, wanted: str = "") -> str:
        """Ask the server what it has, and choose."""
        data = self._request("/models")
        listed = data.get("data")
        if not isinstance(listed, list):
            raise LLMStop("GET /models sent no model list.")
        return pick_model(listed, wanted)

    def chat(self, model: str, system: str, user: str) -> Reply:
        """One JSON answer. No temperature: Kimi K2.5 and later reject anything but their own."""
        guess = (len(system) + len(user)) // 3
        used = self.usage.today()
        if used + guess + 2000 > self._day_tokens:
            raise LLMStop(f"Daily limit: {used} of {self._day_tokens} tokens used today. Run again tomorrow.")
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"},
            "max_tokens": MAX_TOKENS,
        }
        if re.match(r"kimi-k2\.[56](?![0-9])", model) and "thinking" not in model:
            body["thinking"] = {"type": "disabled"}  # slower and dearer, and this is only tagging
        try:
            data = self._request("/chat/completions", body)
        except LLMStop:
            raise
        except LLMError:
            self.usage.add(model, guess, 0, guess, " failed, estimated")  # it may still have been billed
            raise
        try:
            choice = data["choices"][0]
            text = str(choice["message"]["content"] or "")
            finished = choice.get("finish_reason")
        except (KeyError, IndexError, TypeError) as error:
            raise LLMError("The answer was not a chat completion.") from error
        counts = data.get("usage") or {}
        prompt = int(counts.get("prompt_tokens") or guess)
        completion = int(counts.get("completion_tokens") or len(text) // 3)
        total = int(counts.get("total_tokens") or prompt + completion)
        self.usage.add(model, prompt, completion, total)
        if finished == "length":
            raise BadAnswer("The answer was cut off.")
        return Reply(text, total)

    def _request(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._one:
            for wait in (*BACKOFF_S, None):
                if self._last is not None:
                    self._sleep(max(0.0, GAP_S - (self._clock() - self._last)))
                try:
                    try:
                        return self._send(path, body)
                    finally:  # before any backoff, so the two waits don't add up
                        self._last = self._clock()
                except urllib.error.HTTPError as error:
                    detail = self._detail(error)
                    broke = re.search(r"insufficient|balance|exceeded_current_quota", detail, re.I)
                    if error.code == 402 or (error.code in (403, 429) and broke):
                        raise LLMStop(f"Insufficient balance on the LLM account: {detail}") from None
                    if error.code in (401, 403):
                        raise LLMStop(
                            f"The server refused {self._settings.key_name} ({error.code}): {detail}"
                        ) from None
                    if error.code != 429:
                        raise LLMError(f"HTTP {error.code}: {detail}") from None
                    if wait is None:
                        raise LLMStop(f"Still rate limited after {len(BACKOFF_S)} waits: {detail}") from None
                    self._sleep(max(wait, self._retry_after(error)))
                except (OSError, http.client.HTTPException, ValueError) as error:
                    raise LLMError(self._clean(f"No usable answer: {error}")) from None
        raise AssertionError("unreachable")

    def _detail(self, error: urllib.error.HTTPError) -> str:
        try:
            text = error.read(4000).decode("utf-8", errors="replace")
        except (OSError, http.client.HTTPException):
            text = ""
        try:
            found = json.loads(text)["error"]
            text = f"{found.get('type', '')} {found.get('message', '')}"
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        return self._clean(text) or str(error.reason)

    @staticmethod
    def _retry_after(error: urllib.error.HTTPError) -> float:
        try:
            return min(600.0, float(error.headers.get("Retry-After") or 0))
        except ValueError:
            return 0.0
