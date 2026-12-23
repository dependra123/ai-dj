"""Match playlist entries to library files: matched (90+), fuzzy (75 to 89, needs an OK) or missing."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz

from dj.brain.db import connect
from dj.brain.text import artist_names, normalize_title, version_tags
from dj.config import load_config
from dj.contracts import MatchEntry, MatchReport, PlaylistItem, TrackId

MATCHED = 90.0
FUZZY = 75.0
DURATION_CLOSE_S = 4.0
DURATION_FAR_S = 30.0
DURATION_BOOST = 5.0
_BELOW_FUZZY = FUZZY - 1
_BELOW_MATCHED = MATCHED - 1
_PART = re.compile(r"[(\[]\s*((?:pt|part)\.?\s*\d+)\s*[)\]]", re.IGNORECASE)


@dataclass(frozen=True)
class _Song:
    title: str
    artists: list[str]
    versions: frozenset[str]
    numbers: tuple[str, ...]
    duration_s: float | None


def _song(title: str, artists: list[str], duration_s: float | None) -> _Song:
    # Brackets are dropped before comparing, but a bracketed part number must survive.
    clean = normalize_title(_PART.sub(r" \1 ", title))
    return _Song(
        title=clean,
        artists=artist_names(artists, title),
        versions=version_tags(title),
        numbers=tuple(sorted(re.findall(r"\d+", clean))),
        duration_s=duration_s or None,
    )


def _score(item: _Song, track: _Song) -> float:
    title = fuzz.ratio(item.title, track.title)
    if title < 60:  # nothing below can lift this out of "missing"
        return min(title, _BELOW_FUZZY)
    caps = [100.0]
    if item.artists and track.artists:
        pairs = [(a, b) for a in item.artists for b in track.artists]
        base = max(fuzz.ratio(f"{a} - {item.title}", f"{b} - {track.title}") for a, b in pairs)
        if max(fuzz.ratio(a, b) for a, b in pairs) < 70:  # same title, someone else's song
            caps.append(_BELOW_FUZZY)
        elif item.artists[0] not in track.artists and track.artists[0] not in item.artists:
            # A shared guest or a near-spelling of the lead can't establish identity.
            caps.append(_BELOW_MATCHED)
    else:
        base = title
        caps.append(_BELOW_MATCHED)
    if title < FUZZY:
        caps.append(_BELOW_FUZZY)
    elif title < MATCHED:
        caps.append(_BELOW_MATCHED)
    if item.numbers != track.numbers:  # "Pt. 2" is not "Pt. 3"
        caps.append(_BELOW_FUZZY)
    if item.versions != track.versions:  # original against remix: ask
        caps.append(_BELOW_MATCHED)
    if item.duration_s and track.duration_s:
        apart = abs(item.duration_s - track.duration_s)
        if apart <= DURATION_CLOSE_S:
            base += DURATION_BOOST
        elif apart > DURATION_FAR_S:
            caps.append(_BELOW_MATCHED)
    return float(min(base, *caps))


def _closeness(item: _Song, track: _Song) -> float:
    if item.duration_s and track.duration_s:
        return -abs(item.duration_s - track.duration_s)
    return -DURATION_FAR_S


def _best(item: PlaylistItem, songs: list[tuple[str, _Song]], rejected: set[str]) -> tuple[str | None, float]:
    wanted = _song(item.title, item.artists, item.duration_s)
    ranked = [
        (_score(wanted, song), _closeness(wanted, song), key)
        for key, song in songs
        if key not in rejected
    ]
    if not ranked:
        return None, 0.0
    score, _, key = max(ranked, key=lambda r: (r[0], r[1]))
    return key, score


def match_playlist(playlist_id: str, *, db_path: Path | None = None) -> MatchReport:
    """Match a stored playlist against the library as it is now, and remember the result."""
    db_path = db_path or load_config().db_path
    with connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        return _match(db, playlist_id, _library_songs(db))


def _library_songs(db: sqlite3.Connection) -> list[tuple[str, _Song]]:
    return [
        (row["id"], _song(row["title"], [row["artist"]], row["duration_s"]))
        for row in db.execute("SELECT id, title, artist, duration_s FROM tracks ORDER BY artist, title, path")
    ]


def _match(db: sqlite3.Connection, playlist_id: str, songs: list[tuple[str, _Song]]) -> MatchReport:
    present = {key for key, _ in songs}
    matched: list[MatchEntry] = []
    fuzzy: list[MatchEntry] = []
    missing: list[MatchEntry] = []
    if not db.execute("SELECT 1 FROM playlists WHERE id = ?", (playlist_id,)).fetchone():
        raise LookupError(f"Playlist {playlist_id} has not been imported.")
    rows = db.execute(
        "SELECT * FROM playlist_items WHERE playlist_id = ? ORDER BY position", (playlist_id,)
    ).fetchall()
    updates = []
    for row in rows:
        item = PlaylistItem(
            position=row["position"],
            title=row["title"],
            artists=json.loads(row["artists"]),
            album=row["album"],
            duration_s=row["duration_s"],
        )
        used: str | None = None  # only matched entries count towards the set
        if row["confirmed_id"] in present:
            used, score = row["confirmed_id"], row["match_score"] or MATCHED
            matched.append(MatchEntry(item=item, track_id=TrackId(used), score=score))
        else:
            key, score = _best(item, songs, set(json.loads(row["rejected_ids"])))
            if key and score >= MATCHED:
                used = key
                matched.append(MatchEntry(item=item, track_id=TrackId(key), score=score))
            elif key and score >= FUZZY:
                fuzzy.append(MatchEntry(item=item, track_id=TrackId(key), score=score))
            else:
                missing.append(MatchEntry(item=item, track_id=None, score=score))
        updates.append((used, score, playlist_id, item.position))
    db.executemany(
        "UPDATE playlist_items SET track_id = ?, match_score = ? WHERE playlist_id = ? AND position = ?",
        updates,
    )
    return MatchReport(playlist_id=playlist_id, matched=matched, fuzzy=fuzzy, missing=missing)


def confirm_match(
    playlist_id: str, position: int, accept: bool, *, db_path: Path | None = None
) -> MatchReport:
    """Accept or reject one fuzzy match, then return the updated report."""
    db_path = db_path or load_config().db_path
    with connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        songs = _library_songs(db)
        report = _match(db, playlist_id, songs)
        entry = next((e for e in report.fuzzy if e.item.position == position), None)
        if entry is None or entry.track_id is None:
            raise LookupError(f"Position {position} of {playlist_id} has no fuzzy match to settle.")
        key = entry.track_id.root
        where = "WHERE playlist_id = ? AND position = ?"
        if accept:
            db.execute(
                f"UPDATE playlist_items SET confirmed_id = ?, match_score = ? {where}",
                (key, entry.score, playlist_id, position),
            )
        else:
            row = db.execute(
                f"SELECT rejected_ids FROM playlist_items {where}", (playlist_id, position)
            ).fetchone()
            db.execute(
                f"UPDATE playlist_items SET rejected_ids = ? {where}",
                (json.dumps([*json.loads(row["rejected_ids"]), key]), playlist_id, position),
            )
        return _match(db, playlist_id, songs)
