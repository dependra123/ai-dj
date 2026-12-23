"""Write test_audio/_click120.wav and contracts/fixtures/analysis_click120.json.

120 BPM for 64 s. Beat 1 of each bar is a kick plus a high click; 2, 3 and 4 are quieter clicks. The first
downbeat is at 0.5 s and every onset starts on an exact sample.
Run: uv run --project engine python scripts/make_click.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import soundfile as sf

from dj.config import REPO_DIR
from dj.files import track_id

SR = 48_000
BEAT_S = 0.5
FIRST_S = 0.5
BEATS = 124
LENGTH_S = 64.0
TARGET_LUFS = -14.0


def tone(freq: float, seconds: float, decay: float, level: float) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return level * np.cos(2 * np.pi * freq * t) * np.exp(-t * decay)


def kick() -> np.ndarray:
    t = np.arange(int(0.25 * SR)) / SR
    phase = 2 * np.pi * (50 * t + 90 / 30 * (1 - np.exp(-t * 30)))
    return 0.8 * np.cos(phase) * np.exp(-t * 14)


def main() -> None:
    audio = np.zeros(int(LENGTH_S * SR))

    def add(at_s: float, sound: np.ndarray) -> None:
        start = round(at_s * SR)
        audio[start : start + len(sound)] += sound[: len(audio) - start]

    beats = [FIRST_S + i * BEAT_S for i in range(BEATS)]
    for i, at in enumerate(beats):
        if i % 4 == 0:
            add(at, kick())
            add(at, tone(1600, 0.05, 90, 0.5))
        else:
            add(at, tone(1000, 0.05, 90, 0.35))
    audio *= 0.9 / np.abs(audio).max()

    wav = REPO_DIR / "test_audio" / "_click120.wav"
    wav.parent.mkdir(exist_ok=True)
    sf.write(wav, audio, SR, subtype="PCM_16")

    import pyloudnorm

    lufs = float(pyloudnorm.Meter(SR).integrated_loudness(audio))
    downbeats = beats[::4]
    analysis = {
        "track_id": track_id(wav),
        "version": 1,
        "bpm": 120.0,
        "bpm_confidence": 1.0,
        "beats": beats,
        "downbeats": downbeats,
        "phrases": list(range(0, len(downbeats), 8)),
        "sections": [{"start": 0.0, "end": LENGTH_S, "label": "unknown"}],
        "energy_per_bar": [0.5] * len(downbeats),
        "vocal_spans": [],
        "vocal_free": [{"start": 0.0, "end": LENGTH_S}],
        "vocal_confidence": 1.0,
        "key": {"camelot": "8A", "name": "A minor", "confidence": 0.0},
        "loudness_lufs": round(lufs, 2),
        "gain_db_to_target": round(TARGET_LUFS - lufs, 2),
        "grid_override": None,
    }
    out = Path(REPO_DIR / "contracts" / "fixtures" / "analysis_click120.json")
    out.write_text(json.dumps(analysis, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{wav.name}: {track_id(wav)}, {lufs:.1f} LUFS")


if __name__ == "__main__":
    main()
