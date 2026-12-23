"""Choose a bank clip and fit it to a number of bars, a tempo and a key."""

from __future__ import annotations

import hashlib
import os
import random
import re
import time
from fractions import Fraction
from pathlib import Path

import numpy as np

from dj.ai.fxbank import detect, store
from dj.ai.fxbank.plan import ANCHORS, MUST_BUILD
from dj.contracts import FxClip, FxRender
from dj.files import os_path

# How far a clip may be stretched before it is trimmed instead. Drums are fussier.
FX_RATIOS = (0.75, 1.5)
BEAT_RATIOS = (0.84, 1.18)
# Drums may also run at double or half the asked tempo, over twice or half the bars of their own.
TEMPO_FACTORS = (1.0, 2.0, 0.5)
MAX_SEMITONES = 3
# Effects sit behind the music (docs/MIX-FEEDBACK.md), so renders come out well under the bank's -14 LUFS.
LEVEL_DB = -8.0
# Bump when fit() changes, so renders made by the old code are not reused.
RENDER_VERSION = 2
# Renders kept on disk. Ones used in the last half hour stay even over the cap.
RENDER_CAP_BYTES = 500 * 1024 * 1024
RENDER_KEEP_S = 30 * 60
# Rubber Band's faster engine puts a hit this many input samples x (1 - 1/ratio) late, at 44.1 and 48 kHz.
FAST_LATENCY = 1150
PREROLL_S = 0.02
TAIL_S = 0.5
SPLICE_S = 0.06


def semitones_to(from_camelot: str, to_camelot: str) -> int:
    """Smallest shift that makes a key mix with the target: its wheel number or one either side."""
    def number(code: str) -> int:
        match = re.fullmatch(r"(1[0-2]|[1-9])[AB]", code.strip().upper())
        if not match:
            raise ValueError(f"not a Camelot key: {code!r}")
        return int(match[1])

    # One wheel step is 7 semitones, and 7 is its own inverse mod 12.
    gap = number(to_camelot) - number(from_camelot)
    shifts = [(gap + side) * 7 % 12 for side in (0, -1, 1)]
    return min((s - 12 if s > 6 else s for s in shifts), key=abs)


def _stretch(audio: np.ndarray, rate: int, ratio: float, semitones: float, length: int) -> np.ndarray:
    """Time-stretch (ratio above 1 is faster) and pitch-shift to exactly `length` samples."""
    if length <= 0 or audio.shape[1] == 0:
        return np.zeros((audio.shape[0], max(length, 0)), np.float32)
    if abs(ratio - 1) > 1e-4 or semitones:
        import pedalboard

        audio = pedalboard.time_stretch(
            np.ascontiguousarray(audio, np.float32), rate, stretch_factor=ratio,
            pitch_shift_in_semitones=float(semitones),
        )
    out = np.zeros((audio.shape[0], length), np.float32)
    keep = min(length, audio.shape[1])
    out[:, :keep] = audio[:, :keep]
    return out


def _stretch_drums(audio: np.ndarray, rate: int, ratio: float, length: int) -> np.ndarray:
    """Like _stretch, but every hit stays on the grid to within a couple of milliseconds.

    Rubber Band's finer engine drifts by several ms a bar. Its faster one only has a fixed delay,
    taken off here, so there is nothing to splice.
    """
    if abs(ratio - 1) <= 1e-4:
        return _stretch(audio, rate, 1.0, 0, length)
    import pedalboard

    out = pedalboard.time_stretch(
        np.ascontiguousarray(audio, np.float32), rate, stretch_factor=ratio, high_quality=False)
    late = round(FAST_LATENCY * (1 - 1 / ratio))
    out = out[:, late:] if late >= 0 else np.pad(out, ((0, 0), (-late, 0)))
    return _stretch(out, rate, 1.0, 0, length)


def _tempo_factor(clip_bpm: float, bpm: float) -> float | None:
    """How many of the clip's beats go in one asked beat, or None when no stretch would be small enough."""
    for factor in TEMPO_FACTORS:
        if BEAT_RATIOS[0] <= bpm * factor / clip_bpm <= BEAT_RATIOS[1]:
            return factor
    return None


def _ratio(length: int, target: int) -> float:
    """Stretch factor that fits `length` to `target`, or 1 when even the limit cannot fill the target:
    slowing a short one-shot down without filling the bars only makes it sound worse."""
    wanted = length / target
    return 1.0 if wanted < FX_RATIOS[0] else min(wanted, FX_RATIOS[1])


def _keep_attack(
    out: np.ndarray, at: int, audio: np.ndarray, hit: int, rate: int, semitones: float
) -> np.ndarray:
    """Put the clip's own attack back over the stretched one, which Rubber Band can move by 10 ms."""
    before = min(at, hit, round(PREROLL_S * rate))
    own = audio[:, hit - before : hit + round(SPLICE_S * rate)]
    own = _stretch(own, rate, 1.0, semitones, own.shape[1])
    length = min(own.shape[1], out.shape[1] - (at - before))
    own = own[:, :length]
    cross = min(length, round(0.02 * rate))
    part = out[:, at - before : at - before + length]
    down = np.linspace(0, 1, cross, dtype=np.float32)
    own[:, -cross:] = own[:, -cross:] * (1 - down) + part[:, -cross:] * down
    out[:, at - before : at - before + length] = own
    return out


def _fade(audio: np.ndarray, rate: int, fade_in: float = 0.0, fade_out: float = 0.0) -> np.ndarray:
    audio = audio.copy()
    n = min(audio.shape[1], round(fade_in * rate))
    if n:
        audio[:, :n] *= np.linspace(0, 1, n, dtype=np.float32)
    n = min(audio.shape[1], round(fade_out * rate))
    if n:
        audio[:, -n:] *= np.linspace(1, 0, n, dtype=np.float32)
    return audio


def fit(
    audio: np.ndarray, rate: int, clip: FxClip, bars: int, bpm: float, semitones: int
) -> tuple[np.ndarray, int, float]:
    """(audio, sample index of the hit in it, stretch ratio used)."""
    anchor = ANCHORS[clip.kind]
    target = round(bars * 240 / bpm * rate)
    hit = round(clip.hit_at_s * rate)
    preroll = min(hit, round(PREROLL_S * rate))

    if anchor == "beat":
        assert clip.bpm
        ratio = bpm * (_tempo_factor(clip.bpm, bpm) or 1.0) / clip.bpm
        # Drums are re-pitched like a record (resampled), then stretched back to tempo.
        speed = Fraction(2 ** (semitones / 12)).limit_denominator(1000)
        pitch = float(speed)
        if semitones:
            from scipy.signal import resample_poly

            audio = resample_poly(audio, speed.denominator, speed.numerator, axis=1).astype(np.float32)
            hit = round(clip.hit_at_s / pitch * rate)
            preroll = min(hit, round(PREROLL_S * rate))
        stretch = ratio / pitch
        at = round(preroll / stretch)
        # Some extra source, so taking the delay off leaves no gap at the end.
        source = audio[:, hit - preroll : hit + round(target * stretch) + rate // 4]
        out = _stretch_drums(source, rate, stretch, at + target)
        out = _keep_attack(out, at, audio, hit, rate, 0)
        return _fade(out, rate, fade_in=at / rate, fade_out=0.01), at, ratio

    if anchor == "transient":  # an impact keeps its own speed; only the tail is cut
        out = _stretch(audio[:, hit - preroll : hit + target], rate, 1.0, semitones,
                       min(audio.shape[1] - hit, target) + preroll)
        return _fade(out, rate, fade_out=0.05), preroll, 1.0

    found = detect.find_hit(audio, rate, anchor, must_build=clip.kind in MUST_BUILD)

    if anchor == "end":
        lead = hit - found.start
        ratio = _ratio(lead, target)
        source_lead = min(hit, round(target * ratio))
        source = audio[:, hit - source_lead : hit + round(TAIL_S * rate)]
        at = round(source_lead / ratio)
        out = _stretch(source, rate, ratio, semitones, at)
        # Rubber Band blurs a hard stop by up to 12 ms, so the last stretch of sound and the tail are the
        # clip's own, at its own speed. That keeps the hit exact.
        own = min(at, source_lead, round(SPLICE_S * rate))
        end = audio[:, hit - own : hit + round(TAIL_S * rate)]
        end = _stretch(end, rate, 1.0, semitones, end.shape[1])
        end[:, own:] = _fade(end[:, own:], rate, fade_out=TAIL_S / 2)
        cross = min(own, round(0.02 * rate))
        up = np.linspace(0, 1, cross, dtype=np.float32)
        end[:, :cross] = out[:, at - own : at - own + cross] * (1 - up) + end[:, :cross] * up
        out = np.concatenate([out[:, : at - own], end], axis=1)
        return _fade(out, rate, fade_in=0.05 if source_lead < lead else 0.005), at, ratio

    # For the others, stretch one continuous piece with the hit inside it.
    if anchor == "fall":
        length = found.end - hit
        ratio = _ratio(length, target)
        source = audio[:, hit - preroll : hit + min(length, round(target * ratio))]
        at = round(preroll / ratio)
        out = _stretch(source, rate, ratio, semitones, round(source.shape[1] / ratio))
        out = _keep_attack(out, at, audio, hit, rate, semitones)
        return _fade(out, rate, fade_out=0.1), at, ratio

    # A swell: the whole sound fills the bars, with its top on the downbeat.
    ratio = _ratio(found.end - found.start, target)
    first = max(found.start, hit - round(target * ratio))
    source = audio[:, first : min(found.end, first + round(target * ratio))]
    out = _stretch(source, rate, ratio, semitones, round(source.shape[1] / ratio))
    return _fade(out, rate, fade_in=0.05, fade_out=0.1), round((hit - first) / ratio), ratio


def _shortfall(clip: FxClip, target_s: float) -> float:
    """Seconds the clip is short of covering the bars at the stretch limit, in half-second steps."""
    anchor = ANCHORS[clip.kind]
    if anchor not in ("end", "fall", "peak"):
        return 0.0
    length = clip.hit_at_s if anchor == "end" else clip.duration_s
    return float(np.ceil(max(0.0, target_s * FX_RATIOS[0] - length) * 2) / 2)


def choose(
    clips: list[FxClip], kind: str, bars: int, bpm: float, camelot: str | None, seed: int
) -> tuple[FxClip, int]:
    """(clip, semitones). The same arguments on the same bank always give the same answer."""
    if bars < 1 or bpm <= 0:
        raise ValueError("bars and bpm must be positive")
    usable: list[tuple[tuple[bool, float, bool], str, FxClip, int]] = []
    target_s = bars * 240 / bpm
    for clip in clips:
        if clip.kind != kind:
            continue
        semitones = 0
        if clip.pitched and camelot and clip.camelot:
            semitones = semitones_to(clip.camelot, camelot)
            if abs(semitones) > MAX_SEMITONES:
                continue
        factor: float | None = 1.0
        if ANCHORS[kind] == "beat":
            factor = _tempo_factor(clip.bpm, bpm) if clip.bpm else None
            if factor is None:
                continue
            assert clip.bpm
            # The last few milliseconds may be missing without anyone hearing it.
            if clip.hit_at_s + bars * factor * 240 / clip.bpm > clip.duration_s + 0.05:
                continue
        # The asked tempo before double or half time, then unpitched first: it can never clash.
        rank = (factor != 1.0, _shortfall(clip, target_s), clip.pitched)
        usable.append((rank, clip.id, clip, semitones))
    if not usable:
        raise LookupError(f"No {kind} clip in the bank fits {bars} bars at {bpm:g} BPM"
                          + (f" in {camelot}" if camelot else ""))
    best = min(u[0] for u in usable)
    pool = sorted((u for u in usable if u[0] == best), key=lambda u: u[1])
    _, _, clip, semitones = random.Random(f"{seed}|{kind}").choice(pool)
    return clip, semitones


def _touch(path: Path) -> bool:
    """Mark a render as just used, so it is not pruned. False when it is not there."""
    try:
        os.utime(os_path(path))
    except FileNotFoundError:
        return False
    except PermissionError:
        return path.is_file()
    return True


def prune_renders(renders: Path, cap: int = RENDER_CAP_BYTES, keep_s: float = RENDER_KEEP_S) -> None:
    """Remove the longest-unused renders until the folder is under the cap. Recently used ones and ones
    that are open somewhere (Windows refuses to delete those) are left."""
    def info(path: Path) -> tuple[float, int]:
        try:
            stat = path.stat()
        except OSError:
            return 0.0, 0
        return stat.st_mtime, stat.st_size

    old = time.time() - keep_s
    files = sorted((*info(p), p) for p in renders.glob("*.wav"))
    total = sum(size for _, size, _ in files)
    for used, size, path in files:
        if total <= cap or used > old:
            break
        if info(path)[0] > old:  # picked again while we were looking
            continue
        try:
            path.unlink(missing_ok=True)
            path.with_suffix(".json").unlink(missing_ok=True)
        except PermissionError:
            continue
        total -= size
    for part in renders.glob("*.part"):  # left by a process that died while writing
        if info(part)[0] < old:
            try:
                part.unlink(missing_ok=True)
            except PermissionError:
                pass


def render(
    bank: Path, kind: str, bars: int, bpm: float, camelot: str | None, seed: int,
    *, level_db: float = LEVEL_DB,
) -> FxRender:
    """Write the fitted clip under <bank>/renders and say where its hit is.

    Safe to call from several threads and processes. Raises LookupError when nothing fits.
    """
    import soundfile

    bpm = round(bpm, 2)  # nearby tempos share a render; 0.005 BPM is under 2 ms over 8 bars
    clips = store.load_index(bank)
    while True:
        clip, semitones = choose(clips, kind, bars, bpm, camelot, seed)
        key = f"{RENDER_VERSION}|{clip.version}|{clip.id}|{bars}|{bpm:.2f}|{semitones}|{level_db:g}"
        name = hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()[:16]
        path = bank / "renders" / f"{clip.id}-{name}.wav"
        if _touch(path):
            done = store.read_json(path.with_suffix(".json"))
            if done:
                return FxRender.model_validate({**done, "audio_path": str(path)})
        try:
            audio, rate = store.read_wav(Path(clip.path))
            break
        except (OSError, soundfile.LibsndfileError):  # gone or broken since it was indexed
            clips = [c for c in clips if c.id != clip.id]
    out, hit, ratio = fit(audio, rate, clip, bars, bpm, semitones)
    out = out * np.float32(10 ** (level_db / 20))
    peak = float(np.abs(out).max(initial=0.0))
    if peak > 0.99:
        out = out * np.float32(0.99 / peak)
    store.write_wav(path, out, rate, keep_existing=True)
    result = FxRender(audio_path=str(path), start_offset_s=0.0, hit_at_s=hit / rate, stretch_ratio=ratio,
                      semitones=float(semitones))
    store.write_json(path.with_suffix(".json"), result.model_dump(), keep_existing=True)
    prune_renders(path.parent)
    return result
