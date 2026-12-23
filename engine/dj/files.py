"""Finding and identifying audio files in any folder. Read-only: nothing here writes to the library."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator
from pathlib import Path

from dj.contracts import LibraryInfo

AUDIO_EXTENSIONS = frozenset({".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".aif", ".aiff"})
SKIP_FILES = frozenset({"_click120.wav"})  # the sync test track, not a song
SKIP_DIRS = frozenset({"$recycle.bin", "system volume information"})
_MB = 1024 * 1024

OnError = Callable[[Path, OSError], None]


def os_path(path: Path) -> str:
    """The string to hand to open() and friends. Adds the prefix Windows needs past 260 characters."""
    text = os.path.abspath(path)
    if os.name != "nt" or len(text) < 240 or text.startswith("\\\\?\\"):
        return text
    if text.startswith("\\\\"):
        return "\\\\?\\UNC\\" + text[2:]
    return "\\\\?\\" + text


def iter_audio_files(folder: Path, on_error: OnError | None = None) -> Iterator[Path]:
    """Every audio file under folder, sorted within each directory.

    Follows links and junctions but visits each real directory once, so loops end. A directory that
    can't be read goes to on_error and the walk carries on.
    """
    seen: set[str] = set()
    stack = [folder]
    while stack:
        directory = stack.pop()
        real = os.path.normcase(os.path.realpath(os_path(directory)))
        if real in seen:
            continue
        seen.add(real)
        subdirs: list[Path] = []
        files: list[Path] = []
        try:
            with os.scandir(os_path(directory)) as entries:
                for entry in entries:
                    name = entry.name
                    path = directory / name
                    try:
                        if entry.is_dir():
                            if name.lower() not in SKIP_DIRS:
                                subdirs.append(path)
                        elif (
                            path.suffix.lower() in AUDIO_EXTENSIONS
                            and name not in SKIP_FILES
                            and not name.startswith("._")
                            and entry.is_file()
                        ):
                            files.append(path)
                    except OSError as error:
                        if on_error:
                            on_error(path, error)
        except OSError as error:
            if on_error:
                on_error(directory, error)
        yield from sorted(files, key=lambda p: p.name.lower())
        stack.extend(sorted(subdirs, key=lambda p: p.name.lower(), reverse=True))


def library_info(folder: Path | None) -> LibraryInfo:
    """Can this folder be used as the library? Call this before a scan changes anything."""
    if folder is None:
        return LibraryInfo(path=None, status="unset", audio_files=0, message="No music folder is set.")
    path = str(folder)
    target = os_path(folder)
    if not os.path.exists(target):
        return LibraryInfo(
            path=path, status="missing", audio_files=0, message=f"Can't find {path}. Is the drive connected?"
        )
    if not os.path.isdir(target):
        return LibraryInfo(
            path=path, status="not_a_folder", audio_files=0, message=f"{path} is a file, not a folder."
        )
    try:
        with os.scandir(target):
            pass
    except OSError as error:
        return LibraryInfo(
            path=path,
            status="unreadable",
            audio_files=0,
            message=f"Windows won't let me read {path}: {error.strerror}",
        )
    count = sum(1 for _ in iter_audio_files(folder))
    if count == 0:
        return LibraryInfo(path=path, status="empty", audio_files=0, message=f"No audio files in {path}.")
    return LibraryInfo(path=path, status="ok", audio_files=count, message=f"{count} audio files.")


def track_id(path: Path) -> str:
    """First 16 hex of sha1(ascii decimal size + first 1 MB + last 1 MB). Survives renames and moves."""
    digest = hashlib.sha1(usedforsecurity=False)
    with open(os_path(path), "rb") as file:
        size = file.seek(0, os.SEEK_END)
        digest.update(str(size).encode("ascii"))
        file.seek(0)
        digest.update(file.read(_MB))
        file.seek(max(0, size - _MB))
        digest.update(file.read(_MB))
    return digest.hexdigest()[:16]
