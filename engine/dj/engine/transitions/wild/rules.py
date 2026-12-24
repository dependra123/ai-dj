"""docs/MIX-FEEDBACK.md as measurements. Job M can score with this; every move is tested on it.

It looks at a finished plan and never trusts how it was made: voice edges come from the plan and the word
timings, everything about loudness from rendering each song on its own through the real mixdown.
Rules 4 to 6 (tempo jobs, note choice, no horns) can't be measured like this. Rule 1 means a breath, since
sample 8. PITCH isn't numbered in that file: nothing is shifted, and a voice only goes over music it fits.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np

from dj.analysis import lyrics
from dj.analysis.stems import CHROMA_RATE, pitch_classes, pitch_rank
from dj.engine import lines, points
from dj.engine.dsp import SR
from dj.engine.grid import BAR
from dj.engine.mixdown import Rendered, StemLoader, mixdown
from dj.engine.stretch import slice_padded
from dj.engine.tempo import TempoMap
from dj.engine.transitions import Clip, Deck, RenderPlan, Side, TransitionContext
from dj.engine.transitions.wild.keys import clash
from dj.engine.transitions.wild.song import NEAR_TOP

STEP = 0.01  # seconds between looks at the plan
PITCH = 10
ON = 0.15  # a clip under this gain isn't heard
HEARD_DB = -34.0  # a layer this far under the music still counts as audible
HOLE_DB = -30.0
LEAST_HOLE_S = 0.3
DROP_S = 0.05  # a stop that ends this close to the drop runs into it
OWN_REST_S = 0.65  # a stop of the song itself may last this long near a change
THIN_DB = 9.0  # a voice held back takes 3 to 7 dB with it over a full beat
GONE_S = 0.4  # 15 dB under the original for this long is a gap, whatever the bass does
ROLL_DB, ROLL_BASS_DB = 6.0, 9.0  # over either the last bar or the last two
ADDED_SAG_DB = 2.0  # allow for small level differences when the old song itself breaks down
BUILD_DB, BUILD_BASS_DB, LAST_BASS_DB = 3.0, 4.0, 6.0  # what a climb may lose before the drop
LAST_DB = 9.0  # and so may the last beat before the drop, against the old song left alone
OPEN = frozenset(("fake_drop", "reverse_swell", "tone_play"))  # they empty the old song on purpose
# Tricks that may not thin the old song out before the drop.
# In fake_drop and reverse_swell the dip is the point.
KEEPS_LEVEL = frozenset((
    "backspin", "vinyl_brake", "title_echo", "stutter",
    "vocal_handover", "tempo_jump", "tone_play", "house_flip", "beat_repeat",
))  # fmt: skip
DIP_DB = 7.0  # the approved parts of sample 6 stay under this
STEP_DB = 8.0
LEAVE_DB = 3.5  # sample 6 at 1:03, which was heard as a cut, fell 3 to 6 dB for 0.6 s after limiting
HOP = SR // 100


@dataclass(frozen=True)
class Problem:
    rule: int  # its number in docs/MIX-FEEDBACK.md
    beat: float
    what: str
    seconds: float = 0.0
    until: float = 0.0  # beat


@dataclass(frozen=True)
class Layers:
    """Each song on its own, through the same mixdown."""

    both: Rendered
    a: np.ndarray
    b: np.ndarray
    plain_a: np.ndarray  # the old song left alone, from the same moment on
    plain_b: np.ndarray  # the new song left alone, up to the same moment
    originals: tuple[np.ndarray, np.ndarray] | None = None


def layers(
    plan: RenderPlan, ctx: TransitionContext, audio_a: np.ndarray, audio_b: np.ndarray, stems: StemLoader
) -> Layers:
    def only(deck: Deck) -> Rendered:
        part = replace(plan, clips=tuple(c for c in plan.clips if c.deck == deck), overlays=())
        return mixdown(part, ctx, audio_a, audio_b, stems)

    # A mixdown is a plain sum, so the two halves make the whole and nothing is stretched twice.
    a, b, extra = only("a"), only("b"), mixdown(replace(plan, clips=()), ctx, audio_a, audio_b, stems)
    size = len(a.audio)
    both = replace(a, audio=a.audio + b.audio + extra.audio, b_to=b.b_to, b=b.b, plan=plan)
    return Layers(
        both, a.audio, b.audio, slice_padded(audio_a, both.a_from, size),
        slice_padded(audio_b, both.b_to - size, size), (audio_a, audio_b),
    )  # fmt: skip


@dataclass(frozen=True)
class _Singing:
    """One deck's voice, looked at every STEP seconds."""

    places: list[list[tuple[float, bool]]]  # song times being played, and whether by a voice-only clip
    level: np.ndarray  # how loud the voice is, 1 = the song's normal


def _look(plan: RenderPlan, side: Side, deck: Deck, words: lyrics.Lyrics | None) -> _Singing:
    """Where the song's voice is being played from at every step. Without words: its melody instead."""
    sources = ("mix", "vocals") if words else ("mix", "other")
    least = ON if words else 0.3
    tempo = TempoMap(list(plan.tempo))
    zero = tempo.seconds(plan.start)
    count = int((tempo.seconds(plan.tail_end) - zero) / STEP)
    beats = np.array([tempo.beat(zero + i * STEP) for i in range(count)])
    places: list[list[tuple[float, bool]]] = [[] for _ in range(count)]
    level = np.zeros(count)
    for clip in plan.clips:
        if clip.deck != deck or clip.source not in sources or clip.fn is not None:
            continue
        gain = np.interp(beats, [p[0] for p in clip.gain], [p[1] for p in clip.gain])
        begin = tempo.seconds(clip.at) - zero
        for i in np.flatnonzero((beats >= clip.at - 1e-6) & (beats < clip.at + clip.beats) & (gain > least)):
            passed = (beats[i] - clip.at) * side.fold * 60 / side.bpm if clip.follow else i * STEP - begin
            at = side.cue_s + clip.src * 60 / side.bpm + passed
            places[i].append((at, clip.source == "vocals"))
            if words:
                level[i] = max(level[i], gain[i] * words.level(at - 0.02, at + 0.02))
    return _Singing(places, level)


def _edges(
    sung: _Singing, words: lyrics.Lyrics, plan: RenderPlan, deck: Deck, beat_s: float
) -> list[Problem]:
    """Rule 1. Every place the voice starts, stops or jumps, unless it is a word being repeated."""
    tempo = TempoMap(list(plan.tempo))
    zero = tempo.seconds(plan.start)
    found: list[Problem] = []
    starts: list[tuple[int, float]] = []
    stops: list[tuple[int, float]] = []
    near = 0.035
    for i in range(1, len(sung.places)):
        before, now = sung.places[i - 1], sung.places[i]
        starts += [(i, p) for p, _ in now if not any(abs(p - q - STEP) < near for q, _ in before)]
        stops += [(i, q) for q, _ in before if not any(abs(p - q - STEP) < near for p, _ in now)]

    def chopped(at: float) -> bool:
        """A hook word fired again and again on purpose. It still has to start between two words."""
        return sum(abs(at - p) < near for _, p in starts) >= 2 and any(
            words.between_words(at + d) for d in (-0.03, 0.0, 0.03)
        )

    def from_chop(i: int, at: float) -> bool:
        recent = [(j, p) for j, p in starts if 0 < i - j <= 2.1 * beat_s / STEP]
        return any(abs(at - p - (i - j) * STEP) < 0.1 and chopped(p) for j, p in recent)

    for i, at in starts:
        if not (words.finished(at, 0.07) if deck == "b" else words.safe(at, 0.05)) and not chopped(at):
            what = f"{deck} starts inside a line at {at:.2f}s"
            found.append(Problem(1, tempo.beat(zero + i * STEP), what))
    for i, at in stops:
        # A chop may stop inside a word when it goes straight back to the start of it (a repeat).
        again = any(-3 <= j - i <= beat_s / STEP and 0 <= at - p <= 2.1 * beat_s for j, p in starts)
        over = words.finished(at, 0.05) if deck == "a" else words.safe(at, 0.05)
        if not again and not over and not from_chop(i, at):
            what = f"{deck} stops before its sentence ends at {at:.2f}s"
            found.append(Problem(1, tempo.beat(zero + i * STEP), what))
    return found


def _runs(flags: np.ndarray, least: int) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.r_[0, flags.astype(int), 0]))
    return [(a, b) for a, b in zip(edges[::2], edges[1::2], strict=True) if b - a >= least]


def _db(audio: np.ndarray, reference: float = 1.0) -> np.ndarray:
    """RMS over 100 ms, every 10 ms, in dB against a reference."""
    power = np.square(audio, dtype=np.float64).mean(axis=1)
    power = power[: len(power) // HOP * HOP].reshape(-1, HOP).mean(axis=1)
    smooth = np.convolve(power, np.ones(10) / 10, "same")
    return np.asarray(10 * np.log10(np.maximum(smooth, 1e-14)) - 20 * np.log10(max(reference, 1e-7)))


def holes(made: Rendered, old: np.ndarray, new: np.ndarray) -> list[Problem]:
    """Two bars each way, including solo audio outside a short transition.

    A rest the song has itself counts too: next to a change it sounds like the change broke.
    """
    from scipy.signal import butter, sosfilt

    tempo, plan = made.tempo, made.plan
    zero = tempo.seconds(plan.start)
    start = max(-made.a_from, round((tempo.seconds(plan.land - 8) - zero) * SR))
    end = min(len(made.audio) + len(new) - made.b_to, round((tempo.seconds(plan.land + 8) - zero) * SR))
    length = end - start
    if length < HOP:
        return [Problem(8, plan.land, "missing change window")]
    split = made.land - start
    a = slice_padded(old, made.a_from + start, split)
    b = slice_padded(new, made.b_to - len(made.audio) + made.land, length - split)
    plain = np.concatenate((a, b))
    audio = plain.copy()
    first, last = max(0, start), min(end, len(made.audio))
    audio[first-start:last-start] = made.audio[first:last]
    high = butter(4, 300, "highpass", fs=SR, output="sos")
    found = []

    def beat(i: int) -> float:
        return tempo.beat(zero + (start + i * HOP) / SR)

    def power(x: np.ndarray) -> np.ndarray:
        blocks = x[:length // HOP * HOP].reshape(-1, HOP * 2)
        return np.square(blocks, dtype=np.float64).mean(axis=1)

    past = old[max(0, made.a_from + start - 6 * split) : max(0, made.a_from + start)]  # up to 12 bars more
    usual = {"full": 0.0, "above 300 Hz": 0.0}
    if len(past) >= 2 * HOP:
        for label, heard in (("full", past), ("above 300 Hz", sosfilt(high, past, axis=0))):
            blocks = heard[: len(heard) // HOP * HOP].reshape(-1, HOP * 2)
            usual[label] = float(np.percentile(np.square(blocks, dtype=np.float64).mean(axis=1), 70))

    for label in ("full", "above 300 Hz"):
        if label != "full":
            audio, plain = (sosfilt(high, x, axis=0) for x in (audio, plain))
        level, original = power(audio), power(plain)
        # Each side is held against its own music, so a softer new song isn't a hole. A much softer one is.
        drop = min(max(1, split // HOP), len(level) - 1)
        # The old side also counts from its last bars, or one long rest would pass as the song's own level.
        own = max(np.percentile(original[:drop], 70), usual[label] * 10**-0.6)
        before = max(np.percentile(level[:drop], 70), own)
        after = max(np.percentile(level[drop:], 70), np.percentile(original[drop:], 70), before * 10 ** -0.6)
        floor = np.where(np.arange(len(level)) < drop, before, after) * 10 ** (-12 / 10)
        for left, right in _runs(level < floor, 1):
            # In fast songs half a beat is only a gap between two hits.
            if beat(right) - beat(left) <= 0.50001 or (right - left) * STEP < LEAST_HOLE_S:
                continue
            length_s = (right - left) * STEP
            # The song's own short stop is part of its beat, unless it comes right on the drop.
            quiet = 1.6 * (before if left < drop else after) * 10**-1.2
            own_rest = (original[left:right] < quiet).mean() > 0.9
            on_drop = left < drop + 60 / tempo.bpm_after(plan.land) / STEP and right > drop - DROP_S / STEP
            if own_rest and not on_drop and length_s <= OWN_REST_S:
                continue
            found.append(Problem(8, beat(left), f"{label} hole for {length_s:.2f}s", length_s, beat(right)))
    return found


def losses(
    made: Rendered, old: np.ndarray, new: np.ndarray, before: bool = True, split: bool = True
) -> list[Problem]:  # fmt: skip
    """What the mix lost against the two songs left alone: short gaps in the upper half that the bass hides,
    and a slow fade over bars, which no single rest shows.

    before: also look ahead of the drop. split: the old song has stems. Without them an echo rings alone
    over its last beat, and nothing can play under it.
    """
    from scipy.signal import butter, sosfilt

    tempo, land = made.tempo, made.land
    zero = tempo.seconds(made.plan.start)
    steady = not any(at > made.plan.land + 1e-6 for at, _ in made.plan.tempo)
    parts = [("old", 0, land, slice_padded(old, made.a_from, land))] if before else []
    if steady:  # on a moving tempo there is no same moment in the original
        rest = len(made.audio) - land
        parts.append(("new", land, len(made.audio), slice_padded(new, made.b_to - rest, rest)))
    bands = {
        "": None,
        " above 300 Hz": butter(4, 300, "highpass", fs=SR, output="sos"),
        " below 150 Hz": butter(4, 150, "lowpass", fs=SR, output="sos"),
    }
    found = []
    for song, first, last, plain in parts:
        bpm = tempo.bpm(made.plan.land - 0.5) if song == "old" else tempo.bpm_after(made.plan.land)
        beat = 60 / bpm / STEP
        for band, sos in bands.items():
            pair = [x if sos is None else sosfilt(sos, x, axis=0) for x in (made.audio[first:last], plain)]
            mix, own = (
                np.square(x[: len(x) // HOP * HOP], dtype=np.float64).reshape(-1, HOP * 2).mean(axis=1) + 1e-9
                for x in pair
            )
            if len(mix) < 2 * beat:
                continue

            def beat_at(i: int, start: int = first) -> float:
                return tempo.beat(zero + start / SR + i * STEP)

            def smooth(x: np.ndarray, size: int) -> np.ndarray:
                total = np.cumsum(np.r_[0.0, x])
                return (total[size:] - total[:-size]) / size

            if band != " below 150 Hz" and (split or song == "new"):
                gone = (smooth(mix, 5) < smooth(own, 5) / 32) & (smooth(own, 5) > np.percentile(own, 70) / 16)
                for a, b in _runs(gone, round(GONE_S / STEP)):
                    what = f"{(b - a) * STEP:.2f}s missing from the {song} song{band}"
                    found.append(Problem(8, beat_at(a), what, (b - a) * STEP, beat_at(b)))
            # The new song without its voice may be softer, but not empty for over a beat.
            if song == "new" and band != " below 150 Hz" and len(mix) > 2 * beat:
                size = round(beat)
                less = 10 * np.log10(smooth(own, size) / smooth(mix, size))
                less[smooth(own, size) < np.percentile(own, 70) / 16] = 0
                for a, b in _runs(less > THIN_DB, size):
                    what = f"{less[a:b].max():.0f} dB{band} lost for {(b - a) * STEP:.1f}s after the drop"
                    found.append(Problem(8, beat_at(a), what, (b - a) * STEP, beat_at(b + size)))
            bar = round(4 * beat)
            if song == "old" and len(mix) > bar:
                less = 10 * np.log10(smooth(own, bar) / smooth(mix, bar))
                less[smooth(own, bar) < 10**-3.5] = 0
                # A window is a bar long, so a run of one bar has lost two.
                for a, b in _runs(less > (9 if band == " below 150 Hz" else 6), bar):
                    what = f"{less[a:b].max():.0f} dB{band} lost over {(b - a) / bar + 1:.0f} bars"
                    found.append(Problem(8, beat_at(a), what, (b - a) * STEP, beat_at(b + bar)))
    return found


def silences(made: Rendered, old: np.ndarray, new: np.ndarray, before: bool = True) -> list[Problem]:
    """Near silence anywhere in the mix that its song doesn't have there. Taking a voice away uncovers these:
    the beat rests for a moment, the next line fills the rest, and that line is muted.

    before: also look ahead of the drop.
    """
    from scipy.signal import butter, sosfilt

    zero, rate = made.tempo.seconds(made.plan.start), SR / HOP
    size = len(made.audio)
    parts = [(0, made.land, slice_padded(old, made.a_from, made.land))] if before else []
    if any(at > made.plan.land + 1e-6 for at, _ in made.plan.tempo):  # the song isn't at its own speed there
        where = np.interp(np.arange(made.land, size), np.arange(len(made.b.position_s)) * 256,
                          made.b.position_s * SR).astype(int)  # fmt: skip
        plain = new[np.clip(where, 0, len(new) - 1)]
    else:
        plain = slice_padded(new, made.b_to - (size - made.land), size - made.land)
    parts.append((made.land, size, plain))
    high = butter(4, 300, "highpass", fs=SR, output="sos")
    found = []
    for first, last, plain in parts:
        for band in ("", " above 300 Hz"):
            pair = [sosfilt(high, x, axis=0) if band else x for x in (made.audio[first:last], plain)]
            mix, own = (
                np.square(x[: len(x) // HOP * HOP], dtype=np.float64).reshape(-1, HOP * 2).mean(axis=1)
                for x in pair
            )
            if len(own) < 5 or (usual := float(np.percentile(own, 75))) < 1e-7:
                continue
            quiet = np.convolve(mix, np.ones(5) / 5, "same") < usual / 160
            for a, b in _runs(~quiet, 1):  # one tick doesn't end a silence
                if b - a <= 3 and a > 0 and b < len(quiet):
                    quiet[a:b] = True
            for a, b in _runs(quiet, round((LEAST_HOLE_S - 0.03) * rate)):
                if (own[a:b] > usual / 40).mean() > 0.1:
                    long, at = (b - a) / rate, [zero + first / SR + i / rate for i in (a, b)]
                    what = f"{long:.2f}s of silence{band} where the song plays on"
                    found.append(Problem(8, made.tempo.beat(at[0]), what, long, made.tempo.beat(at[1])))
    return found


def sag_db(made: Rendered, old: np.ndarray) -> float:
    """How far the music sinks just before the drop: the softest bar of the last two, and the last beat
    with a bit of grace, against the four bars before them."""
    beat = 60 / made.tempo.bpm(made.plan.land - 0.5) * SR
    lead = slice_padded(old, made.a_from - round(6 * BAR * beat), round(6 * BAR * beat))
    heard = np.concatenate((lead, made.audio[: made.land]))
    return points.sag(heard, len(heard), beat)


def roll_db(made: Rendered, old: np.ndarray, begin: float) -> tuple[float, float]:
    """Roll against the quieter of the last bar and the last two, for full mix and bass separately."""
    from scipy.signal import butter, sosfilt

    tempo = made.tempo
    at = round((tempo.seconds(begin) - tempo.seconds(made.plan.start)) * SR)
    size = round(2 * BAR * 60 / tempo.bpm(begin - 0.5) * SR)
    lead = slice_padded(old, made.a_from - size, size)
    heard = np.concatenate((lead, made.audio[: made.land]))
    low = sosfilt(butter(4, 150, "lowpass", fs=SR, output="sos"), heard, axis=0)

    def rise(x: np.ndarray) -> float:
        before = x[at : size + at]
        ref = min(points.power(before), points.power(before[size // 2 :]))
        return float(10 * np.log10(points.power(x[size + at :]) / ref))

    return rise(heard), rise(low)


def build_db(made: Rendered, old: np.ndarray, begin: float) -> tuple[float, float, float]:
    """What a build that starts on plan beat `begin` loses against the two bars before it, in its last 4 s:
    (all of it, its bass, the bass in the last beat)."""
    from scipy.signal import butter, sosfilt

    tempo = made.tempo
    size = round(2 * BAR * 60 / tempo.bpm(begin) * SR)
    at = round((tempo.seconds(begin) - tempo.seconds(made.plan.start)) * SR)
    heard = np.concatenate((slice_padded(old, made.a_from - size, size), made.audio[: made.land]))
    low = sosfilt(butter(4, 150, "lowpass", fs=SR, output="sos"), heard, axis=0)
    beat = round(60 / tempo.bpm(made.plan.land - 0.5) * SR)
    full, bass, last = (
        10 * np.log10(points.power(x[at : at + size]) / points.power(x[-end:]))
        for x, end in ((heard, 4 * SR), (low, 4 * SR), (low, beat))
    )
    return float(full), float(bass), float(last)


def sink_db(made: Rendered, old: np.ndarray, new: np.ndarray) -> float:
    """How far the music sinks into a quiet opening. No single rest shows it: holes() sees softer music."""
    beat = 60 / made.tempo.bpm_after(made.plan.land) * SR
    size = round(2 * BAR * 60 / made.tempo.bpm(made.plan.land - 0.5) * SR)
    at = made.a_from + made.land
    left = len(made.audio) - made.land
    rest = new[made.b_to : made.b_to + max(0, round(4 * BAR * beat) - left)]
    opens = points.opening(np.concatenate((made.audio[made.land :], rest)), beat)
    return float(10 * np.log10(points.power(old[max(0, at - size) : max(0, at)]) / opens))


def carry_db(made: Rendered, outgoing: np.ndarray) -> float:
    """Audible carry from either deck, clear of the attack on the downbeat."""
    land = round(made.land / HOP)
    beat = round(60 / made.tempo.bpm_after(made.plan.land) / STEP)
    level = _db(made.audio)
    ref = max(float(np.percentile(level, 75)), float(level.max()) - 16, -75.0)
    tail = _db(outgoing)[land + 12:land + beat].max(initial=-140)
    lead = _db(made.audio - outgoing)[max(0, land - beat):max(0, land - 12)].max(initial=-140)
    return float(max(tail, lead) - ref)


def bass_overlap(a: np.ndarray, b: np.ndarray) -> bool:
    """Short windows keep a clean handoff from looking like two sustained notes."""
    from scipy.signal import butter, sosfilt

    low = butter(4, 110, fs=SR, output="sos")

    def bass(x: np.ndarray) -> np.ndarray:
        frames = 5 * HOP
        band = sosfilt(low, x[:len(x)//frames*frames], axis=0)
        return np.square(band.reshape(-1, frames * 2)).mean(axis=1)

    left, right = bass(a), bass(b)
    top = max(float(np.percentile(np.maximum(left, right), 95)), 1e-4)
    return bool(_runs((left > 0.25 * top) & (right > 0.25 * top), 2))


def lost_db(made: Rendered, old: np.ndarray) -> float:
    """How much quieter the last beat before the drop is than the old song left alone."""
    size = round(60 / made.tempo.bpm(made.plan.land - 0.5) * SR)
    first = max(0, made.land - size)
    plain = slice_padded(old, made.a_from + first, made.land - first)

    def power(x: np.ndarray) -> float:
        return float(np.mean(np.square(x, dtype=np.float64))) + 1e-9

    return float(10 * np.log10(power(plain) / power(made.audio[first : made.land])))


def jump_db(made: Rendered, beat: float | None = None) -> float:
    """Level step across the drop, or another beat, over a beat each side."""
    at = made.land
    if beat is not None:
        at = round((made.tempo.seconds(beat) - made.tempo.seconds(made.plan.start)) * SR)

    size = round(60 / made.tempo.bpm_after(made.plan.land) * SR)

    def power(x: np.ndarray) -> float:
        return float(np.mean(np.square(x))) + 1e-12

    return float(10 * np.log10(power(made.audio[at : at + size]) / power(made.audio[max(0, at - size) : at])))


@dataclass(frozen=True)
class Fault:
    """Why a finished mix may not play, and how bad it would be if nothing else was left."""

    what: str
    weight: float
    carry: int = 0  # bars of old drums over the drop that would fill it
    old: bool = False  # it is in the old song alone, so another way into the new one won't help


def veto(made: Rendered, ctx: TransitionContext, old: np.ndarray, new: np.ndarray,
         outgoing: np.ndarray, name: str) -> Fault | None:  # fmt: skip
    """The live gate uses the same samples as the monitor. The worst fault comes first."""
    if not np.isfinite(made.audio).all():
        return Fault("invalid samples", np.inf)
    voices = []
    sides: tuple[tuple[Deck, Side], ...] = (("a", ctx.out), ("b", ctx.in_))
    for deck, side in sides:
        words = lines.voice_map(side.track_id, side.analysis, deck == "b")
        if words is None:
            continue
        sung = _look(made.plan, side, deck, words)
        voices.append(sung.level)
        if any(c.source == "vocals" and max(g for _, g in c.gain) > ON for c in made.plan.clips):
            if cuts := _edges(sung, words, made.plan, deck, 60 / side.bpm):
                return Fault(cuts[0].what, 20)
    if len(voices) == 2 and np.any(np.minimum(*voices) > 0.3):
        return Fault("both voices at once", 20)
    if bass_overlap(outgoing, made.audio - outgoing):
        return Fault("two basslines", 10)
    if carry_db(made, outgoing) < HEARD_DB:
        return Fault("nothing carries across the change", 5, 1)
    # Without stems an echo rings alone over its last beats, and nothing can play under it.
    if name not in OPEN and ctx.out.stems:
        if (sag := sag_db(made, old)) > points.SAG_DB:
            beat = 60 / made.tempo.bpm(made.plan.land - 0.5) * SR
            own = points.sag(old, made.a_from + made.land, beat)
            if sag > own + ADDED_SAG_DB:
                return Fault(f"sinks {sag:.0f} dB just before the drop (song {own:.0f})", sag / 20, old=True)
        if (lost := lost_db(made, old)) > LAST_DB:
            return Fault(f"its last beat is {lost:.0f} dB down", lost / 20, old=True)
    if gaps := holes(made, old, new):
        late = [gap for gap in gaps if gap.until > made.plan.land + 0.5]
        # Old drums over the drop don't help a hole before it.
        bars = int(np.ceil((max(g.until for g in late) - made.plan.peak + 1) / BAR)) if late == gaps else 0
        seconds = sum(gap.seconds for gap in gaps)
        return Fault(gaps[0].what, seconds, min(3, max(0, bars)), old=gaps[0].until < made.plan.land - 0.5)
    if gone := losses(made, old, new, name not in OPEN, bool(ctx.out.stems)):
        return Fault(gone[0].what, sum(p.seconds for p in gone), old=gone[0].until < made.plan.land - 0.5)
    if quiet := silences(made, old, new, name not in OPEN):
        return Fault(quiet[0].what, 2 * max(p.seconds for p in quiet), old=quiet[0].until < made.plan.land)
    if name == "beat_repeat":
        begin = next((c.at for c in made.plan.cues if c.name == "stutter"), None)
        if begin is not None:
            full, bass = roll_db(made, old, begin)
            if full > ROLL_DB or bass > ROLL_BASS_DB:
                return Fault(f"the roll is {full:.0f} dB over the music before it, its bass {bass:.0f}", 1)
    if name == "tempo_jump":
        full, bass, last = build_db(made, old, made.plan.tempo[0][0] - BAR)
        if full > BUILD_DB or bass > BUILD_BASS_DB or last > LAST_BASS_DB:
            what = f"the build loses {full:.0f} dB, its bass {bass:.0f} and {last:.0f} in the last beat"
            return Fault(what, 1)
    if (sunk := sink_db(made, old, new)) > points.SOFT_DB:
        return Fault(f"opens {sunk:.0f} dB under the old song", sunk / 20)
    if name in KEEPS_LEVEL and lost_db(made, old) > 5:
        return Fault("the trick takes more than 5 dB away", 1)
    if name in ("beat_repeat", "stutter") and jump_db(made) < -5:
        return Fault("the drop is weaker than the roll into it", 1)
    return None


def check(plan: RenderPlan, ctx: TransitionContext, heard: Layers) -> list[Problem]:
    """Everything wrong with a mix, in order. Empty is a pass."""
    found = holes(heard.both, *heard.originals) if heard.originals else []
    if heard.originals:
        found += silences(heard.both, *heard.originals)
    tempo = heard.both.tempo
    zero = tempo.seconds(plan.start)

    def beat(step: float) -> float:
        return round(tempo.beat(zero + step * STEP), 2)

    def step(at: float) -> int:
        return round((tempo.seconds(at) - zero) / STEP)

    sung: dict[str, _Singing] = {}
    sides: tuple[tuple[Deck, Side], ...] = (("a", ctx.out), ("b", ctx.in_))
    for deck, side in sides:
        words = (lines.sure if deck == "b" else lines.heard)(lyrics.load(side.track_id), side.analysis)
        if words is None:
            what = f"can't check the {deck} voice: song {side.track_id} has no lyrics"
            found.append(Problem(1, plan.start, what))
            continue
        sung[deck] = _look(plan, side, deck, words)
        found += _edges(sung[deck], words, plan, deck, 60 / side.bpm)
        found += [p for c in plan.clips if c.deck == deck for p in _silent(c, side, words, tempo)]

    found += _off_key(plan, ctx, sung, beat)
    if len(sung) == 2:
        a, b = sung["a"].level, sung["b"].level
        both = (a > 0.3) & (b > 0.3)
        # Join up syllables: two raps leave each other tiny gaps.
        busy = np.convolve(both, np.ones(25), "same") > 8
        for first, last in _runs(busy, 45):
            found.append(Problem(7, beat(first), f"both voices at once for {(last - first) * STEP:.1f}s"))
        voiced = np.flatnonzero(a > 0.3)
        if len(voiced):
            gone = voiced[-1]
            tail = _db(heard.a, _normal(heard))[gone + 12 : gone + 90]
            if not len(tail) or tail.max() < HEARD_DB:
                found.append(Problem(7, beat(gone), "the old voice ends with no echo or beat after it"))

    normal = _normal(heard)
    total, a_db, b_db = (_db(x, normal) for x in (heard.both.audio, heard.a, heard.b))
    land = min(step(plan.land), len(total) - 1)
    pulse = round(60 / ctx.in_bpm / STEP)

    old, new = np.flatnonzero(a_db > HEARD_DB), np.flatnonzero(b_db > HEARD_DB)
    if not len(old) or not len(new) or old[-1] - new[0] < pulse:
        found.append(Problem(8, plan.land, "the old song is gone before the new one can be heard"))
    after_a = a_db[land + 12 : land + pulse].max(initial=-99.0)
    before_b = b_db[max(0, land - pulse) : max(1, land - 12)].max(initial=-99.0)
    if max(after_a, before_b) < HEARD_DB:
        found.append(Problem(2, plan.land, "nothing carries across the change"))
    for first, last in _runs(total[5:-5] < HOLE_DB, 15):
        found.append(Problem(8, beat(first + 5), f"the music stops for {(last - first) * STEP:.2f}s"))

    found += _all_at_once(plan, ctx, heard, sung, beat, step)
    found += [Problem(8, beat(at), what) for at, what in _holes(plan, heard, sung, normal, step)]

    if bass_overlap(heard.a, heard.b):
        found.append(Problem(3, plan.land, "two basslines"))
    return sorted(found, key=lambda p: p.beat)


def _off_key(
    plan: RenderPlan, ctx: TransitionContext, sung: dict[str, _Singing], beat: Callable[[float], float]
) -> list[Problem]:
    """Shifted songs, and voices laid over music of the other song that they don't fit."""
    found = [
        Problem(PITCH, c.at, f"{c.deck} is shifted {c.semitones:+g} semitones")
        for c in plan.clips
        if c.semitones
    ]
    sides: dict[str, Side] = {"a": ctx.out, "b": ctx.in_}
    pairs: tuple[tuple[Deck, Deck], ...] = (("a", "b"), ("b", "a"))
    for deck, other in pairs:
        if deck not in sung:
            continue
        voice, bed = sung[deck], _look(plan, sides[other], other, None)
        over = [i for i in np.flatnonzero(voice.level > 0.3) if voice.places[i] and bed.places[i]]
        if len(over) * STEP < 2:
            continue
        rows = pitch_classes(sides[deck].track_id), pitch_classes(sides[other].track_id)
        total = []
        for notes, places in ((rows[0]["voice"], voice.places), (rows[1]["backing"], bed.places)):
            at = [min(max(0, round(places[i][0][0] * CHROMA_RATE)), len(notes) - 1) for i in over]
            total.append(np.asarray(notes, dtype=np.float64)[at].sum(axis=0))
        rank = pitch_rank(*total)
        if clash(sides[deck].analysis.key.camelot, sides[other].analysis.key.camelot) > 1 or rank > NEAR_TOP:
            what = f"the {deck} voice doesn't fit the music under it (rank {rank} of 12)"
            found.append(Problem(PITCH, beat(over[0]), what))
    return found


def _all_at_once(
    plan: RenderPlan, ctx: TransitionContext, heard: Layers, sung: dict[str, _Singing],
    beat: Callable[[float], float], step: Callable[[float], int],
) -> list[Problem]:  # fmt: skip
    """The old bass and voice leaving on one beat while the new song is still quiet."""
    if "a" not in sung:
        return []
    beat_steps = round(60 / ctx.out.bpm / STEP)
    low, level = _low(heard.a), _slow_db(heard.both.audio, _normal(heard))
    playing = low > 0.3 * max(float(np.percentile(low, 90)), 1e-6)
    words = np.flatnonzero(sung["a"].level > 0.3)
    bass = np.flatnonzero(playing)
    if not len(words) or not len(bass) or abs(int(words[-1]) - int(bass[-1])) > beat_steps:
        return []
    gone = max(int(words[-1]), int(bass[-1]))
    before, after = level[max(0, gone - 200) : gone], level[gone + 15 : gone + 115]
    ahead = range(gone, min(gone + 2 * beat_steps, len(sung["b"].level))) if "b" in sung else range(0)
    if any(sung["b"].level[i] > 0.3 and all(only for _, only in sung["b"].places[i]) for i in ahead):
        return []  # straight into the new voice on its own: a fake drop, which is approved
    if gone > step(plan.land) - beat_steps // 2 or len(before) < 60:
        return []
    if not _runs(after < np.median(before) - LEAVE_DB, 40):
        return []
    return [Problem(8, beat(gone), "bass and voice leave together and the new part is quiet")]


def _slow_db(audio: np.ndarray, reference: float) -> np.ndarray:
    """RMS over 0.3 s, every 10 ms. Edges repeat instead of reading as silence."""
    power = np.square(audio, dtype=np.float64).mean(axis=1)
    power = power[: len(power) // HOP * HOP].reshape(-1, HOP).mean(axis=1)
    smooth = np.convolve(np.pad(power, 15, "edge"), np.ones(30) / 30, "same")[15:-15]
    return np.asarray(10 * np.log10(np.maximum(smooth, 1e-14)) - 20 * np.log10(max(reference, 1e-7)))


def _holes(
    plan: RenderPlan, heard: Layers, sung: dict[str, _Singing], normal: float, step: Callable[[float], int]
) -> list[tuple[int, str]]:
    """Dips and downward steps in loudness within a second of anything starting or ending.

    A voice singing on its own is meant to be quieter (fake drop, last line alone), so that isn't a hole.
    """
    level = _slow_db(heard.both.audio, normal)
    size = len(level)
    # Rap beats have stops of their own. Where the untouched song is just as quiet, it isn't our doing.
    own = np.zeros(size, bool)
    until = min(size, step(min([plan.land, *(b for b, _ in plan.tempo[1:])])))
    own[:until] = _slow_db(heard.plain_a, normal)[:until] < level[:until] + 3
    since = step(max([plan.land, *(b for b, _ in plan.tempo)]))
    own[since:] = _slow_db(heard.plain_b, normal)[since:] < level[since:] + 3
    solo = np.zeros(size, bool)
    for one in sung.values():
        alone = [bool(p) and all(only for _, only in p) for p in one.places]
        voiced = (one.level > 0.3) & np.array(alone, dtype=bool)
        near = np.convolve(voiced, np.ones(61), "same") > 0  # its words have gaps too
        solo[: len(near)] |= near[:size]
    changes = np.zeros(size, bool)
    for clip in plan.clips:
        for edge in (clip.at, clip.at + clip.beats, *(b for b, _ in clip.gain)):
            at = step(edge)
            if 50 < at < size - 50:
                changes[max(0, at - 100) : at + 100] = True

    dip, drop = np.zeros(size, bool), np.zeros(size, bool)
    for i in np.flatnonzero(changes & ~solo & ~own):
        before, after = level[max(0, i - 220) : max(1, i - 30)], level[i + 30 : i + 220]
        if len(before) < 60 or len(after) < 60:
            continue
        old, new = float(np.median(before)), float(np.median(after))
        dip[i] = level[i] < min(old, new) - DIP_DB
        drop[i] = new < old - STEP_DB and not solo[i + 30 : i + 220].any()
    found = [(a, f"a {(b - a) * STEP:.1f}s dip in loudness") for a, b in _runs(dip, 20)]
    return found + [(a, "a sudden step down in loudness") for a, b in _runs(drop, 20)]


def _normal(heard: Layers) -> float:
    """How loud this transition usually is, RMS."""
    return float(10 ** (np.percentile(_db(heard.both.audio), 75) / 20))


def _low(audio: np.ndarray) -> np.ndarray:
    from scipy.signal import butter, sosfilt

    bass = sosfilt(butter(4, 110, fs=SR, output="sos"), audio.mean(axis=1))
    bass = bass[: len(bass) // HOP * HOP].reshape(-1, HOP)
    return np.sqrt(np.convolve(np.square(bass).mean(axis=1), np.ones(25) / 25, "same"))


def _silent(clip: Clip, side: Side, words: lyrics.Lyrics, tempo: TempoMap) -> list[Problem]:
    """Rule 9: a voice on its own has to be there."""
    if clip.source != "vocals" or clip.fn is not None:
        return []
    ends = [b for b, gain in clip.gain if gain <= ON and b > clip.at] + [clip.at + clip.beats]
    if max(g for _, g in clip.gain) <= ON:
        if clip.echo is None:
            return []
        ends = [b for b, send in clip.echo.send if send == 0.0 and b > clip.at] + ends  # an echo of one word
    stop = min(ends)
    seconds = (
        (stop - clip.at) * side.fold * 60 / side.bpm
        if clip.follow else tempo.seconds(stop) - tempo.seconds(clip.at)
    )  # fmt: skip
    begin = side.cue_s + clip.src * 60 / side.bpm
    level = words.level(begin, begin + seconds)
    if level >= 0.3:
        return []
    return [Problem(9, clip.at, f"the {clip.deck} voice is nearly silent at {begin:.2f}s ({level:.2f})")]


def off_grid_ms(heard: Layers, plan: RenderPlan, deck: Deck, first: float, last: float) -> float | None:
    """How late one song's drum hits sit against the plan's beats in a stretch. None when it has too few.

    Songs' own hits sit up to 20 ms off their grids, so compare the two decks: the difference is the flam.
    """
    from dj.analysis.stems import hit_times_ms, usual_offset_ms

    tempo = heard.both.tempo
    zero = tempo.seconds(plan.start)
    hits = np.asarray(hit_times_ms(heard.a if deck == "a" else heard.b, SR), dtype=np.float64) / 1000 + zero
    beats = np.array([tempo.beat(t) for t in hits])
    inside = (beats > first - 0.1) & (beats < last)
    off = [(t - tempo.seconds(round(b))) * 1000 for t, b in zip(hits[inside], beats[inside], strict=True)]
    return usual_offset_ms(np.array(off), least=8)
