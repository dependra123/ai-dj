"""Makes test images and audio files."""

import io
from pathlib import Path

import numpy as np
import soundfile as sf
from PIL import Image


def image_bytes(color=(200, 40, 30), size=(64, 64), kind="PNG", mode="RGB") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, kind)
    return out.getvalue()


def write_audio(path: Path, seed: int = 1) -> Path:
    """A short burst of noise, so every file gets its own track id."""
    kinds = {".flac": ("FLAC", "PCM_16"), ".opus": ("OGG", "OPUS"), ".ogg": ("OGG", "VORBIS"),
             ".mp3": ("MP3", "MPEG_LAYER_III"), ".wav": ("WAV", "PCM_16")}
    fmt, subtype = kinds[path.suffix]
    samples = np.random.default_rng(seed).uniform(-0.2, 0.2, 4800).astype("float32")
    sf.write(path, samples, 48000, format=fmt, subtype=subtype)
    return path
