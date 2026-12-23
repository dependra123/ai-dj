"""Files of the bank: <bank>/<kind>/<id>.{wav,json}, index.json, raw/, renders/."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from dj.ai.fxbank.plan import BANK_VERSION
from dj.contracts import FxClip
from dj.files import os_path

# Windows refuses to open or replace a file while another thread or process is busy with it.
BUSY_WAITS_S = (0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.4, 0.8)


def _patiently[T](action: Callable[[], T]) -> T:
    for wait in BUSY_WAITS_S:
        try:
            return action()
        except PermissionError:
            time.sleep(wait)
    return action()


@contextmanager
def _replacing(path: Path, *, keep_existing: bool = False) -> Iterator[Path]:
    """A temporary file of our own that becomes `path`. With keep_existing, a `path` that is there
    already is left alone: it holds the same thing, and someone may be about to open it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.{os.getpid()}-{uuid.uuid4().hex}.part")
    try:
        yield part
        if not keep_existing:
            _patiently(lambda: os.replace(os_path(part), os_path(path)))
        else:
            with suppress(FileExistsError):
                # Unlike replace and rename, a link never takes the place of a file on any system.
                _patiently(lambda: os.link(os_path(part), os_path(path)))
    finally:
        part.unlink(missing_ok=True)


def write_text(path: Path, text: str, *, keep_existing: bool = False) -> None:
    with _replacing(path, keep_existing=keep_existing) as part:
        part.write_text(text, encoding="utf-8")


def write_json(path: Path, value: Any, *, keep_existing: bool = False) -> None:
    write_text(path, json.dumps(value, indent=2), keep_existing=keep_existing)


def read_json(path: Path) -> Any:
    """None when the file is missing or unreadable as JSON. A file that stays locked raises
    PermissionError: it is there, so it must not be taken for empty."""
    try:
        return json.loads(_patiently(lambda: path.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        return None


def write_wav(path: Path, audio: Any, rate: int, *, keep_existing: bool = False) -> None:
    """audio is shaped (channels, samples)."""
    import soundfile

    with _replacing(path, keep_existing=keep_existing) as part:
        soundfile.write(os_path(part), audio.T, rate, subtype="PCM_24", format="WAV")


def read_wav(path: Path) -> tuple[Any, int]:
    import soundfile

    data, rate = soundfile.read(os_path(path), dtype="float32", always_2d=True)
    return data.T, int(rate)


def clip_path(bank: Path, kind: str, clip_id: str) -> Path:
    return bank / kind / f"{clip_id}.wav"


def read_clip(path: Path) -> FxClip | None:
    """A finished clip of the current version whose audio is still there. `path` is its JSON file.

    The clip's path is taken from where the JSON is, not from what it says, so a bank can be moved.
    """
    value = read_json(path)
    if not isinstance(value, dict) or value.get("version") != BANK_VERSION:
        return None
    try:
        clip = FxClip.model_validate(value)
    except ValueError:
        return None
    audio = path.with_suffix(".wav")
    return clip.model_copy(update={"path": str(audio)}) if audio.is_file() else None


def load_index(bank: Path) -> list[FxClip]:
    """The indexed clips whose audio is there, with paths inside this bank."""
    value = read_json(bank / "index.json")
    if not isinstance(value, dict) or value.get("version") != BANK_VERSION:
        return []
    found = []
    for entry in value["clips"]:
        clip = FxClip.model_validate(entry)
        audio = clip_path(bank, clip.kind, clip.id)
        if audio.is_file():
            found.append(clip.model_copy(update={"path": str(audio)}))
    return found


def rebuild_index(bank: Path) -> list[FxClip]:
    found = (read_clip(p) for p in sorted(bank.glob("*/*.json")) if p.parent.name not in ("raw", "renders"))
    clips = [c for c in found if c]
    write_json(bank / "index.json", {"version": BANK_VERSION, "clips": [c.model_dump() for c in clips]})
    return clips


@contextmanager
def build_lock(bank: Path) -> Iterator[None]:
    """One build per bank at a time. Windows drops the lock if the process dies."""
    import msvcrt

    bank.mkdir(parents=True, exist_ok=True)
    with open(bank / "build.lock", "a+b") as file:
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError(f"Another build is already running on {bank}") from error
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
