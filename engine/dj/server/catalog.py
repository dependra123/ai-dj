"""What the server reads about tracks: the brain's library, the analysis cache and cover art."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, ValidationError

from dj.config import load_config
from dj.contracts import (
    Analysis,
    Palette,
    RequestItem,
    Track,
    TrackDetail,
    TrackListing,
    Vibe,
    Waveform,
)
from dj.files import os_path


def _library(method: str) -> Any:
    from dj.brain import Library

    found = getattr(Library(load_config().db_path), method, None)
    if found is None:
        raise NotImplementedError(f"job C: Library.{method}")
    return found


def search(q: str) -> list[Track]:
    tracks: list[Track] = _library("tracks")(q)
    return tracks


def find(track_id: str) -> Track | None:
    track: Track | None = _library("track")(track_id)
    return track


def requests() -> list[RequestItem]:
    """Queued and scheduled, in the order they should play."""
    items: list[RequestItem] = _library("requests")()
    return items


def add_request(track_id: str, name: str) -> RequestItem:
    item: RequestItem = _library("add_request")(track_id, name)
    return item


def vote(request_id: str) -> RequestItem:
    item: RequestItem = _library("vote")(request_id)
    return item


def set_request_status(request_id: str, status: Literal["queued", "scheduled", "played", "rejected"]) -> None:
    _library("set_request_status")(request_id, status)


class PaletteFile(BaseModel):
    """palette.json, as CONTRACTS section 1 lays it out."""

    version: int
    palette: Palette
    vibe: Vibe


def _cached[Cached: BaseModel](track_id: str, name: str, model: type[Cached]) -> Cached | None:
    try:
        with open(os_path(load_config().track_cache(track_id) / name), "rb") as file:
            cached = model.model_validate_json(file.read())
    except (OSError, ValidationError):
        return None
    if isinstance(cached, PaletteFile):
        from dj import art

        version = getattr(art, "PALETTE_VERSION", None)
        if version is not None and (cached.version != version or cached.palette.version != version):
            return None
    elif isinstance(cached, (Analysis, Waveform)):
        from dj import analysis

        version = getattr(analysis, "ANALYSIS_VERSION", None)
        if version is not None and cached.version != version:
            return None
    if isinstance(cached, Analysis):
        from dj.analysis import override

        return cast(Cached, override.apply(load_config().track_cache(track_id), cached))
    return cached


def listing(q: str) -> list[TrackListing]:
    # Cached palettes only: working them out for a whole library would stall the request.
    found = []
    for track in search(q):
        cached = _cached(track.id, "palette.json", PaletteFile)
        found.append(TrackListing(track=track, palette=cached.palette if cached else None))
    return found


def _art(track: Track) -> tuple[Palette | None, Vibe | None]:
    cached = _cached(track.id, "palette.json", PaletteFile)
    if cached:
        return cached.palette, cached.vibe
    from dj import art

    try:
        palette, vibe = art.palette(art.extract_cover(Path(track.path)))
    except (NotImplementedError, OSError):  # not built yet, or the song's drive has gone
        return None, None
    return palette.model_copy(update={"track_id": track.id}), vibe


def detail(track: Track) -> TrackDetail:
    palette, vibe = _art(track)
    return TrackDetail(
        track=track,
        analysis=_cached(track.id, "analysis.json", Analysis),
        waveform=_cached(track.id, "waveform.json", Waveform),
        palette=palette,
        vibe=vibe,
    )


def cover(track_id: str) -> Path | None:
    cached = load_config().track_cache(track_id) / "cover.jpg"
    if cached.is_file():
        return cached
    track = find(track_id)
    if track is None:
        return None
    from dj import art

    found = art.extract_cover(Path(track.path))
    return Path(found.path) if found and found.path else None
