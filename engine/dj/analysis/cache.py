"""Per-track files under <cache>/<track_id>/. Writes are atomic, so a killed run leaves no half file."""

from __future__ import annotations

import os
import sys
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

import numpy as np
from pydantic import BaseModel, ValidationError

from dj.analysis.features import Frames
from dj.analysis.pipeline import Measurements
from dj.config import load_config
from dj.files import os_path


def folder(track_id: str) -> Path:
    return load_config().track_cache(track_id)


@contextmanager
def track_lock(where: Path, timeout: float = 5.0) -> Iterator[None]:
    """The OS releases the lock on close or process death. Never unlink the lock file."""
    os.makedirs(os_path(where), exist_ok=True)
    deadline = time.monotonic() + timeout
    with open(os_path(where / "analysis.lock"), "a+b") as file:
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    file.seek(0)
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (PermissionError, BlockingIOError) as error:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out locking {where}") from error
                time.sleep(0.02)
        try:
            yield
        finally:
            if sys.platform == "win32":  # closing alone may free the lock a little late
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def _retry[T](operation: Callable[[], T]) -> T:
    """Windows may briefly deny open/replace while another handle is closing."""
    for delay in (0.01, 0.02, 0.04, 0.08, 0.16):
        try:
            return operation()
        except PermissionError:
            time.sleep(delay)
    return operation()


def read_model[M: BaseModel](path: Path, model: type[M]) -> M | None:
    """The cached object, or None if there isn't a readable one."""
    try:
        with _retry(lambda: open(os_path(path), "rb")) as file:
            data = file.read()
        return model.model_validate_json(data)
    except (OSError, ValidationError):
        return None


def _write(path: Path, save: Callable[[BinaryIO], object]) -> None:
    os.makedirs(os_path(path.parent), exist_ok=True)
    temp = os_path(path.with_name(f"{path.name}.{uuid4().hex}.tmp"))
    try:
        with open(temp, "wb") as file:
            save(file)
        _retry(lambda: os.replace(temp, os_path(path)))
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def write_model(path: Path, value: BaseModel) -> None:
    data = value.model_dump_json().encode("utf-8")
    _write(path, lambda file: file.write(data))


def write_measurements(path: Path, version: int, m: Measurements) -> None:
    def save(file: BinaryIO) -> None:
        np.savez_compressed(
            file,
            version=version,
            scalars=[m.duration_s, m.phase, m.bpm, m.bpm_confidence, m.loudness_lufs, m.frames.rate],
            beats=m.beats,
            strength=m.strength,
            rms=m.frames.rms,
            onset=m.frames.onset,
            chroma=m.frames.chroma,
            mfcc=m.frames.mfcc,
            vocal=m.frames.vocal,
        )

    _write(path, save)


def read_measurements(path: Path, version: int) -> Measurements | None:
    try:
        with _retry(lambda: np.load(os_path(path))) as data:
            if int(data["version"]) != version:
                return None
            duration, phase, bpm, confidence, lufs, rate = (float(v) for v in data["scalars"])
            frames = Frames(data["rms"], data["onset"], data["chroma"], data["mfcc"], data["vocal"], rate)
            return Measurements(
                duration, data["beats"], data["strength"], int(phase), bpm, confidence, frames, lufs
            )
    except (OSError, EOFError, ValueError, KeyError, zipfile.BadZipFile):
        return None
