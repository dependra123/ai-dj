"""The library database: folder scan, track queries, requests, plays and the decision log.

Every method opens its own connection, so a Library can be shared between threads.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from itertools import batched
from pathlib import Path
from typing import Any, Literal, get_args

import mutagen
from pydantic import ValidationError

from dj.analysis.voices import resolve
from dj.brain.db import connect, utc_now
from dj.brain.text import fold
from dj.contracts import Analysis, RequestItem, ScanError, ScanReport, Track
from dj.files import iter_audio_files, library_info, os_path, track_id

RequestStatus = Literal["queued", "scheduled", "played", "rejected"]
_TRACK_NUMBER = re.compile(r"^\s*\d{1,3}\s*(?:-|\.|_)\s+")
_scanning = threading.Lock()  # two scans at once would fight over the same rows
_GRID_LIMIT = 8


@dataclass(frozen=True, slots=True)
class Ranking:
    bpm: float
    camelot: str
    energy: float

    @classmethod
    def from_analysis(cls, analysis: Analysis) -> Ranking:
        # Bar energies are scaled per song. Loudness and tempo help distinguish tracks.
        bars = analysis.energy_per_bar
        shape = sum(bars) / len(bars) if bars else 0.5
        loud = min(1.0, max(0.0, (analysis.loudness_lufs + 18) / 12))
        fast = min(1.0, max(0.0, (analysis.bpm - 70) / 110))
        return cls(analysis.bpm, analysis.key.camelot, 0.4 * shape + 0.35 * loud + 0.25 * fast)


@dataclass
class _Found:
    """One audio file seen by a scan."""

    id: str
    path: str
    title: str
    artist: str
    album: str
    duration_s: float
    sample_rate: int
    mtime: float
    size: int


def _norm_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _is_under(path: str, folder: str) -> bool:
    path, folder = _norm_path(path), _norm_path(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _raise_read_error(error: Exception) -> None:
    # Mutagen can wrap a transient read failure as a parser error. Keep the stored row.
    for cause in (error.__cause__, error.__context__):
        if isinstance(cause, OSError):
            raise cause from None


def _tag(tags: Any, easy_key: str, id3_key: str) -> str:
    if tags is None:
        return ""
    for key in (easy_key, id3_key):
        try:
            value = tags.get(key)
        except (KeyError, ValueError) as error:  # some tag types reject keys they can't store
            _raise_read_error(error)
            continue
        if value is None:
            continue
        values = getattr(value, "text", value)  # ID3 frames keep their strings in .text
        if isinstance(values, str):
            values = [values]
        joined = ", ".join(str(v).strip() for v in values if str(v).strip())
        if joined:
            return joined
    return ""


def _from_filename(path: Path) -> tuple[str, str]:
    """(artist, title) from "01 - Artist - Title"."""
    stem = _TRACK_NUMBER.sub("", path.stem).strip() or path.stem
    artist, sep, title = stem.partition(" - ")
    return (artist.strip(), title.strip()) if sep else ("", stem)


def _read_metadata(path: Path) -> tuple[str, str, str, float, int] | None:
    """(title, artist, album, duration_s, sample_rate), or None if this isn't readable audio."""
    with open(os_path(path), "rb") as file:
        audio = mutagen.File(file, easy=True)
    if audio is None or audio.info is None:
        return None
    file_artist, file_title = _from_filename(path)
    duration = max(0.0, float(getattr(audio.info, "length", 0) or 0))
    # Opus always decodes at 48 kHz and reports no rate of its own.
    rate = int(getattr(audio.info, "sample_rate", 0) or (48_000 if path.suffix.lower() == ".opus" else 0))
    return (
        _tag(audio.tags, "title", "TIT2") or file_title,
        _tag(audio.tags, "artist", "TPE1") or file_artist,
        _tag(audio.tags, "album", "TALB"),
        duration,
        rate,
    )


def _to_track(row: sqlite3.Row) -> Track:
    return Track(
        id=row["id"],
        path=row["path"],
        title=row["title"],
        artist=row["artist"],
        album=row["album"],
        duration_s=row["duration_s"],
        sample_rate=row["sample_rate"],
        added_at=row["added_at"],
    )


def _to_request(row: sqlite3.Row) -> RequestItem:
    return RequestItem(
        id=row["id"],
        track_id=row["track_id"],
        requested_by=row["requested_by"],
        votes=row["votes"],
        hype=bool(row["hype"]),
        status=row["status"],
        created_at=row["created_at"],
    )


def _request(db: sqlite3.Connection, request_id: str) -> RequestItem:
    row = db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
    if row is None:
        raise LookupError(f"No request {request_id}.")
    return _to_request(row)


class Library:
    def __init__(self, db_path: Path, cache_dir: Path | None = None) -> None:
        self.db_path = db_path
        self.cache_dir = cache_dir or db_path.parent / "cache"
        self._cache_lock = threading.Lock()
        self._rankings: dict[str, tuple[tuple[int, int], Ranking | None]] = {}
        self._analyses: OrderedDict[str, Analysis] = OrderedDict()

    # -- scanning ---------------------------------------------------------------------------------

    def scan(self, folder: Path) -> ScanReport:
        """Make the database match the folder. Reads the folder, never writes to it."""
        with _scanning:
            return self._scan(Path(os.path.abspath(folder)))

    def _scan(self, folder: Path) -> ScanReport:
        info = library_info(folder)
        if info.status != "ok":
            errors = [] if info.status == "empty" else [ScanError(path=str(folder), message=info.message)]
            return self._report(folder, info.status, errors)

        with connect(self.db_path) as db:
            known = {row["id"]: row for row in db.execute("SELECT * FROM tracks")}
        by_path = {_norm_path(row["path"]): row for row in known.values()}

        errors = []
        unread: list[str] = []  # folders and files we couldn't read: their rows stay

        def on_error(path: Path, error: OSError) -> None:
            unread.append(str(path))
            errors.append(ScanError(path=str(path), message=error.strerror or str(error)))

        def inspect(path: Path) -> _Found | ScanError | OSError:
            try:
                item = self._inspect(path, by_path.get(_norm_path(str(path))))
            except OSError as error:
                return error
            except UnicodeError:
                return ScanError(path=repr(str(path)), message="The file name is not valid text.")
            if item is None:
                return ScanError(path=str(path), message="Not a readable audio file.")
            return item

        # Overlap the bounded reads for track_id. Keep walk order for duplicate selection
        # and limit outstanding work even on libraries with thousands of files.
        found: dict[str, list[_Found]] = {}
        with ThreadPoolExecutor(max_workers=4) as workers:
            for batch in batched(iter_audio_files(folder, on_error), 64):
                for path, result in zip(batch, workers.map(inspect, batch), strict=True):
                    if isinstance(result, OSError):
                        on_error(path, result)
                    elif isinstance(result, ScanError):
                        errors.append(result)
                    else:
                        found.setdefault(result.id, []).append(result)

        if not found:  # the drive went away mid-scan, or nothing is readable: change nothing
            return self._report(folder, "ok", errors)

        chosen: dict[str, _Found] = {}
        duplicates = 0
        for key, copies in found.items():
            old = known.get(key)
            keep = next((c for c in copies if old and _norm_path(c.path) == _norm_path(old["path"])), None)
            chosen[key] = keep or copies[0]
            duplicates += len(copies) - 1

        removed = [
            key
            for key, row in known.items()
            if key not in chosen
            and not (_is_under(row["path"], str(folder)) and any(_is_under(row["path"], u) for u in unread))
        ]
        added = updated = unchanged = 0
        rows = []
        for key, item in chosen.items():
            old = known.get(key)
            if old is None:
                added += 1
            elif any(old[c] != getattr(item, c) for c in ("path", "title", "artist", "album")):
                updated += 1
            else:
                unchanged += 1
            rows.append(
                (
                    key, item.path, item.title, item.artist, item.album, item.duration_s, item.mtime,
                    item.sample_rate, old["added_at"] if old else utc_now(), item.size,
                    self._cached_version(key, "analysis.json"), int(self.stems_ready(key)),
                    self._cached_version(key, "palette.json"),
                )
            )
        with connect(self.db_path) as db:
            db.executemany("DELETE FROM tracks WHERE id = ?", [(key,) for key in removed])
            # Park moving rows first, so two files that swapped names don't collide on UNIQUE(path).
            moving = [k for k, item in chosen.items() if k in known and known[k]["path"] != item.path]
            db.executemany("UPDATE tracks SET path = ? WHERE id = ?", [(f"\0{k}", k) for k in moving])
            db.executemany(
                """INSERT INTO tracks(id, path, title, artist, album, duration_s, mtime, sample_rate,
                                      added_at, size, analysed_v, stems_ready, palette_v)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET path=excluded.path, title=excluded.title,
                     artist=excluded.artist, album=excluded.album, duration_s=excluded.duration_s,
                     mtime=excluded.mtime, sample_rate=excluded.sample_rate, size=excluded.size,
                     analysed_v=excluded.analysed_v, stems_ready=excluded.stems_ready,
                     palette_v=excluded.palette_v""",
                rows,
            )
        return self._report(
            folder, "ok", errors, added=added, updated=updated, removed=len(removed),
            unchanged=unchanged, duplicates=duplicates,
        )

    def _inspect(self, path: Path, old: sqlite3.Row | None) -> _Found | None:
        stat = os.stat(os_path(path))
        text = str(path)
        text.encode("utf-8")  # SQLite can't store lone surrogates
        key = track_id(path)
        if old is not None and old["id"] == key and old["mtime"] == stat.st_mtime:
            return _Found(
                old["id"], text, old["title"], old["artist"], old["album"], old["duration_s"],
                old["sample_rate"], stat.st_mtime, stat.st_size,
            )
        try:
            metadata = _read_metadata(path)
        except OSError:
            raise
        except Exception as error:  # damaged files make mutagen raise nearly anything
            _raise_read_error(error)
            return None
        if metadata is None:
            return None
        return _Found(key, text, *metadata, stat.st_mtime, stat.st_size)

    def _report(
        self, folder: Path, status: Any, errors: list[ScanError], *, added: int = 0, updated: int = 0,
        removed: int = 0, unchanged: int = 0, duplicates: int = 0,
    ) -> ScanReport:
        return ScanReport(
            folder=str(folder), status=status, added=added, updated=updated, removed=removed,
            unchanged=unchanged, duplicates=duplicates, errors=errors, track_count=self.count(),
        )

    # -- cache ------------------------------------------------------------------------------------

    def _cached_version(self, key: str, name: str) -> int | None:
        try:
            data = json.loads((self.cache_dir / key / name).read_text(encoding="utf-8"))
            return int(data["version"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def ranking(self, key: str) -> Ranking | None:
        """Get only the numbers used for scoring, even after the full grid was evicted."""
        return self._cached_analysis(key, full=False)[0]

    def analysis(self, key: str) -> Analysis | None:
        """The cached analysis, or None. Never runs the analyser."""
        return self._cached_analysis(key, full=True)[1]

    def _cached_analysis(self, key: str, *, full: bool) -> tuple[Ranking | None, Analysis | None]:
        path = self.cache_dir / key / "analysis.json"
        try:
            picked = path.parent / "beat_override.json"
            stamp = (path.stat().st_mtime_ns, picked.stat().st_mtime_ns if picked.is_file() else 0)
        except OSError:
            return None, None
        with self._cache_lock:
            cached = self._rankings.get(key)
            if cached and cached[0] == stamp:
                if not full or cached[1] is None:
                    return cached[1], None
                if key in self._analyses:
                    self._analyses.move_to_end(key)
                    return cached[1], self._analyses[key]
        from dj.analysis import ANALYSIS_VERSION

        try:
            result = Analysis.model_validate_json(path.read_bytes())
        except (OSError, ValidationError):
            return None, None  # may be half written: try again next time
        from dj.analysis import override

        current = override.apply(path.parent, result) if result.version == ANALYSIS_VERSION else None
        ranking = Ranking.from_analysis(current) if current else None
        with self._cache_lock:
            self._rankings[key] = (stamp, ranking)
            self._analyses.pop(key, None)
            if current and full:
                self._analyses[key] = current
                if len(self._analyses) > _GRID_LIMIT:
                    self._analyses.popitem(last=False)
        return ranking, current

    def stems_ready(self, key: str) -> bool:
        stems = resolve(self.cache_dir / key)[0] / "stems"
        return all((stems / f"{name}.flac").is_file() for name in ("drums", "bass", "vocals", "other"))

    # -- tracks -----------------------------------------------------------------------------------

    def count(self) -> int:
        with connect(self.db_path) as db:
            return int(db.execute("SELECT COUNT(*) FROM tracks").fetchone()[0])

    def tracks(self, q: str = "") -> list[Track]:
        """Tracks whose artist and title contain every word of q. Ignores case and accents."""
        words = fold(q).split()
        if q.strip() and not words:  # only punctuation: match nothing, not everything
            return []
        with connect(self.db_path) as db:
            rows = db.execute("SELECT * FROM tracks").fetchall()
        hits = [
            track
            for track in map(_to_track, rows)
            if not words or all(word in fold(f"{track.artist} {track.title}") for word in words)
        ]
        return sorted(hits, key=lambda t: (fold(t.artist), fold(t.title), t.path))

    def track(self, key: str) -> Track | None:
        with connect(self.db_path) as db:
            row = db.execute("SELECT * FROM tracks WHERE id = ?", (key,)).fetchone()
        return _to_track(row) if row else None

    # -- requests ---------------------------------------------------------------------------------

    def add_request(self, key: str, name: str, hype: bool = False) -> RequestItem:
        """Queue a request. Asking again for a waiting track adds a vote instead."""
        with connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM tracks WHERE id = ?", (key,)).fetchone():
                raise LookupError(f"No track {key} in the library.")
            row = db.execute(
                "SELECT id FROM requests WHERE track_id = ? AND status IN ('queued','scheduled')", (key,)
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE requests SET votes = votes + 1, hype = MAX(hype, ?) WHERE id = ?",
                    (int(hype), row["id"]),
                )
                return _request(db, row["id"])
            request_id = uuid.uuid4().hex
            db.execute(
                "INSERT INTO requests VALUES(?,?,?,1,?,'queued',?)",
                (request_id, key, name.strip()[:40], int(hype), utc_now()),
            )
            return _request(db, request_id)

    def vote(self, request_id: str) -> RequestItem:
        """Add one vote to a waiting request. A played or rejected one comes back unchanged."""
        with connect(self.db_path) as db:
            db.execute(
                "UPDATE requests SET votes = votes + 1 WHERE id = ? AND status IN ('queued','scheduled')",
                (request_id,),
            )
            return _request(db, request_id)

    def requests(self) -> list[RequestItem]:
        """Queued and scheduled, most votes first, then oldest. Tracks that left the library are hidden."""
        with connect(self.db_path) as db:
            rows = db.execute(
                """SELECT r.* FROM requests r JOIN tracks t ON t.id = r.track_id
                   WHERE r.status IN ('queued','scheduled') ORDER BY r.votes DESC, r.created_at, r.rowid"""
            ).fetchall()
        return [_to_request(row) for row in rows]

    def set_request_status(self, request_id: str, status: RequestStatus) -> None:
        if status not in get_args(RequestStatus):
            raise ValueError(f"Unknown request status {status!r}.")
        with connect(self.db_path) as db:
            done = db.execute("UPDATE requests SET status = ? WHERE id = ?", (status, request_id))
            if not done.rowcount:
                raise LookupError(f"No request {request_id}.")

    # -- plays and decisions ----------------------------------------------------------------------

    def record_play(self, key: str, transition_in: str | None = None) -> int:
        with connect(self.db_path) as db:
            cursor = db.execute(
                "INSERT INTO plays(track_id, started_at, transition_in) VALUES(?,?,?)",
                (key, utc_now(), transition_in),
            )
            return int(cursor.lastrowid or 0)

    def end_play(self, play_id: int, skipped: bool = False) -> None:
        with connect(self.db_path) as db:
            db.execute(
                "UPDATE plays SET ended_at = ?, skipped = ? WHERE id = ?", (utc_now(), int(skipped), play_id)
            )

    def recent_ids(self, hours: float = 2.0) -> list[str]:
        """Tracks started in the last `hours`, newest first. Fills SetState.recent_ids."""
        with connect(self.db_path) as db:
            rows = db.execute(
                "SELECT track_id FROM plays WHERE started_at >= ? ORDER BY started_at DESC, id DESC",
                (utc_now(-timedelta(hours=hours)),),
            ).fetchall()
        return list(dict.fromkeys(row["track_id"] for row in rows))

    def log_decision(
        self, kind: str, reason: dict[str, Any], *, from_track: str | None = None,
        to_track: str | None = None, transition: str | None = None, tier: str | None = None,
    ) -> None:
        with connect(self.db_path) as db:
            db.execute(
                """INSERT INTO decisions(at, kind, from_track, to_track, transition, tier, reason_json)
                   VALUES(?,?,?,?,?,?,?)""",
                (utc_now(), kind, from_track, to_track, transition, tier, json.dumps(reason)),
            )

    def decisions(self, limit: int = 100) -> list[dict[str, Any]]:
        """Newest first."""
        with connect(self.db_path) as db:
            rows = db.execute("SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(row), "reason_json": json.loads(row["reason_json"])} for row in rows]
