"""Offline Stable Audio 3 Small (SFX and Music) wrapper. Text prompt in, WAV out, CPU only."""

import os
from pathlib import Path

MODELS = ("sfx", "music")


def models_dir() -> Path:
    """Where the weights live: %LOCALAPPDATA%\\ai-dj\\models\\sa3."""
    return Path(os.environ["LOCALAPPDATA"]) / "ai-dj" / "models" / "sa3"
