"""Command line entry point: `python -m dj <command>`."""

from __future__ import annotations

import argparse
import multiprocessing
import sys
from pathlib import Path

from dj.config import load_config, to_path
from dj.lifeline import exit_when_stdin_closes, leave


def _path(text: str) -> Path:
    path = Path(text)
    return path if path.is_absolute() else Path.cwd() / path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dj")
    commands = parser.add_subparsers(dest="command", required=True)

    cmd = commands.add_parser("analyze", help="analyse a file or folder and cache the result")
    cmd.add_argument("target", type=_path)
    cmd.add_argument("--force", action="store_true")

    cmd = commands.add_parser("prepare", help="measure the library's new songs (the app runs this)")
    cmd.add_argument("folder", type=_path)
    cmd.add_argument("--exit-with-parent", action="store_true", help="quit when stdin closes")

    cmd = commands.add_parser("blend", help="render a transition between two songs")
    cmd.add_argument("a", type=_path)
    cmd.add_argument("b", type=_path)
    cmd.add_argument("--transition", default="bass_swap")
    cmd.add_argument("--out", type=_path, default=Path("mix.wav"))

    cmd = commands.add_parser("match-playlist", help="match a YT Music playlist against the library")
    cmd.add_argument("playlist")

    cmd = commands.add_parser("scan", help="scan the library folder (default: DJ_LIBRARY)")
    cmd.add_argument("folder", nargs="?")

    cmd = commands.add_parser("tag-lyrics", help="have the LLM tag each song's cached words")
    cmd.add_argument("--limit", type=int, help="tag at most this many untagged songs")

    commands.add_parser("pair-lyrics", help="have the LLM pair lines across tagged songs")

    cmd = commands.add_parser("palette", help="write out/palettes.html for a file or folder")
    cmd.add_argument("target", type=_path)

    cmd = commands.add_parser("stems", help="split a folder into stems (overnight)")
    cmd.add_argument("folder", type=_path)

    cmd = commands.add_parser("plan-mixes", help="work out the best mixes between songs ahead of time")
    if "plan-mixes" in sys.argv[1:2]:  # a second to import, which `serve` shouldn't wait for
        from dj.mixplan.cli import add_arguments

        add_arguments(cmd)

    cmd = commands.add_parser("render-moves", help="render every wild move between two songs")
    cmd.add_argument("a", type=_path)
    cmd.add_argument("b", type=_path)

    cmd = commands.add_parser("fxbank", help="AI effects bank")
    cmd.add_argument("action", choices=["build", "audition"])
    cmd.add_argument("--small", action="store_true", help="only the 28-clip trial bank")

    cmd = commands.add_parser("serve", help="run the engine for the desktop app")
    cmd.add_argument("--port", type=int, default=0)
    cmd.add_argument("--token", required=True)
    cmd.add_argument("--exit-with-parent", action="store_true", help="quit when stdin closes")
    return parser


def run(args: argparse.Namespace) -> int:
    # Imports stay inside each command so `serve` never waits for torch.
    config = load_config()
    match args.command:
        case "serve":
            from dj.session import Session

            Session(config).serve(args.port, args.token, exit_with_parent=args.exit_with_parent)
            leave()
        case "prepare":
            from dj import analysis, art
            from dj.brain import Library

            if args.exit_with_parent:
                exit_when_stdin_closes()
            library = Library(config.db_path)
            wanted = [t for t in library.tracks() if analysis.load_cached(t.id) is None]
            songs = [Path(t.path) for t in wanted if args.folder in Path(t.path).parents]
            for song in songs:  # quick, so colours show up first
                try:
                    art.palette(art.extract_cover(song))
                except Exception as error:
                    print(f"{song.name}: no colours: {error}", file=sys.stderr)
            results = analysis.analyze_many(songs, workers=2, quiet=True)
            code = 1 if any(r.error for r in results) else 0
            if args.exit_with_parent:
                leave(code)
            return code
        case "analyze":
            from dj import analysis
            from dj.files import iter_audio_files

            targets = iter_audio_files(args.target) if args.target.is_dir() else [args.target]
            results = analysis.analyze_many(targets, force=args.force)
            return 1 if any(r.error for r in results) else 0
        case "blend":
            from dj.engine import render_offline

            render_offline(args.a, args.b, args.transition, args.out)
        case "scan":
            from dj.brain import Library
            from dj.files import library_info

            folder = to_path(args.folder) if args.folder else config.library
            info = library_info(folder)
            if folder is None or info.status != "ok":
                print(info.message, file=sys.stderr)
                return 1
            print(Library(config.db_path).scan(folder).model_dump_json(indent=2))
        case "match-playlist":
            from dj.brain.cli import match_command

            return match_command(args.playlist)
        case "tag-lyrics":
            from dj.brain.tags import tag_command

            return tag_command(args.limit)
        case "pair-lyrics":
            from dj.brain.pairings import pair_command

            return pair_command()
        case "palette":
            from dj.art import write_report

            write_report(args.target, config.out_dir / "palettes.html")
        case "stems":
            from dj.analysis.stems import separate_folder

            separate_folder(args.folder)
        case "plan-mixes":
            from dj.mixplan.cli import run as plan_mixes

            return plan_mixes(args)
        case "render-moves":
            from dj.engine.fx.moves import render_moves

            render_moves(args.a, args.b, config.out_dir / "moves")
        case "fxbank":
            from dj.ai.fxbank import FxBank, default_plan, small_plan

            bank = FxBank(config.fxbank_dir, sa3_python=config.sa3_python)
            if args.action == "build":
                bank.build(small_plan() if args.small else default_plan())
            else:
                bank.audition(config.out_dir / "fxbank.html")
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        return run(_parser().parse_args())
    except NotImplementedError as error:
        print(f"Not built yet ({error}).", file=sys.stderr)
        return 2


if __name__ == "__main__":
    multiprocessing.freeze_support()  # the packaged app starts itself again for each analysis process
    sys.exit(main())
