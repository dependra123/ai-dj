"""One small file per ordered pair: <data>/mixplan/pairs/<from>-<to>.json.

A pair is written once, when it is finished, by renaming a complete file into place. So a planner killed at
any moment leaves whole files only, and the app can read while it runs.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from dj.config import Config
from dj.contracts import MixRecipe
from dj.files import os_path


class Passed(BaseModel):
    """A mix that passed every check, and what its score is made of: scoring can change without rendering."""

    recipe: MixRecipe  # not scored yet; `reason` says where it goes and why there
    opening_db: float
    fit: float
    off_plan_s: float
    facts: dict[str, Any] | None = None  # rules.Facts. None: planned before there was an ear score


class Tried(BaseModel):
    """One move on one pair, and everything that came of it."""

    move: str
    key: str  # hash of all it depended on. The same key again means there is nothing to redo
    passed: list[Passed]
    failed: list[str]  # one line per spot that was rendered and thrown out, or why there was no spot
    clips: list[dict[str, Any]] = []  # includes rejected spots, which may pass with another clip


class Retry(BaseModel):
    key: str
    errors: int


class PairPlan(BaseModel):
    from_id: str
    to_id: str
    seconds: float  # how long it took
    kept: list[MixRecipe]  # best first. Their `reason` says why
    dropped: dict[str, str]  # recipes that passed but weren't kept: id -> reason
    tried: list[Tried]
    retries: dict[str, Retry] = {}
    decoders: tuple[str, str] = ("", "")  # what read each song's file. The same file is read the same way


def folder(config: Config) -> Path:
    return config.data_dir / "mixplan"


def pair_path(config: Config, from_id: str, to_id: str) -> Path:
    return folder(config) / "pairs" / f"{from_id}-{to_id}.json"


def write_text(path: Path, text: str) -> None:
    """All or nothing, also when the power goes."""
    os.makedirs(os_path(path.parent), exist_ok=True)
    temp = os_path(path.with_name(f"{path.name}.{uuid4().hex}.tmp"))
    try:
        with open(temp, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        for wait in (0.01, 0.05, 0.2, 0.5, None):  # Windows refuses while the app has it open
            try:
                os.replace(temp, os_path(path))
                break
            except PermissionError:
                if wait is None:
                    raise
                time.sleep(wait)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def write_json(path: Path, value: Any) -> None:
    write_text(path, json.dumps(value))


def save(config: Config, plan: PairPlan) -> None:
    """One JSON object on two lines: what the app reads, then the trials, which are most of the file."""
    head, trials = plan.model_dump_json(exclude={"tried"}), plan.model_dump_json(include={"tried"})
    write_text(pair_path(config, plan.from_id, plan.to_id), f"{head[:-1]},\n{trials[1:]}")


def load(config: Config, from_id: str, to_id: str) -> PairPlan | None:
    try:
        with open(os_path(pair_path(config, from_id, to_id)), "rb") as file:
            plan = PairPlan.model_validate_json(file.read(), strict=True)
        if (plan.from_id, plan.to_id) != (from_id, to_id):
            raise ValueError("wrong pair ids")
        return plan
    except FileNotFoundError:
        return None
    except (OSError, ValueError, ValidationError) as error:
        logging.getLogger("dj.mixplan").warning("Skipping %s/%s (%s)", from_id, to_id, type(error).__name__)
        return None


def kept_recipes(
    config: Config, locked: list[str] | None = None
) -> Iterator[tuple[tuple[str, str], MixRecipe]]:  # fmt: skip
    """One bad recipe shouldn't hide the remaining good choices or require parsing trial models.

    locked: gets the files that couldn't be read just now.
    """
    log = logging.getLogger("dj.mixplan")
    for path in (folder(config) / "pairs").glob("*-*.json"):
        try:
            with open(os_path(path), "rb") as file:
                line = file.readline().rstrip()
                plan = json.loads(line[:-1] + b"}" if line.endswith(b",") else line)
            pair = plan["from_id"], plan["to_id"]
            if path.stem != "-".join(pair) or not isinstance(plan["kept"], list):
                raise ValueError("invalid pair")
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
            if locked is not None and isinstance(error, OSError):
                locked.append(path.name)
            log.warning("Skipping %s (%s)", path.name, type(error).__name__)
            continue
        for item in plan["kept"]:
            try:
                yield pair, MixRecipe.model_validate(item, strict=True)
            except ValidationError:
                log.warning("Skipping malformed recipe in %s", path.name)


def load_all(config: Config) -> list[PairPlan]:
    names = sorted((folder(config) / "pairs").glob("*-*.json"))
    found = (load(config, *path.stem.split("-", 1)) for path in names)
    return [plan for plan in found if plan]


def sweep(config: Config) -> None:
    """Temporary files of a run that was killed. Only while holding the planner's lock."""
    for path in folder(config).glob("*/*.tmp"):
        path.unlink(missing_ok=True)
