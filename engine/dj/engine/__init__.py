"""Decks, scheduler, transitions, effects, audio output and telemetry. Job B."""

from __future__ import annotations

from pathlib import Path

from dj.engine.live import Engine

__all__ = ["Engine", "render_offline"]


def render_offline(a: Path, b: Path, transition: str, out_wav: Path) -> None:
    """Render a into b with the named transition, cue points included, and print what was chosen."""
    from dj.engine.offline import render_offline as render

    render(a, b, transition, out_wav)
