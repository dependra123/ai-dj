"""Read the optional, human-verified v1 handovers. No transcript is stored in a plan."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dj.config import REPO_DIR

_MAIN = REPO_DIR.parents[1] if REPO_DIR.parent.name == ".worktrees" else REPO_DIR
DEFAULT_PAIRS = _MAIN / "data" / "pairings" / "pairings.json"


class LineRef(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)
    text: str = Field(min_length=1)


class Pair(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    source: str = Field(alias="from")
    to: str
    hook: str = Field(min_length=1)
    score: float = Field(ge=0, le=10)
    echo: Literal["exact", "near", "none"]
    from_line: LineRef
    to_line: LineRef
    verified: bool


class _File(BaseModel):
    model_config = ConfigDict(strict=True)
    version: int
    pairs: list[object]


def verified(path: Path, sources: tuple[str, ...], target: str) -> list[Pair]:
    try:
        data = _File.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        return []
    matches = []
    if data.version == 1:
        for item in data.pairs:
            try:
                p = Pair.model_validate(item)
            except ValidationError:
                continue
            if p.verified and p.source in sources and p.to == target:
                matches.append(p)
    return sorted(matches, key=lambda p: -p.score)
