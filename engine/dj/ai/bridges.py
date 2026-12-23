"""acestep.cpp bridges at an exact BPM and key. Job J."""

from __future__ import annotations

from typing import Protocol

from dj.contracts import FxRender


class BridgeJob(Protocol):
    def result(self) -> FxRender | None:
        """None when the deadline was missed or generation failed."""


def request(bpm: float, camelot: str, bars: int, energy: float, deadline_s: float) -> BridgeJob:
    raise NotImplementedError("job J")
