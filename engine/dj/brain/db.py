"""SQLite schema (CONTRACTS section 2) and its migrations."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dj.brain.backup import daily_backup

# One entry per schema version. Never edit a released entry: append a new one.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """CREATE TABLE tracks(
            id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, title TEXT NOT NULL, artist TEXT NOT NULL,
            album TEXT NOT NULL, duration_s REAL NOT NULL, mtime REAL NOT NULL, analysed_v INTEGER,
            stems_ready INTEGER NOT NULL DEFAULT 0, palette_v INTEGER,
            sample_rate INTEGER NOT NULL DEFAULT 0, added_at TEXT NOT NULL, size INTEGER NOT NULL)""",
        """CREATE TABLE playlists(
            id TEXT PRIMARY KEY, source TEXT NOT NULL, external_id TEXT NOT NULL, name TEXT NOT NULL,
            imported_at TEXT NOT NULL)""",
        """CREATE TABLE playlist_items(
            playlist_id TEXT NOT NULL, position INTEGER NOT NULL, title TEXT NOT NULL,
            artists TEXT NOT NULL, album TEXT, duration_s REAL, track_id TEXT, match_score REAL,
            confirmed_id TEXT, rejected_ids TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY(playlist_id, position))""",
        """CREATE TABLE plays(
            id INTEGER PRIMARY KEY, track_id TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
            transition_in TEXT, skipped INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE requests(
            id TEXT PRIMARY KEY, track_id TEXT NOT NULL, requested_by TEXT NOT NULL,
            votes INTEGER NOT NULL, hype INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL,
            created_at TEXT NOT NULL)""",
        """CREATE TABLE decisions(
            id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, from_track TEXT, to_track TEXT,
            transition TEXT, tier TEXT, reason_json TEXT NOT NULL)""",
    ),
)

_migrating = threading.Lock()


def utc_now(offset: timedelta = timedelta()) -> str:
    return (datetime.now(UTC) + offset).isoformat(timespec="microseconds")


def _version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


def _migrate(db: sqlite3.Connection) -> None:
    if _version(db) >= len(MIGRATIONS):
        return
    with _migrating:  # switching to WAL fails at once, without waiting, if two threads try it
        if _version(db) >= len(MIGRATIONS):
            return
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("BEGIN IMMEDIATE")
        # Read again under the write lock: another process may have migrated meanwhile.
        version = _version(db)
        for number, statements in enumerate(MIGRATIONS[version:], start=version + 1):
            for statement in statements:
                db.execute(statement)
            db.execute(f"PRAGMA user_version = {number}")
        db.commit()


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """A fresh connection per operation, so any thread may call. Commits unless the block raises."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    daily_backup(db_path)
    db = sqlite3.connect(db_path, timeout=30)
    try:
        db.row_factory = sqlite3.Row
        _migrate(db)
        yield db
        db.commit()
    finally:
        db.close()
