"""Beats, key, phrases, sections, energy, vocal-free spans and loudness. Job A.

Importing this stays cheap: the audio libraries and torch load only when a song needs analysing.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

from dj.contracts import Analysis, GridOverride, Waveform
from dj.files import track_id as compute_track_id

ANALYSIS_VERSION = 2

__all__ = [
    "ANALYSIS_VERSION",
    "analyze",
    "analyze_many",
    "load_cached",
    "loudness",
    "set_grid_override",
    "waveform",
]


def load_cached(track_id: str) -> Analysis | None:
    """The cached analysis of a track, or None if it has none of the current version.

    A beat override (override.py) is applied here. It is never written into analysis.json.
    """
    from dj.analysis import cache, override

    found = cache.read_model(cache.folder(track_id) / "analysis.json", Analysis)
    if not found or found.version != ANALYSIS_VERSION or found.track_id != track_id:
        return None
    for times in (found.beats, found.downbeats):
        if not times or times[0] < 0 or any(a >= b for a, b in pairwise(times)):
            return None
    if (not set(found.downbeats).issubset(found.beats)
        or len(found.energy_per_bar) != len(found.downbeats)
        or any(not 0 <= p < len(found.downbeats) for p in found.phrases)):
        return None
    return override.apply(cache.folder(track_id), found)


def _cached_waveform(track_id: str, bins: int) -> Waveform | None:
    from dj.analysis import cache

    found = cache.read_model(cache.folder(track_id) / "waveform.json", Waveform)
    if (found and found.version == ANALYSIS_VERSION and found.track_id == track_id
            and len(found.peaks) == len(found.low) == bins):
        return found
    return None


def analyze(path: Path, *, force: bool = False) -> Analysis:
    """Analyse one file, or return the cached result. Also caches the 2000-bin waveform.

    A grid override stays in place through force=True.
    """
    tid = compute_track_id(path)
    if not force:
        found = load_cached(tid)
        if found:
            return found

    from dj.analysis import cache, pipeline
    from dj.analysis import override as beat_map

    where = cache.folder(tid)
    measured, mono = pipeline.measure(path)
    wave = pipeline.make_waveform(tid, ANALYSIS_VERSION, mono, pipeline.WAVEFORM_BINS)
    # Keep model inference outside the lock. A nudge may have arrived while it ran.
    with cache.track_lock(where):
        if not force and (found := load_cached(tid)):
            return found
        old = cache.read_model(where / "analysis.json", Analysis)
        override = old.grid_override if old and old.track_id == tid else None
        if override and override.downbeat_index >= len(measured.beats):
            override = None
        result = pipeline.assemble(tid, ANALYSIS_VERSION, measured, override)
        cache.write_measurements(where / "measurements.npz", ANALYSIS_VERSION, measured)
        cache.write_model(where / "waveform.json", wave)
        # Last, because its presence is what marks the track as done.
        cache.write_model(where / "analysis.json", result)
        return beat_map.apply(where, result)


def set_grid_override(track_id: str, offset_s: float, downbeat_index: int) -> Analysis:
    """Apply a manual grid fix and re-derive bars, phrases and sections. Needs no audio or model.

    offset_s is the total shift from the detected grid (not added to an earlier nudge).
    downbeat_index is an index, in the detected grid, of a beat that starts a bar; ValueError outside it.
    It matches the index into `beats` as the UI has them: a beat nudged just before zero is clamped, not
    dropped. Only a shift of more than half a beat past the start removes beats, and the index then still
    counts from the detected grid.
    """
    from dj.analysis import cache, pipeline
    from dj.analysis import override as beat_map

    where = cache.folder(track_id)
    with cache.track_lock(where):
        measured = cache.read_measurements(where / "measurements.npz", ANALYSIS_VERSION)
        if measured is None:
            raise LookupError(f"Track {track_id} has not been analysed")
        override = GridOverride(offset_s=offset_s, downbeat_index=downbeat_index)
        result = pipeline.assemble(track_id, ANALYSIS_VERSION, measured, override)
        cache.write_model(where / "analysis.json", result)
        return beat_map.apply(where, result)


def waveform(path: Path, bins: int = 2000) -> Waveform:
    """Peaks for drawing the track. Only the default 2000 bins are cached."""
    tid = compute_track_id(path)
    found = _cached_waveform(tid, bins)
    if found:
        return found

    from dj.analysis import cache, pipeline
    from dj.analysis.decode import read_audio, to_mono

    wave = pipeline.make_waveform(tid, ANALYSIS_VERSION, to_mono(*read_audio(path)), bins)
    if bins == pipeline.WAVEFORM_BINS:
        with cache.track_lock(cache.folder(tid)):
            cache.write_model(cache.folder(tid) / "waveform.json", wave)
    return wave


def loudness(path: Path) -> float:
    """Integrated loudness in LUFS."""
    from dj.analysis.decode import integrated_lufs, read_audio

    return integrated_lufs(*read_audio(path))


from dj.analysis.batch import analyze_many  # noqa: E402
