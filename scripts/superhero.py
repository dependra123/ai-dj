"""Install the rated Superhero grid with the app closed. Undo removes only the sidecar."""

import argparse
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from dj.analysis import cache, override
from dj.contracts import Analysis

TRACK = "39731104e3504715"


def install(data: Path, backup: Path, source: Path) -> None:
    folder = data / "cache" / TRACK
    stored = Analysis.model_validate_json((folder / "analysis.json").read_bytes())
    if stored.track_id != TRACK or not (folder / "measurements.npz").is_file():
        raise ValueError("Missing Superhero analysis")
    chosen = override.BeatOverride.model_validate_json(source.read_bytes())
    if (folder / override.FILE).exists():
        raise FileExistsError("An override already exists")
    backup.mkdir(parents=True, exist_ok=False)
    dest = backup / "cache" / TRACK
    dest.mkdir(parents=True)
    for name in ("analysis.json", "measurements.npz", "waveform.json"):
        if (folder / name).is_file():
            shutil.copy2(folder / name, dest / name)
    uri = (data / "dj.db").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db, closing(sqlite3.connect(backup / "dj.db")) as copy:
        db.backup(copy)
    cache.write_model(dest / override.FILE, chosen)
    if override.apply(dest, stored) is stored:
        raise ValueError("Cannot apply the grid to the stored measurements")
    override.install(data, TRACK, dest / override.FILE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "undo"])
    parser.add_argument("data", type=Path)
    parser.add_argument("backup", type=Path, help="New backup directory used for this installation")
    parser.add_argument("source", nargs="?", type=Path)
    args = parser.parse_args()
    if args.action == "install":
        if args.source is None:
            parser.error("Supply the allin1 JSON file")
        install(args.data, args.backup, args.source)
    else:
        relative = Path("cache") / TRACK / override.FILE
        if (args.data / relative).read_bytes() != (args.backup / relative).read_bytes():
            parser.error("Override has changed since installation")
        override.remove(args.data, TRACK)
