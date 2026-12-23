"""The listener phones use. It has the four request routes and nothing else."""

from __future__ import annotations

import logging
import secrets
import socket
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse

from dj.contracts import LanRequestBody, LanRequestResult, LanTrack, LanVoteBody, RequestItem, Track
from dj.engine import Engine
from dj.server import catalog, guard, page
from dj.server.book import MAX_PENDING, Busy, ListFull, RequestDesk

log = logging.getLogger("dj.server")

LAN_PORT = 8765
RATE_LIMIT = 10
RATE_WINDOW_S = 60.0
MAX_BODY = 4096
MAX_RESULTS = 30
PER_ADDRESS = 24  # room for four browsers sharing an address
VOTER = "dj_voter"
REQUEST_S = 5.0
NOT_READY = "Requests aren't ready yet."


class RateLimiter:
    """At most `limit` requests per key in any `window_s`."""

    def __init__(
        self,
        limit: int = RATE_LIMIT,
        window_s: float = RATE_WINDOW_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit, self.window_s, self.clock = limit, window_s, clock
        self._hits: dict[str, deque[float]] = {}

    def wait_s(self, key: str) -> float:
        """0 if the request may go ahead, and counts it. Otherwise how long to wait."""
        now = self.clock()
        if len(self._hits) > 1000:
            self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] < self.window_s}
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window_s:
            hits.popleft()
        if len(hits) >= self.limit:
            return self.window_s - (now - hits[0])
        hits.append(now)
        return 0


def create_lan_app(
    engine: Engine,
    desk: RequestDesk,
    changed: Callable[[], None],
    limiter: RateLimiter | None = None,
    *,
    mutations: guard.Mutations | None = None,
) -> FastAPI:
    limiter = limiter or RateLimiter()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    writes = mutations or guard.Mutations()

    # Error bodies are fixed strings: exception text can carry file paths.
    @app.middleware("http")
    async def limit(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        wait = limiter.wait_s(request.client.host if request.client else "")
        if wait > 0:
            retry = {"Retry-After": str(int(wait) + 1)}
            return JSONResponse({"detail": "Slow down. Try again in a minute."}, 429, retry)
        if request.method == "POST":
            length = request.headers.get("content-length", "")
            if not length.isdigit() or int(length) > MAX_BODY:
                return JSONResponse({"detail": "Request too large."}, 413)
            # Stops another website from posting here through a visitor's browser without a preflight.
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "Send JSON."}, 415)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(NotImplementedError)
    def not_built(request: Request, error: NotImplementedError) -> JSONResponse:
        return JSONResponse({"detail": NOT_READY}, 501)

    @app.exception_handler(RequestValidationError)
    def bad_body(request: Request, error: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "That request wasn't understood."}, 422)

    def waiting() -> list[tuple[RequestItem, Track]]:
        try:
            found = [(r, catalog.find(r.track_id)) for r in desk.waiting()[:MAX_PENDING]]
        except NotImplementedError:
            return []
        return [(r, t) for r, t in found if t is not None]

    @app.get("/")
    def home(request: Request) -> HTMLResponse:
        nonce = secrets.token_urlsafe(12)
        policy = (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        response = HTMLResponse(page.render(waiting(), nonce), headers={"Content-Security-Policy": policy})
        if not request.cookies.get(VOTER):
            response.set_cookie(VOTER, secrets.token_urlsafe(24), httponly=True, samesite="lax")
        return response

    def voter(request: Request) -> str:
        cookie = request.cookies.get(VOTER, "")
        if 0 < len(cookie) <= 64:  # ours are 32; anything longer is made up and would only be stored
            return "cookie:" + cookie
        return request.client.host if request.client else ""

    def notify() -> None:
        try:
            changed()
        except Exception:
            log.exception("Desktop queue refresh failed after a committed phone request")

    @app.get("/api/search")
    def search(q: str = "") -> list[LanTrack]:
        return [
            LanTrack(id=t.id, title=t.title, artist=t.artist, duration_s=t.duration_s)
            for t in catalog.search(q[:100])[:MAX_RESULTS]
        ]

    @app.post("/api/request")
    def add_request(body: LanRequestBody, request: Request) -> LanRequestResult:
        track = catalog.find(body.track_id)
        if track is None:
            raise HTTPException(404, "That song isn't in the library.")
        name = "".join(c for c in body.name if c.isprintable()).strip() or "someone"
        try:
            with writes.running():
                reply = desk.ask(engine, track, name, voter(request))
                notify()
        except ListFull:
            raise HTTPException(409, "The request list is full. Upvote one instead.") from None
        except Busy:
            raise HTTPException(409, "Someone is asking for that right now. Try again.") from None
        except (LookupError, ValueError):
            log.warning("Request for %s was refused", track.id, exc_info=True)
            raise HTTPException(409, "That song can't be queued right now.") from None
        return reply

    @app.post("/api/vote")
    def vote(body: LanVoteBody, request: Request) -> LanRequestResult:
        try:
            with writes.running():
                reply = desk.vote(body.request_id, voter(request), engine)
                notify()
        except LookupError:
            raise HTTPException(404, "That request has already played.") from None
        return reply

    return app


class LanListener:
    """Binds at once so a taken port shows up in `error`, then serves from its own thread."""

    def __init__(self, host: str = "0.0.0.0", port: int = LAN_PORT, request_s: float = REQUEST_S) -> None:
        self.host = host
        self.port = port
        self.request_s = request_s
        self.error: str | None = None
        self._socket: socket.socket | None = None
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    def bind(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # Without this Windows lets two programs share a port and phones reach either one.
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind((self.host, self.port))
            listener.listen(guard.BACKLOG)
        except OSError as error:
            listener.close()
            self.error = f"Phone requests are off: port {self.port} is not available ({error.strerror})."
            log.warning(self.error)
            return
        self.port = listener.getsockname()[1]
        self._socket = listener

    def start(self, app: FastAPI) -> None:
        if self._socket is None:
            return
        config = guard.config(
            app,
            per_ip=PER_ADDRESS,
            request_s=self.request_s,
            ws="none",
            proxy_headers=False,  # the rate limit must see the real address
            server_header=False,
            timeout_graceful_shutdown=1,
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(
            target=guard.run, args=(self._server, self._socket), daemon=True, name="lan"
        )
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None and self._thread is not None:
            self._server.should_exit = True
            self._thread.join(3)
        elif self._socket is not None:
            self._socket.close()

    def url(self) -> str | None:
        """The address to put in the QR code, or None if phones can't get here."""
        if self._socket is None:
            return None
        if self._thread is not None and not self._thread.is_alive():
            self.error = "Phone requests are off: the listener stopped. Restart the app."
            return None
        address = lan_address()
        return f"http://{address}:{self.port}/" if address else None


def lan_address() -> str | None:
    """This PC's address on the network with the default route. Connecting UDP sends nothing."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            address: str = probe.getsockname()[0]
    except OSError:
        return None
    return None if address.startswith("127.") or address == "0.0.0.0" else address
