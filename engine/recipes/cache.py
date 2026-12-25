"""Read one published generation. Never call a cache-filling analysis helper."""

import json
import math
import re
from dataclasses import dataclass, field
from functools import cached_property
from itertools import pairwise
from pathlib import Path

import numpy as np
import soundfile as sf

from dj.analysis import ANALYSIS_VERSION, override
from dj.analysis.lyrics import LYRICS_VERSION, RATE, Line, Lyrics
from dj.analysis.stems import CHROMA_RATE, LEVEL_RATE, NAMES
from dj.analysis.voices import resolve
from dj.contracts import Analysis
from dj.engine.grid import Grid
from dj.engine.points import phrase_starts


class Impossible(Exception):
    """A normal refusal to build a candidate."""


@dataclass
class Song:
    id: str
    root: Path
    stamp: list[int]
    analysis: Analysis
    grid: Grid
    duration: float
    words: Lyrics
    phrases: list[float]
    speed: float = 1.0
    checked: dict[tuple[float, float], bool] = field(default_factory=dict)

    def section(self, at: float) -> str:
        return next((s.label for s in self.analysis.sections if s.start <= at < s.end), "unknown")

    def energy(self, at: float) -> float:
        bar = self.grid.bar_index(self.grid.beat_at(at))
        return self.analysis.energy_per_bar[bar]

    def _meter(self, name: str) -> dict[str, np.ndarray]:
        """Optional existing analysis only. The engine helpers can populate missing files."""
        try:
            rows = json.loads((self.root / "stems" / f"{name}.json").read_bytes())
            return {part: np.asarray(values, dtype=float) for part, values in rows.items()}
        except (OSError, AttributeError, TypeError, ValueError):
            return {}

    @cached_property
    def levels(self) -> dict[str, np.ndarray]:
        return self._meter("levels")

    @cached_property
    def chroma(self) -> dict[str, np.ndarray]:
        return self._meter("chroma")

    def notes(self, part: str, start: float, end: float) -> np.ndarray | None:
        rows = self.chroma.get(part)
        if rows is None or rows.ndim != 2 or rows.shape[1] != 12:
            return None
        return rows[max(0, round(start * CHROMA_RATE)) : round(end * CHROMA_RATE)].sum(axis=0)

    def strength(self, part: str, start: float, end: float) -> float:
        levels = self.levels.get(part)
        if levels is None or levels.ndim != 1:
            return 1.0
        span = levels[max(0, round(start * LEVEL_RATE)) : round(end * LEVEL_RATE)]
        return float(span.mean()) / 100 if len(span) else 0.0

    @property
    def lines(self) -> list[Line]:
        return self.words.lines

    def audible(self, start: float, end: float) -> bool:
        """Confirm an exposed line against the FLAC, independently of cut quality."""
        key = (start, end)
        if key not in self.checked:
            with sf.SoundFile(str(self.root / "stems" / "vocals.flac")) as f:
                f.seek(round(start * f.samplerate))
                samples = f.read(round((end - start) * f.samplerate), dtype="float32")
            self.checked[key] = bool(samples.size and np.mean(np.square(samples)) > 1e-6)
        return self.checked[key]


def fingerprint(base: Path) -> list[int]:
    root, _ = resolve(base)
    paths = [root / "lyrics.json", *(root / "stems" / f"{name}.flac" for name in NAMES)]
    if (base / override.FILE).is_file():
        paths.append(base / override.FILE)
    return [p.stat().st_mtime_ns for p in paths]


def load(data: Path, tid: str) -> Song:
    if not isinstance(tid, str) or not re.fullmatch("[0-9a-f]{16}", tid):
        raise Impossible("Expected a library track id.")
    base = data / "cache" / tid
    root, _ = resolve(base)
    try:
        a = override.apply(base, Analysis.model_validate_json((base / "analysis.json").read_bytes()))
        if (
            a.track_id != tid
            or a.version != ANALYSIS_VERSION
            or not a.sections
            or not a.phrases
            or len(a.beats) < 2
            or not a.downbeats
            or a.beats[0] < 0
            or not all(math.isfinite(t) for t in a.beats)
            or len(a.energy_per_bar) != len(a.downbeats)
            or any(not 0 <= i < len(a.downbeats) for i in a.phrases)
            or not set(a.downbeats).issubset(a.beats)
            or any(not x < y for seq in (a.beats, a.downbeats) for x, y in pairwise(seq))
            or not math.isfinite(a.gain_db_to_target)
        ):
            raise ValueError
    except (ValueError, OSError):
        raise Impossible("Missing or invalid cached grid or sections.") from None
    try:
        words = Lyrics.model_validate_json((root / "lyrics.json").read_bytes())
        if (
            words.track_id != tid
            or words.version != LYRICS_VERSION
            or not words.words
            or not math.isfinite(words.duration_s)
            or abs(len(words.voice) - words.duration_s * RATE) > 2
            or any(
                not w.text.strip() or not 0 <= w.start < w.end <= words.duration_s + 0.02 for w in words.words
            )
            or any(x.start > y.start for x, y in pairwise(words.words))
        ):
            raise ValueError
    except (OSError, ValueError):
        raise Impossible("Missing or invalid cached word timings.") from None
    try:
        stamp = fingerprint(base)
        stems = [sf.info(str(root / "stems" / f"{name}.flac")) for name in NAMES]
        duration = min(s.duration for s in stems)
        if any(abs(s.duration - words.duration_s) > 0.1 for s in stems):
            raise ValueError
    except (ValueError, RuntimeError, OSError):
        raise Impossible("Missing or incomplete cached stems.") from None
    return Song(tid, root, stamp, a, Grid.of(a), duration, words, phrase_starts(a))
