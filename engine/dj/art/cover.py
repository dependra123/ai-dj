"""Find a track's cover art and cache it as cover.jpg. The library is only ever read."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import mutagen
from mutagen.flac import Picture
from mutagen.id3 import ID3
from PIL import Image, ImageOps

from dj.config import load_config
from dj.contracts import CoverArt
from dj.files import os_path, track_id

COVER_VERSION = 1
MAX_SIDE = 1024
MAX_PIXELS = 64_000_000  # bigger than any real cover; don't decode it
FOLDER_NAMES = ("cover.jpg", "cover.png", "folder.jpg", "folder.png", "front.jpg", "front.png")
FRONT_COVER = 3
MAX_FOLDER_BYTES = 50 * 1024 * 1024  # folder art bigger than this isn't read at all
# Plain raster formats only: Pillow hands some others (EPS) to external programs.
# MPO files open through "JPEG"; naming "MPO" here raises KeyError.
IMAGE_FORMATS = ("JPEG", "PNG", "GIF", "WEBP", "BMP", "TIFF")

# Held only on a cache miss, so two threads never write the same track's files at once.
CACHE_LOCK = threading.Lock()


def _replace(source: str, target: str) -> None:
    """os.replace, waiting out a reader: Windows refuses while the target is open."""
    for attempt in range(20):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.01)


def write_atomic(path: Path, data: bytes) -> None:
    """The server and the CLI may both be writing, so never leave half a file behind."""
    os.makedirs(os_path(path.parent), exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=os_path(path.parent), suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        _replace(temp, os_path(path))
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def read_bytes(path: Path) -> bytes:
    with open(os_path(path), "rb") as file:
        return file.read()


def _decode_base64(text: str) -> bytes | None:
    """Taggers wrap the text in whitespace or drop the "=" padding, so accept both."""
    packed = "".join(text.split())
    try:
        return base64.b64decode(packed + "=" * (-len(packed) % 4))
    except ValueError:
        return None


def _tag_pictures(audio: Any) -> Iterator[tuple[int, bytes]]:
    """(picture type, image bytes) for every picture mutagen can find."""
    for picture in getattr(audio, "pictures", None) or []:  # FLAC
        yield picture.type, picture.data
    tags = audio.tags
    if tags is None:
        return
    if isinstance(tags, ID3) or hasattr(tags, "getall"):  # mp3, wav, aiff
        for frame in tags.getall("APIC"):
            yield int(frame.type), frame.data
        return
    for data in tags.get("covr") or []:  # mp4 has no picture types
        yield FRONT_COVER, bytes(data)
    for text in tags.get("metadata_block_picture") or []:  # opus, ogg
        raw = _decode_base64(text)
        if raw is None:
            continue
        try:
            picture = Picture(raw)
        except Exception:  # mutagen raises its own and struct errors on junk
            continue
        yield picture.type, picture.data
    for text in tags.get("coverart") or []:  # older Vorbis convention
        raw = _decode_base64(text)
        if raw is not None:
            yield FRONT_COVER, raw


def embedded_pictures(path: Path) -> list[bytes]:
    """Front covers first, then unlabelled pictures, then the rest. A broken file gives []."""
    found: list[tuple[int, bytes]] = []
    try:
        audio = mutagen.File(os_path(path))
        if audio is not None:
            for item in _tag_pictures(audio):
                found.append(item)
    except Exception:  # a damaged tag ends the search, but what was already read still counts
        pass
    if not found and path.suffix.lower() == ".aac":
        try:
            found = [(int(f.type), f.data) for f in ID3(os_path(path)).getall("APIC")]
        except Exception:
            found = []
    rank = {FRONT_COVER: 0, 0: 1}
    return [data for _, data in sorted(found, key=lambda item: rank.get(item[0], 2))]


def folder_pictures(path: Path) -> Iterator[Path]:
    try:
        with os.scandir(os_path(path.parent)) as entries:
            names = {e.name.lower(): e.name for e in entries if e.is_file()}
    except OSError:
        return
    for wanted in FOLDER_NAMES:
        if wanted in names:
            yield path.parent / names[wanted]


def _to_jpeg(data: bytes) -> tuple[bytes, int, int] | None:
    """Re-encode as an RGB JPEG no bigger than 1024 px. None if it isn't a usable image."""
    try:
        Image.init()  # register every plugin, or `formats` may name one Pillow hasn't loaded
        with Image.open(io.BytesIO(data), formats=IMAGE_FORMATS) as opened:
            if opened.width * opened.height > MAX_PIXELS:
                return None
            image = ImageOps.exif_transpose(opened)
            if image.mode.startswith("I"):  # 16-bit greyscale would clip to white
                image = image.point(lambda v: v / 256).convert("L")
            if image.has_transparency_data:
                image = image.convert("RGBA")
                image = Image.alpha_composite(Image.new("RGBA", image.size, "black"), image)
            image = image.convert("RGB")
        image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=92)
    except Exception:  # Pillow has many failure types for damaged files
        return None
    return out.getvalue(), image.width, image.height


def _cached(folder: Path, key: str) -> CoverArt | None:
    try:
        meta = json.loads(read_bytes(folder / "cover.json"))
        data = read_bytes(folder / "cover.jpg")
        if meta["version"] != COVER_VERSION or meta["sha1"] != hashlib.sha1(data).hexdigest():
            return None
        return CoverArt(
            track_id=key,
            source=meta["source"],
            path=str(folder / "cover.jpg"),
            sha1=meta["sha1"],
            width=meta["width"],
            height=meta["height"],
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _candidates(path: Path) -> Iterator[tuple[Literal["embedded", "folder"], bytes]]:
    for data in embedded_pictures(path):
        yield "embedded", data
    for picture in folder_pictures(path):
        try:
            if os.path.getsize(os_path(picture)) > MAX_FOLDER_BYTES:
                continue
            yield "folder", read_bytes(picture)
        except OSError:
            continue


def extract_cover(path: Path) -> CoverArt | None:
    """Embedded art first, then cover/folder/front .jpg|png beside the file. None if neither works."""
    path = Path(path)
    try:
        key = track_id(path)
    except OSError:
        return None
    folder = load_config().track_cache(key)
    hit = _cached(folder, key)
    if hit is not None:
        return hit
    with CACHE_LOCK:
        return _cached(folder, key) or _extract(path, key, folder)


def _extract(path: Path, key: str, folder: Path) -> CoverArt | None:
    for source, data in _candidates(path):
        converted = _to_jpeg(data)
        if converted is None:
            continue
        jpeg, width, height = converted
        digest = hashlib.sha1(jpeg).hexdigest()
        meta = {"version": COVER_VERSION, "source": source, "sha1": digest, "width": width, "height": height}
        try:
            if os.path.exists(os_path(folder / "palette.json")):
                os.remove(os_path(folder / "palette.json"))
            write_atomic(folder / "cover.jpg", jpeg)
            write_atomic(folder / "cover.json", json.dumps(meta).encode("utf-8"))
        except OSError:
            # Another process may hold the file open; use its copy if it is complete.
            return _cached(folder, key)
        return CoverArt(
            track_id=key,
            source=source,
            path=str(folder / "cover.jpg"),
            sha1=digest,
            width=width,
            height=height,
        )
    return None
