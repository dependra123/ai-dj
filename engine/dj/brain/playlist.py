"""YT Music playlist import. Metadata only: titles, artists, albums, lengths and order."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

from dj.brain.db import connect, utc_now
from dj.config import load_config
from dj.contracts import MatchReport, PlaylistImport, PlaylistItem

_ID = re.compile(r"^[A-Za-z0-9_-]{2,}$")


class PlaylistError(Exception):
    """A playlist that can't be read, with a message fit to show."""


class PlaylistClient(Protocol):
    def get_playlist(self, playlistId: str, limit: int | None = ...) -> dict[str, Any]: ...


def parse_playlist_id(url_or_id: str) -> str:
    text = url_or_id.strip().strip("\"'").strip()
    if "/" in text or "?" in text:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        host = parts.hostname or ""
        if host != "youtu.be" and host != "youtube.com" and not host.endswith(".youtube.com"):
            raise PlaylistError(f"Not a YouTube Music link: {url_or_id}")
        found = parse_qs(parts.query).get("list", [""])[0]
        if not found and "/browse/" in parts.path:
            found = parts.path.rsplit("/", 1)[-1]
        text = found
    text = text.removeprefix("VL")  # browse ids carry this prefix
    if not _ID.match(text):
        raise PlaylistError(f"Can't find a playlist id in: {url_or_id}")
    return text


def _duration(track: dict[str, Any]) -> float | None:
    if track.get("duration_seconds") is not None:
        return float(track["duration_seconds"])
    seconds = 0
    for part in str(track.get("duration") or "").split(":"):
        if not part.isdigit():
            return None
        seconds = seconds * 60 + int(part)
    return float(seconds)


def _items(data: dict[str, Any]) -> list[PlaylistItem]:
    items: list[PlaylistItem] = []
    for track in data.get("tracks") or []:
        title = str(track.get("title") or "").strip()
        if not title:
            continue
        album = track.get("album")
        items.append(
            PlaylistItem(
                position=len(items),
                title=title,
                artists=[a["name"] for a in track.get("artists") or [] if a.get("name")],
                album=album.get("name") if isinstance(album, dict) else album,
                duration_s=_duration(track),
            )
        )
    return items


def import_playlist(
    url_or_id: str, *, db_path: Path | None = None, client: PlaylistClient | None = None
) -> PlaylistImport:
    """Fetch a playlist's track list without signing in, and store it."""
    playlist_id = parse_playlist_id(url_or_id)
    try:
        if client is None:
            from ytmusicapi import YTMusic

            client = YTMusic()
        data = client.get_playlist(playlist_id, limit=None)
        name, items = str(data.get("title") or playlist_id), _items(data)
    except Exception as error:  # ytmusicapi raises plain Exception, KeyError and requests errors alike
        raise PlaylistError(
            f"Couldn't read playlist {playlist_id}. Check the link and that the playlist is Public or "
            f"Unlisted (private ones need a sign-in, which isn't built). ({type(error).__name__}: {error})"
        ) from error
    if not items:
        raise PlaylistError(f"Playlist {playlist_id} has no tracks that can be read without signing in.")
    result = PlaylistImport(playlist_id=playlist_id, name=name, imported_at=utc_now(), items=items)
    _store(db_path or load_config().db_path, result)
    return result


def _store(db_path: Path, playlist: PlaylistImport) -> None:
    """Replace the stored copy. Your earlier yes/no answers follow their songs to new positions."""
    with connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        answers = {
            (row["title"], row["artists"]): (row["confirmed_id"], row["rejected_ids"])
            for row in db.execute(
                "SELECT * FROM playlist_items WHERE playlist_id = ?", (playlist.playlist_id,)
            )
        }
        db.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (playlist.playlist_id,))
        db.execute(
            "INSERT OR REPLACE INTO playlists VALUES(?, 'ytmusic', ?, ?, ?)",
            (playlist.playlist_id, playlist.playlist_id, playlist.name, playlist.imported_at),
        )
        for item in playlist.items:
            artists = json.dumps(item.artists)
            confirmed, rejected = answers.get((item.title, artists), (None, "[]"))
            db.execute(
                """INSERT INTO playlist_items(playlist_id, position, title, artists, album, duration_s,
                                              confirmed_id, rejected_ids) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    playlist.playlist_id, item.position, item.title, artists, item.album, item.duration_s,
                    confirmed, rejected,
                ),
            )


def write_missing_csv(report: MatchReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as file:  # BOM so Excel reads accents
        writer = csv.writer(file)
        writer.writerow(["position", "artists", "title", "album", "duration_s", "best_score"])
        for entry in report.missing:
            item = entry.item
            texts = [", ".join(item.artists), item.title, item.album or ""]
            # A leading = + - @ would run as a formula in Excel.
            texts = [f"'{v}" if v[:1] in ("=", "+", "-", "@") else v for v in texts]
            writer.writerow([item.position + 1, *texts, item.duration_s or "", round(entry.score, 1)])
