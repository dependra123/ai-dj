"""The one place that knows where files live. Nothing else reads DJ_* settings."""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = ENGINE_DIR.parent


@dataclass(frozen=True)
class Config:
    library: Path | None
    test_audio: Path | None
    data_dir: Path
    out_dir: Path
    sa3_python: Path | None = None  # the Stable Audio 3 environment, if not tools/sa3/.venv
    separator_python: Path | None = None  # the voice separator's, if not <data>/separator/venv-dml
    voices_card_wait_s: str | None = None  # quiet seconds before the card is used; unset: 300 s

    @property
    def db_path(self) -> Path:
        return self.data_dir / "dj.db"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def fxbank_dir(self) -> Path:
        return self.data_dir / "fxbank"

    def track_cache(self, track_id: str) -> Path:
        return self.cache_dir / track_id


def env_file() -> Path:
    override = os.environ.get("DJ_ENV_FILE")
    return Path(override) if override else ENGINE_DIR / ".env"


def _read_env_file(path: Path) -> dict[str, str]:
    """KEY=value lines. Values are taken literally, so Windows paths need no escaping."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.lstrip().startswith("#"):
            values[key.strip()] = value.strip()
    return values


def to_path(value: str) -> Path | None:
    """Clean up a path a person typed or pasted. Relative paths start at the repo root."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    if not value:
        return None
    path = Path(os.path.expandvars(value)).expanduser()
    return Path(os.path.abspath(REPO_DIR / path))


def _default_data_dir(local: Path) -> Path:
    """The user's data folder, but never under pytest: a test or probe that lost its isolation gets a scratch
    folder instead. Kept in the environment so worker processes use the same one."""
    if "pytest" not in sys.modules:
        return local / "ai-dj"
    scratch = tempfile.mkdtemp(prefix="dj-test-")
    os.environ["DJ_DATA_DIR"] = scratch
    return Path(scratch)


def load_config() -> Config:
    """Read settings now. A real environment variable wins over engine/.env."""
    file_values = _read_env_file(env_file())

    def setting(name: str) -> Path | None:
        return to_path(os.environ.get(name) or file_values.get(name, ""))

    wait = "DJ_VOICES_CARD_WAIT_S"
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return Config(
        library=setting("DJ_LIBRARY"),
        test_audio=setting("DJ_TEST_AUDIO"),
        data_dir=setting("DJ_DATA_DIR") or _default_data_dir(local),
        out_dir=REPO_DIR / "out",
        sa3_python=setting("DJ_SA3_PYTHON"),
        separator_python=setting("DJ_SEPARATOR_PYTHON"),
        voices_card_wait_s=os.environ.get(wait) or file_values.get(wait),
    )


def save_library(folder: Path) -> None:
    """Point DJ_LIBRARY at a new folder in engine/.env, keeping every other line."""
    path = env_file()
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = []
    new = f"DJ_LIBRARY={folder}"
    found = False
    for i, line in enumerate(lines):
        if line.partition("=")[0].strip() == "DJ_LIBRARY":
            lines[i], found = new, True
    if not found:
        lines.insert(0, new)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    if "DJ_LIBRARY" in os.environ:
        os.environ["DJ_LIBRARY"] = str(folder)
