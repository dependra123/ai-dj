"""Transition registry. Clean moves are job B's; wild/ is job H's."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from dj.contracts import Tier


@dataclass(frozen=True)
class RenderPlan:
    """What a transition asks the decks to do. Job B fills this in."""

    steps: tuple[Any, ...] = ()


class Transition(Protocol):
    name: str
    tier: Tier
    min_bars: int

    def render(self, ctx: Any) -> RenderPlan: ...


REGISTRY: dict[str, Transition] = {}
