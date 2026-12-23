"""Cover extraction, palette and vibe. Job D."""

from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image

from dj.art.analyse import DEFAULT_VIBE, analyse, default_colors
from dj.art.cover import CACHE_LOCK, extract_cover, read_bytes, write_atomic
from dj.art.report import write_report
from dj.config import load_config
from dj.contracts import CoverArt, Palette, Vibe

PALETTE_VERSION = 3
NO_TRACK = "0" * 16  # palette(None) doesn't know the track; callers set the id

__all__ = ["NO_TRACK", "PALETTE_VERSION", "extract_cover", "palette", "write_report"]


def _default(key: str) -> tuple[Palette, Vibe]:
    result = Palette(track_id=key, version=PALETTE_VERSION, colors=default_colors(), is_monochrome=False)
    return result, DEFAULT_VIBE.model_copy()


def palette(cover: CoverArt | None) -> tuple[Palette, Vibe]:
    """None, or a cover that can't be read, gives the default cyan palette.

    Cached as palette.json, exactly {version, palette, vibe}. Safe to call from several threads.
    extract_cover() deletes that file when it writes a new cover.
    """
    if cover is None:
        return _default(NO_TRACK)
    if cover.source == "none" or cover.path is None:
        return _default(cover.track_id)

    cache = load_config().track_cache(cover.track_id) / "palette.json"
    hit = _cached(cache)
    if hit is not None:
        return hit
    with CACHE_LOCK:
        return _cached(cache) or _compute(cover.track_id, Path(cover.path), cache)


def _cached(cache: Path) -> tuple[Palette, Vibe] | None:
    try:
        saved = json.loads(read_bytes(cache))
        if saved["version"] != PALETTE_VERSION:
            return None
        return Palette.model_validate(saved["palette"]), Vibe.model_validate(saved["vibe"])
    except (OSError, ValueError, KeyError, TypeError):
        return None  # not cached yet, or damaged: work it out again


def _compute(key: str, cover_path: Path, cache: Path) -> tuple[Palette, Vibe]:
    try:
        with Image.open(io.BytesIO(read_bytes(cover_path))) as image:
            colors, mono, mood = analyse(image, key)
    except Exception:  # a bad cover never stops the music
        return _default(key)
    result = Palette(track_id=key, version=PALETTE_VERSION, colors=colors, is_monochrome=mono)

    saved = {"version": PALETTE_VERSION, "palette": result.model_dump(), "vibe": mood.model_dump()}
    try:
        write_atomic(cache, json.dumps(saved).encode("utf-8"))
    except OSError:
        pass  # the palette is still good; it just gets worked out again next time
    return result, mood
