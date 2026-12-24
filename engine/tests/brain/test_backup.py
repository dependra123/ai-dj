from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from dj.brain import backup
from dj.brain.db import connect


@pytest.fixture(autouse=True)
def fresh() -> Iterator[None]:
    backup._tried.clear()
    yield
    backup._tried.clear()


def make(path: Path) -> None:
    with connect(path) as db:
        db.execute("INSERT INTO plays(track_id, started_at) VALUES ('a', 'now')")


def backups(path: Path) -> list[str]:
    return sorted(p.name for p in (path.parent / "backups").glob("*"))


def plays(path: Path) -> int:
    with closing(sqlite3.connect(path)) as db:
        return int(db.execute("SELECT count(*) FROM plays").fetchone()[0])


def test_copies_once_a_day_before_the_write(tmp_path: Path) -> None:
    path = tmp_path / "dj.db"
    make(path)
    assert backups(path) == []  # there was nothing to copy
    make(path)
    (name,) = backups(path)
    assert plays(path.parent / "backups" / name) == 1  # as it was before this write
    backup._tried.clear()  # the app starts again the same day
    make(path)
    assert backups(path) == [name]
    assert plays(path.parent / "backups" / name) == 1


def test_keeps_the_last_three(tmp_path: Path) -> None:
    path = tmp_path / "dj.db"
    make(path)
    (tmp_path / "backups").mkdir()
    for day in (1, 2, 3):
        (tmp_path / "backups" / f"dj-2000-01-0{day}.db").write_bytes(b"old")
    backup.daily_backup(path)
    names = backups(path)
    assert len(names) == 3
    assert names[:2] == ["dj-2000-01-02.db", "dj-2000-01-03.db"]


@pytest.mark.parametrize("broken", [b"not a database" * 1000, b""])
def test_a_broken_database_replaces_nothing(tmp_path: Path, broken: bytes) -> None:
    path = tmp_path / "dj.db"
    path.write_bytes(broken)
    (tmp_path / "backups").mkdir()
    old = [f"dj-2000-01-0{day}.db" for day in (1, 2, 3)]
    for name in old:
        (tmp_path / "backups" / name).write_bytes(b"good")
    backup.daily_backup(path)  # must not raise
    assert backups(path) == old


def test_a_locked_database_does_not_hang(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "dj.db"
    make(path)
    monkeypatch.setattr(backup, "TIMEOUT_S", 0.2)
    with closing(sqlite3.connect(path)) as holder:
        holder.execute("PRAGMA locking_mode=EXCLUSIVE")
        holder.execute("DELETE FROM plays")
        holder.commit()
        backup.daily_backup(path)
    assert backups(path) == []
