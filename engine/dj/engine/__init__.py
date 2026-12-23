"""Decks, scheduler, transitions, effects, audio output and telemetry. Job B."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Literal

from dj.config import Config
from dj.contracts import AppState, DeckState, EngineEvent, PlannedTransition

Subscriber = Callable[[EngineEvent], None]


def _empty_deck() -> DeckState:
    return DeckState(track_id=None, position_s=0, engine_ms=0, rate=1, gain=0, playing=False)


class Engine:
    def __init__(self, config: Config) -> None:
        self.config = config
        self._subscribers: list[Subscriber] = []

    def state(self) -> AppState:
        """A snapshot for GET /state. The stub reports an idle engine."""
        return AppState(
            deck_a=_empty_deck(),
            deck_b=_empty_deck(),
            queue=[],
            chaos=0,
            locked=False,
            playing=False,
            library_count=0,
        )

    def start(self) -> None:
        raise NotImplementedError("job B")

    def stop(self) -> None:
        raise NotImplementedError("job B")

    def play(self) -> None:
        raise NotImplementedError("job B")

    def pause(self) -> None:
        raise NotImplementedError("job B")

    def skip(self) -> None:
        raise NotImplementedError("job B")

    def lock(self, locked: bool) -> None:
        raise NotImplementedError("job B")

    def queue(self, track_id: str, at: Literal["next", "end"]) -> None:
        raise NotImplementedError("job B")

    def set_chaos(self, level: int) -> None:
        raise NotImplementedError("job B")

    def go_crazy(self) -> None:
        raise NotImplementedError("job B")

    def plan(self, transition: PlannedTransition) -> None:
        raise NotImplementedError("job B")

    def nudge_grid(self, track_id: str, offset_s: float, downbeat_index: int) -> None:
        raise NotImplementedError("job B")

    def subscribe(self, callback: Subscriber) -> Callable[[], None]:
        """Call back with every event, never from the audio thread. Returns an unsubscribe function."""
        self._subscribers.append(callback)
        return lambda: self._subscribers.remove(callback)


def render_offline(a: Path, b: Path, transition: str, out_wav: Path) -> None:
    raise NotImplementedError("job B")
