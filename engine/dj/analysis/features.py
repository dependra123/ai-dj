"""Frame-level features from the mono signal, plus the key and the vocal guess."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

HOP = 512
N_FFT = 2048
VOCAL_CONFIDENCE = 0.3  # a guess from the full mix; real spans need the vocal stem

# Krumhansl-Kessler key profiles.
_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
_NAMES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


@dataclass
class Frames:
    """One column per HOP samples."""

    rms: np.ndarray
    onset: np.ndarray
    chroma: np.ndarray  # (12, n)
    mfcc: np.ndarray  # (13, n)
    vocal: np.ndarray  # 0..1, how likely a voice is up front
    rate: float  # frames per second


def extract(mono: np.ndarray, side: np.ndarray, rate: int) -> Frames:
    """mono is (L+R)/2 and side is (L-R)/2, all zeros for a mono file."""
    import librosa

    spectrum = librosa.stft(mono, n_fft=N_FFT, hop_length=HOP)
    magnitude = np.abs(spectrum)
    harmonic_mask, _ = librosa.decompose.hpss(magnitude, mask=True)
    freqs = librosa.fft_frequencies(sr=rate, n_fft=N_FFT)

    rms = librosa.feature.rms(S=magnitude, frame_length=N_FFT)[0]
    mel = librosa.feature.melspectrogram(S=magnitude**2, sr=rate)
    log_mel = librosa.power_to_db(mel)
    onset = librosa.onset.onset_strength(S=log_mel, sr=rate)
    mfcc = librosa.feature.mfcc(S=log_mel, n_mfcc=13)
    clean = librosa.istft(spectrum * harmonic_mask, hop_length=HOP, length=len(mono))
    chroma = librosa.feature.chroma_cqt(y=clean, sr=rate, hop_length=HOP)

    n = min(len(rms), len(onset), chroma.shape[1], mfcc.shape[1])
    band = (freqs >= 200) & (freqs <= 4000)
    sides = np.abs(librosa.stft(side, n_fft=N_FFT, hop_length=HOP))[band]
    return Frames(
        rms=rms[:n],
        onset=onset[:n],
        chroma=chroma[:, :n],
        mfcc=mfcc[:, :n],
        vocal=_vocal_curve(magnitude[band], sides, rate / HOP)[:n],
        rate=rate / HOP,
    )


def _vocal_curve(mid: np.ndarray, side: np.ndarray, frame_rate: float) -> np.ndarray:
    """0..1 loudness of sustained, centre-panned sound in the voice band.

    Voices sit in the middle of a mix and hold a note for a syllable; wide pads cancel out and drum
    hits are too short to survive the median. A centred synth lead still reads as a voice, which errs
    on the safe side for "never cut a vocal line".
    """
    from scipy.ndimage import median_filter

    centre = median_filter(np.maximum(mid - side, 0), size=(1, 7))
    level = np.sqrt((centre**2).sum(axis=0))
    top = float(np.percentile(level, 95))
    reference = float(np.percentile(np.sqrt((mid**2).sum(axis=0)), 95))
    if top <= max(1e-6, 0.05 * reference):
        return np.zeros(len(level))
    width = max(1, round(0.5 * frame_rate))
    return np.convolve(np.clip(level / top, 0, 1), np.ones(width) / width, mode="same")


def vocal_spans(
    curve: np.ndarray, frame_rate: float, duration_s: float, threshold: float = 0.35
) -> list[tuple[float, float]]:
    """Stretches above threshold. Breaths under 0.4 s are bridged, blips under 0.5 s dropped."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], (curve > threshold).astype(np.int8), [0]])))
    spans: list[tuple[float, float]] = []
    for start, end in zip(edges[0::2], edges[1::2], strict=True):
        a, b = start / frame_rate, min(end / frame_rate, duration_s)
        if spans and a - spans[-1][1] < 0.4:
            spans[-1] = (spans[-1][0], b)
        else:
            spans.append((a, b))
    return [(a, b) for a, b in spans if b - a >= 0.5]


def gaps_between(spans: list[tuple[float, float]], duration_s: float) -> list[tuple[float, float]]:
    free: list[tuple[float, float]] = []
    at = 0.0
    for start, end in spans:
        if start > at:
            free.append((at, start))
        at = max(at, end)
    if duration_s > at:
        free.append((at, duration_s))
    return free


def estimate_key(chroma_mean: np.ndarray) -> tuple[str, str, float]:
    """(Camelot code, name, confidence) from a 12-bin chroma average starting at C."""
    if np.ptp(chroma_mean) <= 1e-9:
        return "8A", "A minor", 0.0
    scores = []
    for minor, profile in ((False, _MAJOR), (True, _MINOR)):
        for tonic in range(12):
            r = float(np.corrcoef(chroma_mean, np.roll(profile, tonic))[0, 1])
            scores.append((r, tonic, minor))
    scores.sort(reverse=True)
    best, tonic, minor = scores[0]
    lead = best - scores[1][0]
    confidence = float(np.clip(best, 0, 1) * np.clip(0.4 + 6 * lead, 0, 1))
    name = f"{_NAMES[tonic]} {'minor' if minor else 'major'}"
    return camelot(tonic, minor), name, confidence


def camelot(tonic: int, minor: bool) -> str:
    """Wheel position of a key. tonic 0 is C."""
    major_tonic = (tonic + 3) % 12 if minor else tonic
    return f"{(7 * major_tonic + 7) % 12 + 1}{'A' if minor else 'B'}"
