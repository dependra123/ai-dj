"""Beats, key, phrases, sections, energy, vocal-free spans and loudness. Job A."""

from __future__ import annotations

from pathlib import Path

from dj.contracts import Analysis, Waveform

ANALYSIS_VERSION = 1


def analyze(path: Path, *, force: bool = False) -> Analysis:
    raise NotImplementedError("job A")


def waveform(path: Path, bins: int = 2000) -> Waveform:
    raise NotImplementedError("job A")


def loudness(path: Path) -> float:
    """Integrated loudness in LUFS."""
    raise NotImplementedError("job A")
