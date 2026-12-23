"""Stable Audio 3 effects bank, built offline. Job L."""

from __future__ import annotations

from pathlib import Path

from dj.contracts import FxBankPlan, FxKind, FxRender


class FxBank:
    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir

    def build(self, plan: FxBankPlan | None = None) -> None:
        """None builds the default plan."""
        raise NotImplementedError("job L")

    def pick(self, kind: FxKind, bars: int, bpm: float, camelot: str | None, seed: int) -> FxRender:
        raise NotImplementedError("job L")

    def audition(self, out_html: Path) -> None:
        raise NotImplementedError("job L")
