"""Measuring one generated clip: is it usable, where is its hit, is it pitched, how loud is it.

Audio here is float32 shaped (channels, samples).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from dj.ai.fxbank.plan import Anchor

TARGET_LUFS = -14.0
PEAK_CEILING_DB = -1.0
FLOOR_DB = -100.0
# Share of a clip's energy one note needs before the clip counts as pitched.
PITCHED_SHARE = 0.6


class Rejected(Exception):
    """This clip must not go in the bank. The message says why."""


@dataclass
class Hit:
    at: int  # sample index of the hit
    start: int  # first audible sample
    end: int  # one past the last audible sample


def db(value: np.ndarray | float) -> np.ndarray:
    return 20 * np.log10(np.maximum(value, 10 ** (FLOOR_DB / 20)))


def envelope(audio: np.ndarray, block: int) -> np.ndarray:
    """RMS of each block, loudest channel."""
    count = audio.shape[1] // block
    blocks = audio[:, : count * block].reshape(audio.shape[0], count, block)
    return np.sqrt(np.mean(np.square(blocks, dtype=np.float64), axis=2)).max(axis=0)


def _smooth(env: np.ndarray, width: int) -> np.ndarray:
    width = min(width, len(env))
    return np.sqrt(np.convolve(env**2, np.ones(width) / width, mode="same"))


def check_clean(audio: np.ndarray, rate: int) -> None:
    """Reject silence and clipping."""
    if audio.shape[1] < rate // 2:
        raise Rejected("silent: shorter than half a second")
    if not np.isfinite(audio).all():
        raise Rejected("clipped: broken sample values")
    peak = float(np.abs(audio).max())
    loudest = float(envelope(audio, rate // 10).max(initial=0.0))
    if peak < 10 ** (-40 / 20) or loudest < 10 ** (-50 / 20):
        raise Rejected(f"silent: peak {float(db(peak)):.0f} dBFS")
    if int((np.abs(audio) >= 0.999).sum()) >= 8:
        raise Rejected("clipped: samples at full scale")
    # The generator turns loud output down to -1 dBFS, which hides full scale but keeps flat tops.
    if peak >= 0.85:
        top = np.abs(audio) >= 0.999 * peak
        flat = top[:, 1:] & top[:, :-1] & (np.abs(np.diff(audio, axis=1)) <= 2.0**-22)
        runs = flat[:, 1:] & flat[:, :-1]  # three samples in a row
        if int(runs.sum()) >= 8:
            raise Rejected("clipped: flat tops")


def _first_over(audio: np.ndarray, start: int, stop: int, level: float) -> int:
    over = np.flatnonzero((np.abs(audio[:, start:stop]) >= level).any(axis=0))
    return start + int(over[0]) if len(over) else start


def _audible(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int, int, int]:
    """(2 ms envelope, block size, first audible block, last audible block)."""
    block = max(1, rate // 500)
    env = envelope(audio, block)
    loud = float(_smooth(env, 50).max())
    over = np.flatnonzero(env >= loud * 10 ** (-24 / 20))
    if not len(over):
        raise Rejected("silent: nothing audible")
    return env, block, int(over[0]), int(over[-1])


def _transient(audio: np.ndarray, rate: int) -> int:
    block = max(1, rate // 1000)
    env = envelope(audio, block)
    power = np.concatenate([np.zeros(51), np.cumsum(env**2)])
    index = np.arange(len(env) - 5)
    after = np.sqrt((power[index + 56] - power[index + 51]) / 5)
    before = np.sqrt(np.maximum(power[index + 51] - power[index + 1], 0) / 50)
    best = int(np.argmax(after - before))
    rise = float(db(after[best]) - db(before[best]))
    below_top = float(db(env.max()) - db(after[best]))
    if rise < 9 or below_top > 12:
        raise Rejected(f"no clear hit: biggest attack rises only {rise:.0f} dB")
    # Noise that simply starts is not a hit: the attack has to stand above the rest of the clip.
    stands_out = float(db(after[best]) - db(np.median(env)))
    if stands_out < 6:
        raise Rejected(f"no clear hit: attack is only {stands_out:.0f} dB over the rest of the clip")
    low, high = max(0, (best - 2) * block), min(audio.shape[1], (best + 10) * block)
    return _first_over(audio, low, high, 0.3 * float(np.abs(audio[:, low:high]).max()))


def _centroid(audio: np.ndarray, rate: int) -> float:
    spectrum = np.abs(np.fft.rfft(audio.mean(axis=0)))
    freqs = np.fft.rfftfreq(audio.shape[1], 1 / rate)
    return float((spectrum * freqs).sum() / max(spectrum.sum(), 1e-12))


def find_hit(audio: np.ndarray, rate: int, anchor: Anchor, *, must_build: bool = False) -> Hit:
    """Where this clip's hit is, or Rejected. Not for drum clips, whose hit comes from the beat grid."""
    env, block, first, last = _audible(audio, rate)
    start, end = first * block, min(audio.shape[1], (last + 1) * block)

    if anchor == "transient":
        return Hit(_transient(audio, rate), start, end)

    if anchor == "end":
        loud = float(_smooth(env, 50).max())
        last = int(np.flatnonzero(env >= loud * 10 ** (-18 / 20))[-1])
        end = min(audio.shape[1], (last + 1) * block)
        sound = env[first : last + 1]
        if (end - start) / rate < 1.0:
            raise Rejected("no clear hit: under a second of build-up")
        if must_build:
            quarter = max(1, len(sound) // 4)
            gain = float(db(np.sqrt(np.mean(sound[-quarter:] ** 2)))
                         - db(np.sqrt(np.mean(sound[:quarter] ** 2))))
            length = end - start
            brighter = _centroid(audio[:, end - length // 4 : end], rate) / max(
                _centroid(audio[:, start : start + length // 4], rate), 1.0)
            if gain < 3 and brighter < 1.3:
                raise Rejected("no clear hit: does not build up")
        elif audio.shape[1] - end < rate // 50:
            spread = float(np.percentile(db(sound), 95) - np.percentile(db(sound), 5))
            if spread < 8:
                raise Rejected("no clear hit: one level right to the end of the file")
        return Hit(end, start, end)

    if anchor == "fall":
        loud = float(np.abs(audio).max())
        at = _first_over(audio, start, end, loud * 10 ** (-12 / 20))
        sound = env[at // block : last + 1]
        quarter = max(1, len(sound) // 4)
        fall = float(db(np.sqrt(np.mean(sound[:quarter] ** 2)))
                     - db(np.sqrt(np.mean(sound[-quarter:] ** 2))))
        if fall < 6:
            raise Rejected("no clear hit: does not fall away")
        return Hit(at, start, end)

    if anchor == "peak":
        smooth = _smooth(env, 150)
        top = int(np.argmax(smooth))
        stands_out = float(db(smooth[top]) - db(np.median(smooth[first : last + 1])))
        if stands_out < 4:
            raise Rejected(f"no clear hit: swell is only {stands_out:.0f} dB")
        return Hit(min(audio.shape[1] - 1, top * block + block // 2), start, end)

    raise ValueError(f"no audio-only hit for anchor {anchor}")


def fit_beats(audio: np.ndarray, rate: int, beats: list[float]) -> tuple[float, float]:
    """(seconds per beat, time of beats[0]) fitted to the actual drum attacks.

    The beat tracker's grid can be 30 ms out by the end of a clip. Generated drums hold one tempo, so a
    straight line through the attacks near its beats is far closer.
    """
    block = max(1, rate // 1000)
    env = envelope(audio, block)
    index, times = [], []
    for i, beat in enumerate(beats):
        centre = round(beat * rate / block)
        low, high = max(0, centre - 60), min(len(env), centre + 60)
        if high - low < 10:
            continue
        rise = np.diff(env[low:high], prepend=env[low - 1] if low else 0.0)
        best = int(np.argmax(rise))
        if rise[best] > 0.08 * env.max():
            index.append(i)
            times.append((low + best) * block / rate)
    if len(times) < max(6, len(beats) // 2):
        raise Rejected("no clear hit: too few drum attacks near the beats")
    x, y = np.array(index, float), np.array(times)
    keep = np.ones(len(y), bool)
    for _ in range(5):
        period, origin = np.polyfit(x[keep], y[keep], 1)
        off = y - origin - period * x
        keep = np.abs(off - np.median(off[keep])) <= 0.012
        if keep.sum() < 6:
            break
    if keep.sum() < max(6, len(beats) // 2):
        raise Rejected("no clear hit: the drum attacks don't hold one tempo")
    return float(period), float(origin)


def tonality(audio: np.ndarray, rate: int) -> tuple[bool, np.ndarray]:
    """(is it pitched, 12-bin chroma from C holding the one dominant note, or zeros).

    Pitched means one note, with its octaves and overtones, holds most of the energy of the whole clip.
    Rumbles, sweeps and noise spread theirs. Bass notes are 2 Hz apart, hence the 1.5 s window.
    """
    size, nfft = 1 << 16, 1 << 17
    # Padded so the attack and the end of the clip get the middle of a window too.
    mono = np.pad(audio.mean(axis=0, dtype=np.float64), (size * 3 // 4, size))
    window = np.hanning(size)
    power = np.zeros(nfft // 2 + 1)
    for start in range(0, len(mono) - size + 1, size // 4):
        power += np.abs(np.fft.rfft(mono[start : start + size] * window, nfft)) ** 2
    freqs = np.fft.rfftfreq(nfft, 1 / rate)
    band = (freqs >= 25) & (freqs <= 8000)
    search = np.flatnonzero((freqs >= 25) & (freqs <= 2000))
    peak = int(search[np.argmax(power[search])])
    below, top, above = np.log(power[peak - 1 : peak + 2] + 1e-30)
    bend = below - 2 * top + above
    offset = float(np.clip(0.5 * (below - above) / bend, -0.5, 0.5)) if bend < 0 else 0.0
    note = (peak + offset) * rate / nfft

    own = np.zeros(len(freqs), bool)
    for harmonic in (0.5, *range(1, 9)):
        own |= np.abs(freqs - harmonic * note) <= max(1.6, 0.015 * harmonic * note)
    share = float(power[own & band].sum() / max(power[band].sum(), 1e-30))
    chroma = np.zeros(12)
    if share < PITCHED_SHARE:
        return False, chroma
    chroma[round(12 * np.log2(note / 440.0) + 69) % 12] = 1.0
    return True, chroma


def normalise_gain(audio: np.ndarray, rate: int) -> tuple[float, float]:
    """(gain to apply, resulting LUFS) for -14 LUFS, held back so peaks stay under -1 dBFS."""
    import pyloudnorm

    lufs = float(pyloudnorm.Meter(rate).integrated_loudness(audio.T.astype(np.float64)))
    if not np.isfinite(lufs):
        raise Rejected("silent: no measurable loudness")
    peak_db = float(db(np.abs(audio).max()))
    gain_db = min(TARGET_LUFS - lufs, PEAK_CEILING_DB - peak_db)
    return float(10 ** (gain_db / 20)), lufs + gain_db
