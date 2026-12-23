"""Library database, playlist import and matching, set building, chaos dial. Job C."""

from __future__ import annotations

from pathlib import Path

from dj.contracts import (
    ChaosContext,
    MatchReport,
    PlannedTransition,
    PlaylistImport,
    ScanReport,
    SetState,
    WildDecision,
)


class Library:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def scan(self, folder: Path) -> ScanReport:
        raise NotImplementedError("job C")


def import_playlist(url_or_id: str) -> PlaylistImport:
    """Playlist metadata only."""
    raise NotImplementedError("job C")


def match_playlist(playlist_id: str) -> MatchReport:
    raise NotImplementedError("job C")


def confirm_match(playlist_id: str, position: int, accept: bool) -> MatchReport:
    """Accept or reject one fuzzy match, then return the updated report."""
    raise NotImplementedError("job C")


class SetBuilder:
    def __init__(self, library: Library) -> None:
        self.library = library

    def next(self, state: SetState) -> PlannedTransition:
        raise NotImplementedError("job C")


class ChaosDial:
    def decide(self, ctx: ChaosContext) -> WildDecision:
        raise NotImplementedError("job C")
