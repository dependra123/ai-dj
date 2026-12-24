"""Thumbs and favourites over the control API (job N). Desktop only: the phone listener has none of this.

A mix can be rated from the moment it starts until the next one does. The engine hands over what it
rendered through `engine.on_mix` when it puts a mix on the timeline; its `transition` start event makes that
one current.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel

from dj.brain import ratings
from dj.config import Config, load_config
from dj.contracts import Favourite, Ok, TransitionEvent

log = logging.getLogger("dj.ratings")

WAITING = 4  # mixes handed over and not started. Only the newest of one is ever needed
NOTHING = "Nothing to rate yet."
UNKNOWN = "This mix can't be rated."
UNSAVED = "Liked, but this mix can't be saved as a favourite."


class RatingState(BaseModel):
    mix: str | None  # send it back with a thumb, so it can't land on the next mix
    transition: str
    from_title: str
    to_title: str
    rating: Literal["up", "down"] | None
    saved: bool  # this mix is in the favourites
    message: str


class RateBody(BaseModel):
    mix: str
    rating: Literal["up", "down", "undo"]


class NameBody(BaseModel):
    name: str


@dataclass(frozen=True)
class _Current:
    token: str
    mix: ratings.LiveMix
    row: int | None = None  # its rating
    up: bool | None = None
    made: str | None = None  # the favourite this rating created
    saved: bool = False
    message: str = ""


class Desk:
    def __init__(self, config: Callable[[], Config] = load_config) -> None:
        self.config = config
        self._lock = threading.Lock()  # short: the engine's threads come through here
        self._rating = threading.Lock()  # one thumb at a time, held while a mix is rebuilt
        self._waiting: list[ratings.LiveMix] = []
        self._current: _Current | None = None
        self._unknown = False  # a mix is playing that was never handed over

    def prepared(self, mix: ratings.LiveMix) -> None:
        with self._lock:
            self._waiting = [*self._waiting, mix][-WAITING:]

    def on_event(self, wrapped: Any) -> None:
        event = getattr(wrapped, "root", wrapped)
        if not isinstance(event, TransitionEvent) or event.phase != "start":
            return
        key = event.from_id, event.to_id, event.name
        with self._lock:
            found = next(
                (m for m in reversed(self._waiting) if (m.old.id, m.new.id, m.transition) == key), None
            )
            self._current = _Current(uuid.uuid4().hex, found) if found else None
            self._unknown = found is None
            self._waiting = [m for m in self._waiting if m is not found]

    def state(self) -> RatingState:
        with self._lock:
            now, unknown = self._current, self._unknown
        return self._state_of(now, unknown)

    def _state_of(self, now: _Current | None, unknown: bool = False) -> RatingState:
        if now is None:
            return RatingState(
                mix=None, transition="", from_title="", to_title="", rating=None, saved=False,
                message=UNKNOWN if unknown else NOTHING,
            )  # fmt: skip
        return RatingState(
            mix=now.token, transition=now.mix.transition, from_title=now.mix.old.title,
            to_title=now.mix.new.title, rating=None if now.up is None else "up" if now.up else "down",
            saved=now.saved, message=now.message,
        )  # fmt: skip

    def rate(self, body: RateBody) -> RatingState:
        with self._rating:
            with self._lock:
                now = self._current
            if now is None or now.token != body.mix:
                raise HTTPException(409, "That mix is over. Rate the one playing now.")
            config = self.config()
            done = self._apply(config, now, body.rating)
            with self._lock:
                # The next mix may have started while this one was being saved.
                if self._current is not None and self._current.token == now.token:
                    self._current = done
            # Always the mix that was rated, so its message can't appear on the next one.
            return self._state_of(done)

    def _apply(self, config: Config, now: _Current, rating: str) -> _Current:
        if rating != "undo" and now.up is (rating == "up") and (now.saved or rating == "down"):
            return now
        spot = now.mix.spot()
        up = None if rating == "undo" else rating == "up"
        recipe = ratings.rebuild(config, now.mix) if up else None
        change = ratings.change_thumb(config, now.mix.old, now.mix.new, spot, up, now.row, now.made, recipe)
        if up is None:
            message = "Rating removed."
        elif not up:
            message = "This mix won't play again."
        elif recipe is None:
            message = UNSAVED
        else:
            message = "Saved to favourites." if change.new else "Already in favourites."
        if change.kept:
            message += " Your renamed favourite is kept."
        return replace(
            now, row=change.row, up=up, made=change.favourite if change.new else None,
            saved=change.favourite is not None, message=message,
        )  # fmt: skip


def register(
    app: FastAPI, engine: Any, mutating: Callable[[Any], Any] = lambda fn: fn, desk: Desk | None = None
) -> Desk:
    """`mutating` is the server's guard.Mutations.track, so shutdown waits for a save."""
    desk = desk or Desk()
    engine.subscribe(desk.on_event)
    engine.on_mix = desk.prepared
    previewing = threading.Lock()  # one render at a time

    def gone(error: LookupError) -> HTTPException:
        return HTTPException(404, str(error))

    @app.get("/ratings")
    def current() -> RatingState:
        return desk.state()

    @app.post("/ratings")
    @mutating
    def rate(body: RateBody) -> RatingState:
        return desk.rate(body)

    @app.get("/favourites")
    def listing() -> list[Favourite]:
        return ratings.favourites(desk.config())

    @app.post("/favourites/{favourite_id}/rename")
    @mutating
    def rename(favourite_id: str, body: NameBody) -> Ok:
        try:
            ratings.rename(desk.config().db_path, favourite_id, body.name)
        except LookupError as error:
            raise gone(error) from None
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        return Ok(ok=True)

    @app.post("/favourites/{favourite_id}/delete")
    @mutating
    def delete(favourite_id: str) -> Ok:
        try:
            ratings.delete(desk.config().db_path, favourite_id)
        except LookupError as error:
            raise gone(error) from None
        return Ok(ok=True)

    @app.get("/favourites/{favourite_id}/audio")
    def audio(favourite_id: str) -> Response:
        with previewing:
            try:
                wav = ratings.preview(desk.config(), favourite_id)
            except LookupError as error:
                raise gone(error) from None
            except ValueError as error:
                raise HTTPException(409, str(error)) from None
        return Response(wav, media_type="audio/wav")

    return desk
