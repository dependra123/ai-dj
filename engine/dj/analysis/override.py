"""A beat map picked by hand for one song, kept beside the measured one and never written into it.

<cache>/<track id>/beat_override.json holds beats, downbeats and tempo. Loading the analysis derives bars,
phrases and sections from them again. analysis.json and measurements.npz stay as measured, so deleting the
file brings the old map back. While it is there, a grid nudge is stored but has no effect.

    python -m dj.analysis.override install <track id> <map.json> --data <data folder>
    python -m dj.analysis.override remove <track id> --data <data folder>

<map.json> has "beats", "downbeats" and "bpm"; an allin1 output file does.
"""

from __future__ import annotations

import argparse
import logging
import re
from itertools import pairwise
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError, model_validator

from dj.contracts import Analysis

FILE = "beat_override.json"
log = logging.getLogger(__name__)


class BeatOverride(BaseModel):
    beats: list[float] = Field(min_length=8)
    downbeats: list[float] = Field(min_length=2)
    bpm: float = Field(ge=40, le=240)

    @model_validator(mode="after")
    def _is_a_grid(self) -> BeatOverride:
        for times in (self.beats, self.downbeats):
            if times[0] < 0 or any(a >= b for a, b in pairwise(times)):
                raise ValueError("beat times must be positive and rising")
        if not set(self.downbeats) <= set(self.beats):
            raise ValueError("every downbeat must be one of the beats")
        return self


def apply(where: Path, stored: Analysis) -> Analysis:
    """`stored`, or what it becomes under the override in this track's cache folder, if there is one."""
    path = where / FILE
    if not path.is_file():
        return stored

    from dataclasses import replace

    import numpy as np

    from dj.analysis import cache, pipeline

    chosen = cache.read_model(path, BeatOverride)
    measured = cache.read_measurements(where / "measurements.npz", stored.version)
    if chosen is None or measured is None:
        log.warning("%s cannot be applied, keeping the measured beats", path)
        return stored
    beats = np.array([t for t in chosen.beats if t < measured.duration_s - 0.005])
    ones = np.searchsorted(beats, [t for t in chosen.downbeats if len(beats) and t <= beats[-1]])
    if not len(ones):
        log.warning("%s has no downbeat inside the song, keeping the measured beats", path)
        return stored
    strength = np.zeros(len(beats))
    strength[ones] = 1.0
    # A person picked this map by ear, so nothing downstream should treat it as doubtful.
    given = replace(measured, beats=beats, strength=strength, bpm=chosen.bpm, bpm_confidence=1.0)
    return pipeline.assemble(stored.track_id, stored.version, given, None, ones)


def install(data: Path, track_id: str, source: Path) -> Path:
    """Check the map in `source` and put it beside this song's analysis in that data folder."""
    from dj.analysis import cache

    where = _folder(data, track_id)
    if not (where / "measurements.npz").is_file():
        raise LookupError(f"Track {track_id} has not been analysed in {data}")
    chosen = BeatOverride.model_validate_json(source.read_bytes())
    with cache.track_lock(where):
        cache.write_model(where / FILE, chosen)
    return where / FILE


def remove(data: Path, track_id: str) -> bool:
    """False if there was none."""
    path = _folder(data, track_id) / FILE
    if not path.is_file():
        return False
    path.unlink()
    return True


def _folder(data: Path, track_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{16}", track_id):
        raise ValueError(f"{track_id!r} is not a track id")
    return data / "cache" / track_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser("python -m dj.analysis.override", description="One song's beat map.")
    parser.add_argument("action", choices=("install", "remove"))
    parser.add_argument("track_id")
    parser.add_argument("source", nargs="?", type=Path, help="the map to install")
    # Asked for every time: the user's real data folder is never picked by default.
    parser.add_argument("--data", required=True, type=Path, help="data folder (the one holding cache/)")
    args = parser.parse_args(argv)
    try:
        if args.action == "install":
            if args.source is None:
                parser.error("install needs the map file")
            print("installed", install(args.data, args.track_id, args.source))
        else:
            print("removed" if remove(args.data, args.track_id) else "there was no override")
    except (LookupError, ValueError, ValidationError, OSError) as error:
        print(f"Not done: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
