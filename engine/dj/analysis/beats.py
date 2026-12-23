"""beat_this on the CPU. Returns the raw logits too, so the bar position can be voted on."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import numpy as np

FRAMES_PER_S = 50


@lru_cache(maxsize=1)
def _model() -> Any:
    from beat_this.inference import Audio2Frames

    return Audio2Frames(checkpoint_path="final0", device="cpu")


def detect(mono: np.ndarray, rate: int) -> tuple[np.ndarray, np.ndarray]:
    """(beat times in seconds, downbeat probability per 20 ms frame)."""
    from beat_this.model.postprocessor import Postprocessor

    beat_logits, downbeat_logits = _model()(mono, rate)
    beats, _ = Postprocessor(type="minimal", fps=FRAMES_PER_S)(beat_logits, downbeat_logits)
    return np.asarray(beats, dtype=float), downbeat_logits.sigmoid().numpy()


def strength_at(probability: np.ndarray, times: np.ndarray, reach: int = 2) -> np.ndarray:
    """Highest downbeat probability within a few frames of each time."""
    out = np.zeros(len(times))
    for i, time in enumerate(times):
        centre = round(float(time) * FRAMES_PER_S)
        window = probability[max(0, centre - reach) : max(0, centre + reach + 1)]
        out[i] = window.max(initial=0.0)
    return out
