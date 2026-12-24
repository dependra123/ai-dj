"""A daily copy of the library database, made before the app first opens it to write."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date
from pathlib import Path

KEEP = 3
TIMEOUT_S = 5.0  # a database that stays locked longer goes without today's backup
PAGES = 1000  # copied per step, so the deadline gets looked at

log = logging.getLogger(__name__)

_lock = threading.Lock()
_tried: set[tuple[Path, date]] = set()


def daily_backup(db_path: Path) -> None:
    """Keep today's copy in backups/ beside the database, and the last KEEP of them. Never raises."""
    try:
        today = date.today()
        if (db_path, today) in _tried:
            return
        with _lock:  # other writers wait until the copy is made
            if (db_path, today) in _tried or not db_path.is_file():
                return
            _tried.add((db_path, today))
            _backup(db_path, today)
    except Exception as error:
        log.warning("Couldn't back up %s: %s", db_path, error)


def _backup(db_path: Path, today: date) -> None:
    folder = db_path.parent / "backups"
    target = folder / f"{db_path.stem}-{today.isoformat()}.db"
    if target.exists():
        return
    folder.mkdir(exist_ok=True)
    temp = folder / f"{target.name}.{os.getpid()}.tmp"
    try:
        _copy(db_path, temp)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    older = sorted(p for p in folder.glob(f"{db_path.stem}-????-??-??.db") if p != target)
    for old in older[: -(KEEP - 1)]:
        old.unlink()


def _copy(source: Path, target: Path) -> None:
    """Copy with SQLite's backup API, and raise unless the copy is a sound library."""
    deadline = time.monotonic() + TIMEOUT_S

    def give_up_when_late(status: int, remaining: int, total: int) -> None:
        if time.monotonic() > deadline:
            raise TimeoutError("the database is busy")

    with closing(sqlite3.connect(source, timeout=1)) as db, closing(sqlite3.connect(target)) as copy:
        db.backup(copy, pages=PAGES, progress=give_up_when_late)
        copy.execute("PRAGMA journal_mode=DELETE")  # one file, no -wal beside it
        problem = copy.execute("PRAGMA quick_check").fetchone()[0]
        if problem != "ok":
            raise sqlite3.DatabaseError(problem)
        if copy.execute("PRAGMA user_version").fetchone()[0] < 1:
            raise sqlite3.DatabaseError("it holds no library")
