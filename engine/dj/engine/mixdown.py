"""RenderPlan -> samples. Runs on a worker thread (or offline), never near the audio callback."""

from __future__ import annotations

import threading
import weakref
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from dj.engine import dsp
from dj.engine.audio import read_audio
from dj.engine.dsp import CONTROL, SR
from dj.engine.stretch import REACH, best_lag, slice_padded, stretch_span
from dj.engine.tempo import TempoMap
from dj.engine.transitions import Clip, FxContext, FxCue, Lane, RenderPlan, Side, TransitionContext

HOP = 256  # frames between deck position samples
EARLY = round(0.012 * SR)  # clips come in this much before their beat, so a kick just ahead of it survives
EDGE = round(0.004 * SR)  # fade at a hard edge
JOIN = round(0.02 * SR)  # crossfade from stretched audio back to the untouched file
MAP_STEP = 1024
WORKERS = 4  # clips made at once: a stretch takes over a second, and it runs outside the interpreter lock

StemLoader = Callable[[str, str], np.ndarray]  # (track_id, stem name) -> audio


@dataclass(frozen=True)
class DeckTrace:
    """Where a deck is every HOP frames of a rendered transition."""

    position_s: np.ndarray
    rate: np.ndarray
    gain: np.ndarray


@dataclass(frozen=True)
class Rendered:
    audio: np.ndarray  # before the master limiter
    a_from: int  # frame of the outgoing song where this takes over
    b_to: int  # frame of the incoming song where it carries on afterwards
    start: int  # the rest are frames into `audio`
    land: int
    peak: int
    end: int
    cues: tuple[tuple[int, int, FxCue], ...]  # (frame, length, cue)
    a: DeckTrace
    b: DeckTrace
    crossfade: np.ndarray  # 0 = outgoing only, 1 = incoming only
    plan: RenderPlan
    tempo: TempoMap


def mixdown(
    plan: RenderPlan,
    ctx: TransitionContext,
    audio_a: np.ndarray,
    audio_b: np.ndarray,
    stems: StemLoader | None = None,
    outgoing: list[np.ndarray] | None = None,
    draft: bool = False,
) -> Rendered:
    """draft: a quick look for the rules. Loudness and timing are right, the pitch of a stretch isn't."""
    tempo = TempoMap(list(plan.tempo))
    origin = round(tempo.seconds(plan.start) * SR)

    def frame(beat: float) -> int:
        return round(tempo.seconds(beat) * SR) - origin

    frames = frame(plan.tail_end)
    mix = np.zeros((frames, 2), dtype=np.float32)
    hops = np.arange(0, frames + HOP, HOP)
    traces = {deck: DeckTrace(np.zeros(len(hops)), np.zeros(len(hops)), np.zeros(len(hops))) for deck in "ab"}
    traces["a"].position_s[:] = ctx.out.cue_s
    traces["b"].position_s[:] = ctx.in_.cue_s
    a_from = round(ctx.out.cue_s * SR) + origin
    b_to = round(ctx.in_.cue_s * SR) + frames - frame(plan.land)

    if outgoing is not None:
        outgoing.append(np.zeros_like(mix))
    if stems is None and (missing := next((c for c in plan.clips if c.source != "mix"), None)):
        raise ValueError(f"the {missing.source} stem of deck {missing.deck} is not available")

    def cut(clip: Clip) -> tuple[int, int, int, bool, bool, tuple[np.ndarray, int, int]] | None:
        side, audio = (ctx.out, audio_a) if clip.deck == "a" else (ctx.in_, audio_b)
        if clip.source != "mix" and stems is not None:
            audio = stems(side.track_id, clip.source)
        first, last = frame(clip.at), frame(clip.at + clip.beats)
        if last <= first:
            return None
        joins_a = clip.deck == "a" and first == 0
        joins_b = clip.deck == "b" and last == frames and clip.source == "mix" and clip.fn is None
        early = 0 if joins_a or clip.fn else min(EARLY, first)
        first -= early
        made = _clip_audio(clip, side, audio, tempo, origin, first, last, joins_b, ctx.seed, draft)
        return first, last, early, joins_a, joins_b, made

    with ThreadPoolExecutor(WORKERS) as pool:
        # Each clip takes the caller's context along, so it reads the same set of stems (voices.pin).
        pieces = list(pool.map(lambda held, clip: held.run(cut, clip), [copy_context() for _ in plan.clips],
                               plan.clips))  # fmt: skip
    for at, clip in enumerate(plan.clips):
        ready, pieces[at] = pieces[at], None  # let go of each one once it is mixed
        if ready is None:
            continue
        first, last, _, joins_a, joins_b, (piece, begun, resume) = ready
        side = ctx.out if clip.deck == "a" else ctx.in_
        if joins_a:
            a_from = begun
        if joins_b:
            b_to = resume
        _process(piece, clip, tempo, (first + origin) / SR)
        if not joins_a:
            edge = min(EDGE, len(piece))
            piece[:edge] *= np.linspace(0, 1, edge, dtype=np.float32)[:, None]
        if last != frames and clip.echo is None:
            stop = max(0, len(piece) - (EARLY - EDGE))
            begin = max(0, stop - EDGE)
            piece[begin:stop] *= np.linspace(1, 0, stop - begin, dtype=np.float32)[:, None]
            piece[stop:] = 0
        mix[first:last] += piece
        if outgoing is not None and clip.deck == "a":
            outgoing[0][first:last] += piece
        _trace(traces[clip.deck], clip, side, tempo, origin, hops, first, last)

    for overlay in plan.overlays:
        sound = read_audio(Path(overlay.path))[round(overlay.start_offset_s * SR) :]
        at = frame(overlay.hit_beat) - round((overlay.hit_at_s - overlay.start_offset_s) * SR)
        mix += slice_padded(sound, -at, frames) * np.float32(10 ** (overlay.gain_db / 20))

    a, b = traces["a"], traces["b"]
    power = a.gain**2 + b.gain**2
    progress = np.clip(hops / max(1, frame(plan.end)), 0, 1)
    crossfade = np.where(power > 1e-4, b.gain**2 / np.maximum(power, 1e-4), progress)
    return Rendered(
        audio=mix,
        a_from=a_from,
        b_to=b_to,
        start=max(0, min(frame(0), frame(plan.peak))),  # a double-time drop_on_4 peaks before beat 0
        land=frame(plan.land),
        peak=frame(plan.peak),
        end=frame(plan.end),
        cues=tuple((max(0, frame(c.at)), frame(c.at + c.beats) - frame(c.at), c) for c in plan.cues),
        a=a,
        b=b,
        crossfade=crossfade,
        plan=plan,
        tempo=tempo,
    )


def stretches(plan: RenderPlan, ctx: TransitionContext) -> bool:
    """Is any clip played at another speed? Those take seconds to render."""
    tempo = TempoMap(list(plan.tempo))
    for clip in plan.clips:
        if clip.fn is None and clip.follow:
            side = ctx.out if clip.deck == "a" else ctx.in_
            time = _ClipTime(tempo, clip)
            inside = [b for b, _ in plan.tempo if clip.at < b < clip.at + clip.beats]
            speeds = [time.bpm_in, time.bpm_out, *(tempo.bpm(b) for b in inside)]
            if clip.semitones or any(abs(x * side.fold / side.bpm - 1) > 1e-5 for x in speeds):
                return True
    return False


class _Stretched:
    """The last stretched pieces. The same move is often rendered again with only the other song changed."""

    def __init__(self, limit: int = 120_000_000) -> None:
        self.limit = limit  # bytes
        self._lock = threading.Lock()  # render workers only, never the audio callback
        self._held: dict[tuple[object, ...], tuple[weakref.ref[np.ndarray], np.ndarray]] = {}
        self._generation = 0

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
            self._held.clear()

    def __call__(self, audio: np.ndarray, wanted: np.ndarray, frames: int, semitones: float) -> np.ndarray:
        key = (id(audio), np.round(wanted, 1).tobytes(), frames, semitones)
        with self._lock:
            generation = self._generation
            held = self._held.pop(key, None)
            if held is not None and held[0]() is audio:  # an id can come back for another song
                self._held[key] = held
                return held[1].copy()
        piece = stretch_span(audio, wanted, MAP_STEP, frames, semitones)
        with self._lock:
            if generation != self._generation:  # stop() while the worker was stretching
                return piece
            self._held = {k: v for k, v in self._held.items() if v[0]() is not None}
            self._held[key] = weakref.ref(audio), piece.copy()
            while sum(x.nbytes for _, x in self._held.values()) > self.limit:
                del self._held[next(iter(self._held))]
        return piece


STRETCHED = _Stretched()


class _ClipTime:
    """Plan time as one clip hears it. Before its first beat and after its last its own tempo carries on,
    whatever the plan does there: clips start EARLY, and the plan's tempo may step right at either end."""

    def __init__(self, tempo: TempoMap, clip: Clip) -> None:
        self.tempo, self.first, self.last = tempo, clip.at, clip.at + clip.beats
        self.begin, self.end = tempo.seconds(self.first), tempo.seconds(self.last)
        self.bpm_in, self.bpm_out = tempo.bpm_after(self.first), tempo.bpm_before(self.last)

    def beat(self, seconds: float) -> float:
        if seconds <= self.begin:
            return self.first + (seconds - self.begin) * self.bpm_in / 60
        if seconds >= self.end:
            return self.last + (seconds - self.end) * self.bpm_out / 60
        return self.tempo.beat(seconds)

    def bpm(self, seconds: float) -> float:
        if seconds <= self.begin:
            return self.bpm_in
        if seconds >= self.end:
            return self.bpm_out
        return self.tempo.bpm_after(self.tempo.beat(seconds))


def _song_frame(clip: Clip, side: Side, beat: float) -> float:
    """Frame of the song under this plan beat, along a straight beat line through the cue."""
    return (side.cue_s + (clip.src + (beat - clip.at) * side.fold) * 60 / side.bpm) * SR


def _clip_audio(
    clip: Clip, side: Side, audio: np.ndarray, tempo: TempoMap, origin: int, first: int, last: int,
    joins_b: bool, seed: int, draft: bool = False,
) -> tuple[np.ndarray, int, int]:  # fmt: skip
    """The clip before EQ and gain, its first song frame, and the song frame that follows its last one."""
    frames = last - first
    if clip.fn is not None:
        begin = round((side.cue_s + clip.src * 60 / side.bpm) * SR)
        beats = clip.src_beats if clip.src_beats is not None else clip.beats * side.fold
        length = round(beats * 60 / side.bpm * SR)
        bpm = tempo.bpm_after(clip.at)
        fx = FxContext(SR, frames, 60 / bpm * SR, bpm, seed)
        made = np.asarray(clip.fn(slice_padded(audio, begin, length), fx), dtype=np.float32)
        if made.shape != (frames, 2):
            raise ValueError(f"{getattr(clip.fn, '__name__', 'fx')} returned {made.shape}, not {(frames, 2)}")
        return made.copy(), begin, begin + length

    knots = np.arange(0, frames + MAP_STEP, MAP_STEP)
    time = _ClipTime(tempo, clip)
    wanted = np.array([_song_frame(clip, side, time.beat((k + first + origin) / SR)) for k in knots])
    begin = round(wanted[0])
    if not clip.follow:
        wanted = wanted[0] + knots
    if clip.semitones == 0 and np.abs(wanted - wanted[0] - knots).max() < SR / 1000:
        return slice_padded(audio, begin, frames), begin, begin + frames

    if draft:
        places = np.interp(np.arange(frames), knots, wanted).astype(np.int64) - begin
        return slice_padded(audio, begin, int(places[-1]) + 1)[places], begin, begin + int(places[-1]) + 1
    piece = STRETCHED(audio, wanted, frames, clip.semitones)
    resume = round(float(np.interp(frames, knots, wanted)))
    if joins_b and frames > 4 * JOIN:
        # Line the waveforms up before crossfading, or the join would sound like a flanger.
        reach, window = REACH, 4096
        resume += best_lag(
            piece[-window:], slice_padded(audio, resume - window - reach, window + 2 * reach), reach
        )
        ramp = np.linspace(0, 1, JOIN, dtype=np.float32)[:, None]
        piece[-JOIN:] = piece[-JOIN:] * (1 - ramp) + slice_padded(audio, resume - JOIN, JOIN) * ramp
    return piece, begin, resume


def _process(piece: np.ndarray, clip: Clip, tempo: TempoMap, start_s: float) -> None:
    """EQ, filters, gain and echo, in place."""
    frames = len(piece)
    control = start_s + np.arange((frames + CONTROL - 1) // CONTROL) * CONTROL / SR

    def lane(points: Lane, times: np.ndarray, log: bool = False) -> np.ndarray:
        at = [tempo.seconds(beat) for beat, _ in points]
        values = [value for _, value in points]
        if log:
            return np.exp(np.interp(times, at, np.log(values)))
        return np.interp(times, at, values)

    samples = start_s + np.arange(frames) / SR
    for band, points in enumerate((clip.low_db, clip.mid_db, clip.high_db)):
        if points:
            dsp.eq_band(piece, lane(points, control), band)
    for move in clip.sweeps:
        dsp.sweep(
            piece, lane(move.hz, control, log=True), lane(move.wet, control), move.kind == "hpf", move.q
        )
    wet = None
    if clip.echo:
        send = piece * lane(clip.echo.send, samples).astype(np.float32)[:, None]
        delay = round(clip.echo.beats * 60 / tempo.bpm_after(clip.at) * SR)
        wet = dsp.echo(send, delay, lane(clip.echo.feedback, control), clip.echo.damp)
        wet *= lane(clip.echo.wet, samples).astype(np.float32)[:, None]
        # Leave the sub to the dry song.
        dsp.sweep(wet, np.full(len(control), 220.0), np.ones(len(control)), True, 0.707)
    piece *= lane(clip.gain, samples).astype(np.float32)[:, None]
    if wet is not None:
        piece += wet


def _trace(
    trace: DeckTrace, clip: Clip, side: Side, tempo: TempoMap, origin: int, hops: np.ndarray,
    first: int, last: int,
) -> None:  # fmt: skip
    to_the_end = last > hops[-2]
    active = np.flatnonzero((hops >= first) & ((hops < last) | to_the_end))
    time = _ClipTime(tempo, clip)
    points = [tempo.seconds(beat) for beat, _ in clip.gain], [value for _, value in clip.gain]
    for i in active:
        seconds = (hops[i] + origin) / SR
        if clip.fn is not None and clip.src_beats is not None:
            share = (hops[i] - first) / (last - first)
            position = side.cue_s + (clip.src + share * clip.src_beats) * 60 / side.bpm
            rate = clip.src_beats / max(clip.beats * side.fold, 1e-9)
        elif not clip.follow:
            begun = (first + origin) / SR
            position, rate = _song_frame(clip, side, time.beat(begun)) / SR + seconds - begun, 1.0
        else:
            position = _song_frame(clip, side, time.beat(seconds)) / SR
            rate = time.bpm(seconds) * side.fold / side.bpm
        trace.position_s[i], trace.rate[i] = max(0.0, position), rate
        trace.gain[i] = max(trace.gain[i], float(np.interp(seconds, *points)))
    after = hops >= last
    if len(active):
        trace.position_s[after] = trace.position_s[active[-1]]
