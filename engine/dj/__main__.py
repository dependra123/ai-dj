"""Command line entry point: `python -m dj <command>`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dj.config import load_config, to_path


def _path(text: str) -> Path:
    path = Path(text)
    return path if path.is_absolute() else Path.cwd() / path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dj")
    commands = parser.add_subparsers(dest="command", required=True)

    cmd = commands.add_parser("analyze", help="analyse a file or folder and cache the result")
    cmd.add_argument("target", type=_path)
    cmd.add_argument("--force", action="store_true")

    cmd = commands.add_parser("blend", help="render a transition between two songs")
    cmd.add_argument("a", type=_path)
    cmd.add_argument("b", type=_path)
    cmd.add_argument("--transition", default="bass_swap")
    cmd.add_argument("--out", type=_path, default=Path("mix.wav"))

    cmd = commands.add_parser("match-playlist", help="match a YT Music playlist against the library")
    cmd.add_argument("playlist")

    cmd = commands.add_parser("scan", help="scan the library folder (default: DJ_LIBRARY)")
    cmd.add_argument("folder", nargs="?")

    cmd = commands.add_parser("palette", help="write out/palettes.html for a file or folder")
    cmd.add_argument("target", type=_path)

    cmd = commands.add_parser("stems", help="split a folder into stems (overnight)")
    cmd.add_argument("folder", type=_path)

    cmd = commands.add_parser("render-moves", help="render every wild move between two songs")
    cmd.add_argument("a", type=_path)
    cmd.add_argument("b", type=_path)

    cmd = commands.add_parser("fxbank", help="AI effects bank")
    cmd.add_argument("action", choices=["build", "audition"])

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
            from dj.server import serve

            serve(args.port, args.token, exit_with_parent=args.exit_with_parent)
        case "analyze":
            from dj import analysis
            from dj.files import iter_audio_files

            targets = iter_audio_files(args.target) if args.target.is_dir() else [args.target]
            for path in targets:
                result = analysis.analyze(path, force=args.force)
                print(f"{result.bpm:6.1f}  {result.key.camelot:>3}  {path.name}")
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
            from dj.brain import import_playlist, match_playlist

            report = match_playlist(import_playlist(args.playlist).playlist_id)
            print(report.model_dump_json(indent=2))
        case "palette":
            from dj.art import write_report

            write_report(args.target, config.out_dir / "palettes.html")
        case "stems":
            from dj.analysis.stems import separate_folder

            separate_folder(args.folder)
        case "render-moves":
            from dj.engine.fx.moves import render_moves

            render_moves(args.a, args.b, config.out_dir / "moves")
        case "fxbank":
            from dj.ai.fxbank import FxBank

            bank = FxBank(config.fxbank_dir)
            if args.action == "build":
                bank.build()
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
    sys.exit(main())
