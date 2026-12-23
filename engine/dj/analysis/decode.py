"""Reading audio: soundfile first, ffmpeg for whatever it can't open."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

from dj.files import os_path

ANALYSIS_SR = 22_050


def read_audio(path: Path) -> tuple[np.ndarray, int]:
    """(frames, channels) float32 at the file's own sample rate."""
    try:
        audio, rate = _read_soundfile(os_path(path))
    except (sf.LibsndfileError, RuntimeError):
        audio, rate = _read_with_ffmpeg(path)
    if len(audio) == 0:
        raise ValueError(f"No audio in {path}")
    return audio, int(rate)


def _read_soundfile(path: str) -> tuple[np.ndarray, int]:
    """Return mono/stereo or meter order L, R, C, Ls, Rs, excluding LFE."""
    with sf.SoundFile(path) as source:
        audio = source.read(dtype="float32", always_2d=True)
        rate = source.samplerate
        if source.channels <= 2:
            return audio, rate
        # WAVE_EXTENSIBLE (including ffmpeg's WAV output) lists speakers in mask order.
        match = re.search(r"Channel Mask\s*:\s*(0x[0-9a-fA-F]+)", source.extra_info)
        mask = int(match[1], 16) if match else 0
        if source.format == "FLAC":
            mask = {3: 7, 4: 0x33, 5: 0x37, 6: 0x3F}.get(source.channels, 0)
        if source.format == "OGG" and source.channels in (3, 5, 6):
            # Vorbis and Opus place the centre between left and right, LFE last.
            return audio[:, [0, 2, 1, 3, 4][:source.channels]], rate
        if mask.bit_count() == source.channels:
            if mask in (0x3F, 0x60F):
                return audio[:, [0, 1, 2, 4, 5]], rate
            if mask in (7, 0x37, 0x607):
                return audio, rate
            if mask in (0x33, 0x603):
                return np.insert(audio, 2, 0.0, axis=1), rate
        return audio.mean(axis=1, keepdims=True), rate


def _read_with_ffmpeg(path: Path) -> tuple[np.ndarray, int]:
    with tempfile.TemporaryDirectory() as folder:
        wav = os.path.join(folder, "decoded.wav")
        command = ["ffmpeg", "-v", "error", "-nostdin", "-i", os_path(path), "-vn"]
        command += ["-acodec", "pcm_f32le", wav]
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True)
        if done.returncode != 0:
            raise RuntimeError(f"Can't decode {path}: {done.stderr.decode(errors='replace').strip()}")
        return _read_soundfile(os_path(Path(wav)))


def to_mono(audio: np.ndarray, rate: int) -> np.ndarray:
    """Mono at ANALYSIS_SR."""
    mono = audio.mean(axis=1)
    if rate != ANALYSIS_SR:
        import librosa

        mono = librosa.resample(mono, orig_sr=rate, target_sr=ANALYSIS_SR)
    return np.asarray(mono, dtype=np.float32)


def side_signal(audio: np.ndarray, rate: int) -> np.ndarray:
    """(L-R)/2 at ANALYSIS_SR, zeros for a mono file."""
    if audio.shape[1] < 2:
        return np.zeros_like(to_mono(audio, rate))
    return to_mono(((audio[:, 0] - audio[:, 1]) / 2)[:, None], rate)


def integrated_lufs(audio: np.ndarray, rate: int) -> float:
    """BS.1770 integrated loudness. Silence reads as -70, the meter's own gate."""
    import pyloudnorm

    meter = pyloudnorm.Meter(rate)
    if len(audio) < rate * meter.block_size:
        return -70.0
    if audio.shape[1] > 5:
        audio = audio.mean(axis=1, keepdims=True)
    value = float(meter.integrated_loudness(audio))
    return max(value, -70.0) if np.isfinite(value) else -70.0
