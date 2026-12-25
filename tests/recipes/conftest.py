"""Isolate the cache and engine imports before loading anything from dj."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

_scratch = tempfile.TemporaryDirectory(prefix="dj-recipes-")
os.environ["DJ_DATA_DIR"] = _scratch.name
os.environ["DJ_ENV_FILE"] = str(Path(_scratch.name) / "absent")
os.environ["NUMBA_CACHE_DIR"] = str(Path(_scratch.name) / "jit")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine"))

from recipes import planner  # noqa: E402

# The tests exercise the recipe code, so the switch-off config is emptied (also for module fixtures).
planner.DISABLED.clear()

A, B, C = "a" * 16, "b" * 16, "c" * 16
RATE = 24000
DURATION = 192


def write_song(root, tid, amplitude):
    from dj.analysis import ANALYSIS_VERSION
    from dj.analysis.lyrics import LYRICS_VERSION

    path = root / "cache" / tid
    stems = path / "stems"
    stems.mkdir(parents=True)
    beats = [i / 2 for i in range(2 * DURATION)]
    bars = beats[::4]
    analysis = dict(
        version=ANALYSIS_VERSION,
        track_id=tid,
        bpm=120,
        bpm_confidence=1,
        beats=beats,
        downbeats=bars,
        phrases=list(range(0, len(bars), 8)),
        energy_per_bar=[0.9] * len(bars),
        sections=[
            dict(label="hook" if t % 32 else "verse", start=t, end=t + 16) for t in range(0, DURATION, 16)
        ],
        vocal_spans=[],
        vocal_free=[],
        vocal_confidence=1,
        gain_db_to_target=0,
        loudness_lufs=-14,
        key=dict(camelot="8A", name="Synthetic", confidence=1),
    )
    (path / "analysis.json").write_text(json.dumps(analysis))
    # Nonmusical test signals. Different noise levels make the two instrumental beds distinguishable.
    rng = np.random.default_rng(int(tid[0], 16))
    for name in ("bass", "other", "drums"):
        sound = rng.normal(0, amplitude, RATE * DURATION)
        if name == "drums":  # a click on every beat, the loudest on the downbeat
            click = np.exp(-np.arange(RATE // 50) / (RATE / 200)) * np.sin(np.arange(RATE // 50) * 0.8)
            for i, t in enumerate(beats):
                sound[round(t * RATE) :][: len(click)] += (0.3 if i % 4 == 0 else 0.15) * click
        sf.write(stems / f"{name}.flac", sound, RATE)
    samples = np.zeros(RATE * DURATION)
    meter = np.zeros(50 * DURATION, dtype=int)
    words = []
    for t in range(0, DURATION, 4):
        meter[50 * t + 20 : 50 * t + 180] = 100
        samples[RATE * t + RATE * 2 // 5 : RATE * t + RATE * 18 // 5] = rng.normal(0, 0.025, RATE * 16 // 5)
        for i, text in enumerate(("Floop", "dizzle", "quarn", f"zorb{t}.")):
            words.append(dict(start=t + 0.4 + i * 0.8, end=t + 1.2 + i * 0.8, text=text, confidence=1))
    sf.write(stems / "vocals.flac", samples, RATE)
    lyrics = dict(
        version=LYRICS_VERSION,
        track_id=tid,
        model="fake",
        duration_s=DURATION,
        words=words,
        lines=[],
        unknown=[],
        notes=[],
        voice=meter.tolist(),
    )
    (path / "lyrics.json").write_text(json.dumps(lyrics))


@pytest.fixture(scope="session")
def bank(tmp_path_factory):
    root = tmp_path_factory.mktemp("bank")
    for tid, level in ((A, 0.03), (B, 0.04), (C, 0.03)):
        write_song(root, tid, level)

    def line(t):
        return dict(start_s=t + 0.4, end_s=t + 3.6, text=f"Floop dizzle quarn zorb{t}.")

    pairs = [
        {
            "from": tid,
            "to": to,
            "hook": "dizzle",
            "score": 9,
            "echo": echo,
            "explicit": True,
            "from_line": line(44),
            "to_line": line(16),
            "verified": True,
        }
        for tid, to, echo in ((A, B, "near"), (A, C, "exact"))
    ]
    (root / "pairs.json").write_text(json.dumps(dict(version=1, pairs=pairs)))
    return root


@pytest.fixture
def ctx(bank):
    from recipes import Context

    return Context(120, 48, 48, bank, (C,), bank / "pairs.json")


@pytest.fixture(scope="session")
def decks(bank):
    from recipes import Decks

    return Decks(bank)


@pytest.fixture
def edit(ctx, tmp_path):
    """Mutate individual synthetic files on a private copy."""
    from dataclasses import replace

    root = shutil.copytree(ctx.data_dir, tmp_path / "copy")
    return replace(ctx, data_dir=root, pairings_path=root / "pairs.json")
