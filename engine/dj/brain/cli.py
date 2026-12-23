"""`python -m dj.brain <command>`, and the functions `python -m dj` can call."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dj.brain.library import Library
from dj.brain.matcher import match_playlist
from dj.brain.playlist import PlaylistError, import_playlist, write_missing_csv
from dj.brain.simulate import format_set, simulate
from dj.config import load_config, to_path
from dj.contracts import MatchEntry, MatchReport
from dj.files import library_info


def format_report(report: MatchReport, library: Library) -> str:
    def line(entry: MatchEntry) -> str:
        wanted = f"{entry.item.position + 1:3d}. {', '.join(entry.item.artists)} - {entry.item.title}"
        track = library.track(entry.track_id.root) if entry.track_id else None
        found = f"  ->  {track.artist} - {track.title}" if track else ""
        return f"{wanted}  [{entry.score:.0f}]{found}"

    groups = (
        ("Matched", report.matched),
        ("Fuzzy, needs your OK", report.fuzzy),
        ("Missing", report.missing),
    )
    return "\n\n".join(
        "\n".join([f"{heading} ({len(entries)})", *map(line, entries)]) for heading, entries in groups
    )


def match_command(url_or_id: str) -> int:
    config = load_config()
    try:
        playlist = import_playlist(url_or_id, db_path=config.db_path)
    except PlaylistError as error:
        print(error, file=sys.stderr)
        return 1
    report = match_playlist(playlist.playlist_id, db_path=config.db_path)
    print(f"{playlist.name}: {len(playlist.items)} songs\n")
    print(format_report(report, Library(config.db_path)))
    target = config.out_dir / "missing.csv"
    write_missing_csv(report, target)
    print(f"\nMissing list written to {target}")
    return 0


def _scan(folder: Path | None) -> int:
    info = library_info(folder)
    if folder is None or info.status != "ok":
        print(info.message, file=sys.stderr)
        return 1
    print(Library(load_config().db_path).scan(folder).model_dump_json(indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="dj.brain")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("scan", help="scan a folder (default: DJ_LIBRARY)").add_argument("folder", nargs="?")
    commands.add_parser("match-playlist", help="import and match a playlist").add_argument("playlist")
    cmd = commands.add_parser("simulate", help="print the set the brain would play, no audio")
    cmd.add_argument("--minutes", type=float, default=60)
    cmd.add_argument("--seed", type=int, default=1)
    cmd.add_argument("--chaos", type=int, default=1, choices=range(4))
    args = parser.parse_args(argv)

    config = load_config()
    if args.command == "scan":
        return _scan(to_path(args.folder) if args.folder else config.library)
    if args.command == "match-playlist":
        return match_command(args.playlist)
    library = Library(config.db_path)
    if library.count() < 2:
        print("Scan a library with at least two tracks first.", file=sys.stderr)
        return 1
    print(format_set(simulate(library, args.minutes * 60, seed=args.seed, chaos=args.chaos)))
    return 0
