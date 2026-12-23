"""Decoding to the engine's format: (frames, 2) float32 at 48 kHz."""

from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

from dj.engine.dsp import SR
from dj.files import os_path


def read_audio(path: Path) -> np.ndarray:
    try:
        audio, rate = sf.read(os_path(path), dtype="float32", always_2d=True)
    except (sf.LibsndfileError, RuntimeError):
        audio, rate = _read_with_ffmpeg(path)
    if len(audio) == 0:
        raise ValueError(f"No audio in {path}")
    if audio.shape[1] != 2:
        audio = np.repeat(audio.mean(axis=1, keepdims=True), 2, axis=1)
    if rate != SR:
        from scipy.signal import resample_poly

        divisor = math.gcd(int(rate), SR)
        audio = resample_poly(audio, SR // divisor, int(rate) // divisor, axis=0)
    return np.ascontiguousarray(audio, dtype=np.float32)


def _read_with_ffmpeg(path: Path) -> tuple[np.ndarray, int]:
    with tempfile.TemporaryDirectory() as folder:
        wav = str(Path(folder) / "decoded.wav")
        command = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            os_path(path),
            "-vn",
            "-acodec",
            "pcm_f32le",
            wav,
        ]
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True)
        if done.returncode != 0:
            raise RuntimeError(f"Can't decode {path}: {done.stderr.decode(errors='replace').strip()}")
        audio, rate = sf.read(wav, dtype="float32", always_2d=True)
        return audio, int(rate)
