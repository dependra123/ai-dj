"""Everything the engine knows about a song, and the lookups other jobs plug in."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from dj.analysis.voices import RATE as STEM_RATE
from dj.analysis.voices import generation, resolve
from dj.config import Config
from dj.contracts import Analysis, AnalysisSummary, Palette, PaletteColor, Track, Vibe
from dj.engine.dsp import SR
from dj.engine.grid import Grid
from dj.files import iter_audio_files, library_info, os_path, track_id

log = logging.getLogger("dj.engine")
MAX_BOOST_DB = 9.0


class TrackLookup(Protocol):
    """The library, as far as the engine cares. dj.brain.Library already has this shape."""

    def track(self, track_id: str) -> Track | None: ...

    def tracks(self) -> list[Track]: ...


Art = tuple[Palette, Vibe, bool]  # the flag says there is a cover image
ArtLookup = Callable[[Track], Art]


class FolderTracks:
    """TrackLookup straight from a folder: ids from file contents, names from "NN - Artist - Title"."""

    def __init__(self, folder: Path | None) -> None:
        self.folder = folder
        self._tracks: dict[str, Track] | None = None
        self.skipped = 0  # files, or the whole folder, that couldn't be read just now
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Track]:
        with self._lock:
            if self._tracks is None:
                self._tracks = {}
                status = library_info(self.folder).status if self.folder is not None else "empty"
                self.skipped = int(status not in ("ok", "empty"))
                if self.folder is not None and status == "ok":
                    for path in iter_audio_files(self.folder):
                        try:
                            found = self._read(path)
                        except OSError as error:
                            self.skipped += 1
                            log.warning("Skipping %s: %s", path, error)
                        else:
                            self._tracks.setdefault(found.id, found)
            return self._tracks

    @staticmethod
    def _read(path: Path) -> Track:
        import soundfile as sf

        try:
            info = sf.info(os_path(path))
            duration, rate = info.duration, info.samplerate
        except (sf.LibsndfileError, RuntimeError):
            duration, rate = 0.0, SR
        parts = path.stem.split(" - ", 2)
        if len(parts) > 1 and parts[0].isdigit():
            parts = parts[1:]
        artist, title = (parts[0], " - ".join(parts[1:])) if len(parts) > 1 else ("", path.stem)
        return Track(
            id=track_id(path), path=str(path), title=title, artist=artist, album="",
            duration_s=duration, sample_rate=rate, added_at=datetime.now(UTC).isoformat(),
        )  # fmt: skip

    def tracks(self) -> list[Track]:
        return list(self._load().values())

    def track(self, track_id: str) -> Track | None:
        return self._load().get(track_id)


class DefaultTracks:
    """The library database once job C's Library is in, the bare folder until then."""

    def __init__(self, config: Config) -> None:
        self._folder = FolderTracks(config.library)
        self._library: Any = None
        try:
            from dj import brain

            library: Any = brain.Library(config.db_path)
            if hasattr(library, "track") and hasattr(library, "tracks"):
                self._library = library
        except NotImplementedError:
            pass

    def _source(self) -> Any:
        return self._folder if self._library is None else self._library

    def track(self, track_id: str) -> Track | None:
        found: Track | None = self._source().track(track_id)
        return found

    def tracks(self) -> list[Track]:
        return list(self._source().tracks())


def default_art(track: Track) -> Art:
    """Cover palette from dj.art when that is built, else the default cyan from docs/VISUALIZER.md."""
    from dj import art

    try:
        cover = art.extract_cover(Path(track.path))
        palette, vibe = art.palette(cover)
        return palette.model_copy(update={"track_id": track.id}), vibe, cover is not None
    except NotImplementedError:
        pass
    except Exception:
        log.exception("No palette for %s", track.title)
    colors = [
        ("core", "#5FD6E6", 0.4),
        ("edge", "#D8FBFF", 0.1),
        ("glow", "#7FE9F5", 0.2),
        ("accent", "#A9F3FF", 0.1),
        ("shadow", "#0B1E24", 0.2),
    ]
    palette = Palette(
        track_id=track.id,
        version=0,
        colors=[
            PaletteColor.model_validate({"role": role, "hex": code, "oklab": _oklab(code), "weight": weight})
            for role, code, weight in colors
        ],
        is_monochrome=False,
    )
    return palette, Vibe(brightness=0.5, saturation=0.5, warmth=0.2, contrast=0.5, texture=0.4), False


def _oklab(code: str) -> list[float]:
    rgb = np.array([int(code[i : i + 2], 16) / 255 for i in (1, 3, 5)])
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    to_lms = [[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566],
              [0.0883024619, 0.2817188376, 0.6299787005]]  # fmt: skip
    to_lab = [[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099],
              [0.0259040371, 0.4072456426, -0.4328977280]]  # fmt: skip
    lab = np.array(to_lab) @ np.cbrt(np.array(to_lms) @ linear)
    return [round(float(v), 4) for v in lab]


@dataclass(frozen=True, eq=False)
class Song:
    """A decoded song, already at -14 LUFS, with its grid."""

    track: Track
    analysis: Analysis
    grid: Grid
    audio: np.ndarray
    gain: float

    @property
    def id(self) -> str:
        return self.track.id

    @property
    def duration_s(self) -> float:
        return len(self.audio) / SR

    def with_analysis(self, analysis: Analysis) -> Song:
        return replace(self, analysis=analysis, grid=Grid.of(analysis))

    def summary(self) -> AnalysisSummary:
        energy = self.analysis.energy_per_bar
        return AnalysisSummary(
            bpm=self.analysis.bpm,
            camelot=self.analysis.key.camelot,
            key_name=self.analysis.key.name,
            energy=float(np.clip(np.mean(energy), 0, 1)) if energy else 0.0,
            duration_s=self.duration_s,
            bars=len(self.analysis.downbeats),
        )


def cached_analysis(config: Config, tid: str) -> Analysis | None:
    """The current analysis, or None when it is missing, outdated or damaged. The only place that reads it."""
    from dj import analysis as job_a

    load: Callable[[str], Analysis | None] | None = getattr(job_a, "load_cached", None)
    if load is not None:
        return load(tid)
    # Until job A is merged.
    try:
        text = (config.track_cache(tid) / "analysis.json").read_text(encoding="utf-8")
        found = Analysis.model_validate_json(text)
    except (OSError, ValueError):
        return None
    return found if found.version == job_a.ANALYSIS_VERSION else None


def get_analysis(config: Config, tid: str, path: Path) -> Analysis:
    """From the cache, else from `dj analyze` in its own process so torch never shares our interpreter."""
    found = cached_analysis(config, tid)
    if found:
        return found
    launcher = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "dj"]
    flags = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = subprocess.run(
        [*launcher, "analyze", str(path)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        creationflags=flags,
    )
    found = cached_analysis(config, tid)
    if found is None:
        detail = done.stderr.decode(errors="replace").strip().splitlines()
        raise RuntimeError(f"{path.name} has no analysis: {detail[-1] if detail else 'analyze failed'}")
    return found


def load_song(track: Track, analysis: Analysis, audio: np.ndarray | None = None) -> Song:
    from dj.engine.audio import read_audio

    if audio is None:
        audio = read_audio(Path(track.path))
    gain = 10 ** (min(analysis.gain_db_to_target, MAX_BOOST_DB) / 20)
    return Song(track, analysis, Grid.of(analysis), audio * np.float32(gain), gain)


def shifted(analysis: Analysis, offset_s: float, downbeat_index: int) -> Analysis:
    """A grid fix without job A's set_grid_override: move the beats, then restart the bars and phrases."""
    beats = [max(0.0, beat + offset_s) for beat in analysis.beats]
    downbeats = beats[downbeat_index % 4 :: 4]
    return analysis.model_copy(
        update={"beats": beats, "downbeats": downbeats, "phrases": list(range(0, len(downbeats), 8))}
    )


STEM_LIMIT = 1_200_000_000  # bytes: two songs of about 6 minutes, four stems each


class StemStore:
    """Loads stems from the cache at the song's gain, and keeps the last ones used within a firm limit.

    A move uses the same stem in many clips, and decoding one takes up to a second.
    """

    def __init__(self, config: Config, limit: int = STEM_LIMIT) -> None:
        self.config = config
        self.limit = limit
        self.active = True
        self.gains: dict[str, float] = {}
        self._held: dict[tuple[str, str, float, Path, str], np.ndarray] = {}  # oldest use first
        self._lock = threading.Lock()  # never touched by the audio callback or the render thread
        self._loading: dict[tuple[str, str, float, Path, str], threading.Lock] = {}  # so each is decoded once

    @property
    def held_bytes(self) -> int:
        return sum(audio.nbytes for audio in self._held.values())

    def names(self, tid: str) -> frozenset[str]:
        folder = generation(tid, self.config) / "stems"
        return frozenset(n for n in ("drums", "bass", "vocals", "other") if (folder / f"{n}.flac").exists())

    def keep(self, *ids: str) -> None:
        """Let go of every song but these."""
        with self._lock:
            self._held = {key: audio for key, audio in self._held.items() if key[0] in ids}

    def __call__(self, tid: str, name: str) -> np.ndarray:
        """Read-only: the next clip gets the same array."""
        from dj.engine.audio import read_audio

        root, made = resolve(self.config.track_cache(tid))
        folder = root / "stems"
        # The folder and the publication are in the key: a new set is never served an old array.
        key = (tid, name, self.gains.get(tid, 1.0), folder, made)
        with self._lock:
            if key in self._held:
                self._held[key] = self._held.pop(key)
                return self._held[key]
            mine = self._loading.setdefault(key, threading.Lock())
        with mine:
            with self._lock:
                if key in self._held:  # another clip got it while this one waited
                    return self._held[key]
            audio = read_audio(folder / f"{name}.flac")
            if made:  # an upgraded set says how long its stems are; a file cut since then must not play
                frames = json.loads((root / "models.json").read_text(encoding="utf-8"))["frames"]
                if len(audio) != -(-frames * SR // STEM_RATE):
                    raise ValueError(f"The {name} stem of {tid} is not its full length")
            audio *= np.float32(key[2])
            audio.flags.writeable = False
            return self._hold(key, audio)

    def _hold(self, key: tuple[str, str, float, Path, str], audio: np.ndarray) -> np.ndarray:
        with self._lock:
            self._loading.pop(key, None)
            while self._held and self.held_bytes + audio.nbytes > self.limit:
                del self._held[next(iter(self._held))]
            if self.active and audio.nbytes <= self.limit:
                self._held[key] = audio
            return audio
