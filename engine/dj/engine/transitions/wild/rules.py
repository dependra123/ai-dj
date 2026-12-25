"""docs/MIX-FEEDBACK.md as measurements. Job M can score with this; every move is tested on it.

It looks at a finished plan and never trusts how it was made: voice edges come from the plan and the word
timings, everything about loudness from rendering each song on its own through the real mixdown.
Rules 4 to 6 (tempo jobs, note choice, no horns) can't be measured like this. Rule 1 is the awkward-cut
checks in cuts.py since Dec 24. PITCH isn't numbered in that file: nothing is shifted, and a voice only goes
over music it fits.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np

from dj.analysis import lyrics
from dj.analysis.stems import CHROMA_RATE, pitch_classes, pitch_rank
from dj.engine import lines, points
from dj.engine.dsp import SR
from dj.engine.fx.drums import CLAPS, KICKS, Groove
from dj.engine.grid import BAR
from dj.engine.mixdown import Rendered, StemLoader, mixdown
from dj.engine.stretch import slice_padded
from dj.engine.tempo import TempoMap
from dj.engine.transitions import Clip, Deck, Lane, RenderPlan, Side, TransitionContext
from dj.engine.transitions.wild import cuts, limits
from dj.engine.transitions.wild.hand import Pulse
from dj.engine.transitions.wild.keys import clash
from dj.engine.transitions.wild.song import NEAR_TOP

STEP = 0.01  # seconds between looks at the plan
PITCH = 10
SLOWEST_FADE_S = 0.09  # of an approved voice cut (P4: 90 ms). A slower one has no edge
CHOP_BEATS = 1.0  # a longer piece is a phrase, not a chop. The longest approved chop is 0.69 beats (P4)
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
        if clip.deck != deck or clip.source not in sources or not _sings(clip):
            continue
        gain = np.interp(beats, [p[0] for p in clip.gain], [p[1] for p in clip.gain])
        begin = tempo.seconds(clip.at) - zero
        for i in np.flatnonzero((beats >= clip.at - 1e-6) & (beats < clip.at + clip.beats) & (gain > least)):
            passed = _passed(clip, side, float(beats[i]), i * STEP - begin)
            at = side.cue_s + clip.src * 60 / side.bpm + passed
            places[i].append((at, clip.source == "vocals"))
            if words:
                level[i] = max(level[i], gain[i] * words.level(at - 0.02, at + 0.02))
    return _Singing(places, level)


def _sings(clip: Clip) -> bool:
    """Effects make something else of a voice. A Pulse only fits it to another clock: still a voice."""
    return clip.fn is None or isinstance(clip.fn, Pulse)


def _passed(clip: Clip, side: Side, beat: float, seconds: float) -> float:
    """Seconds of the song a clip has played by this beat, `seconds` after it began."""
    if isinstance(clip.fn, Pulse):
        return (beat - clip.at) / clip.beats * (clip.src_beats or clip.beats * side.fold) * 60 / side.bpm
    return (beat - clip.at) * side.fold * 60 / side.bpm if clip.follow else seconds


def _at(lane: Lane, beat: float) -> float:
    return float(np.interp(beat, [p[0] for p in lane], [p[1] for p in lane]))


def _pieces(plan: RenderPlan, side: Side, deck: Deck, chops: bool) -> list[cuts.Piece]:
    """Every stretch of this song's voice in the plan, for cuts.find()."""
    tempo, made = TempoMap(list(plan.tempo)), []
    for clip in plan.clips:
        if clip.deck != deck or clip.source not in ("mix", "vocals") or not _sings(clip):
            continue
        begin, end = tempo.seconds(clip.at), tempo.seconds(clip.at + clip.beats)
        if end - begin < STEP:
            continue
        coarse = np.arange(begin, end + STEP, STEP)
        times = np.arange(begin, end, 0.001)
        beats = np.interp(times, coarse, [tempo.beat(float(t)) for t in coarse])
        gain = np.interp(beats, [p[0] for p in clip.gain], [p[1] for p in clip.gain])

        def source(t: float, clip: Clip = clip, begin: float = begin) -> float:
            passed = _passed(clip, side, tempo.beat(t), t - begin)
            return side.cue_s + clip.src * 60 / side.bpm + passed

        for first, last in _runs(gain > ON, round(STEP / 0.001)):
            slow = round(SLOWEST_FADE_S / 0.001)
            up, down = gain[first : first + slow], gain[max(first, last - slow) : last][::-1]
            rise, fall = (int(np.argmax(x >= 0.9 * x.max())) / 1000 + 0.001 for x in (up, down))
            # mixdown fades both ends of a clip.
            rise, fall = max(rise, 0.004 * (first == 0)), max(fall, 0.004 * (last == len(gain)))
            ringing = any(
                c.deck == deck and c.echo is not None and c.at <= beats[last - 1] <= c.at + c.beats - 0.1
                and _at(c.echo.wet, float(beats[last - 1]) + 0.1) > 0
                for c in plan.clips
            )  # fmt: skip
            made.append(cuts.Piece(
                deck, float(times[first]), float(times[last - 1]) + 0.001, source, tempo.beat, rise, fall,
                chops and beats[last - 1] - beats[first] <= CHOP_BEATS, ringing,
            ))  # fmt: skip
    return made


def voice_cuts(plan: RenderPlan, ctx: TransitionContext, words: dict[str, lyrics.Lyrics],
               name: str) -> list[cuts.Cut]:  # fmt: skip
    """Every voice cut in a plan. name: the move, which may declare that it chops words up."""
    from dj.engine.transitions import REGISTRY

    chops = bool(getattr(REGISTRY.get(name), "chops_words", False))
    pieces = [p for deck, side in _decks(ctx) for p in _pieces(plan, side, deck, chops)]
    tempo = TempoMap(list(plan.tempo))
    first, last = tempo.seconds(plan.start) + cuts.SEAM_S, tempo.seconds(plan.tail_end) - cuts.SEAM_S
    # Before the plan the old song plays, and after it the new one: neither edge is a cut.
    return [c for c in cuts.find(pieces, words, tempo.seconds(plan.tail_end))
            if not (c.song == "a" and c.kind == "start" and c.time < first)
            and not (c.song == "b" and c.kind == "stop" and c.time > last)]  # fmt: skip


def _decks(ctx: TransitionContext) -> tuple[tuple[Deck, Side], ...]:
    return ("a", ctx.out), ("b", ctx.in_)


def _voices(ctx: TransitionContext) -> dict[str, lyrics.Lyrics]:
    """Both voices as the live engine knows them, without the ones it doesn't."""
    known = {d: lines.voice_map(side.track_id, side.analysis, d == "b") for d, side in _decks(ctx)}
    return {deck: words for deck, words in known.items() if words is not None}


def _said(what: str, cut: cuts.Cut) -> str:
    return f"{cut.song} voice cut at {cut.at:.2f}s: {what}"


def _edges(
    sung: _Singing, words: lyrics.Lyrics, plan: RenderPlan, deck: Deck, beat_s: float
) -> list[Problem]:
    """Every place the voice starts, stops or jumps in the middle of a line, unless it is a word being
    repeated.

    No veto since Dec 24 (cuts.py is). A normal move that does this loses points in mixplan.ear."""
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
    made: Rendered, old: np.ndarray, new: np.ndarray, before: bool = True, split: bool = True,
    fold: float = 1.0,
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
        if song == "old" and abs(bpm / made.plan.tempo[0][1] - 1) > limits.JUMP:
            beat /= fold  # the groove changed before the landing, so its bars are the new song's (P10)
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


def bass_overlap_s(a: np.ndarray, b: np.ndarray) -> float:
    """The longest time both decks hold a bass note. Short windows keep a clean handoff from looking like
    two."""
    from scipy.signal import butter, sosfilt

    low = butter(4, 110, fs=SR, output="sos")

    def bass(x: np.ndarray) -> np.ndarray:
        frames = 5 * HOP
        band = sosfilt(low, x[:len(x)//frames*frames], axis=0)
        return np.square(band.reshape(-1, frames * 2)).mean(axis=1)

    left, right = bass(a), bass(b)
    top = max(float(np.percentile(np.maximum(left, right), 95)), 1e-4)
    both = (left > 0.25 * top) & (right > 0.25 * top)
    return max((last - first for first, last in _runs(both, 1)), default=0) * 5 * HOP / SR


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
    rule: str = ""  # which limit in limits.py, for reports


@dataclass(frozen=True)
class Facts:
    """One transition in numbers, the same for a hand-made mix (tests/engine/rules/golden) and a rendered
    plan.
    None is not measured, and never a pass that anyone may rely on."""

    move: str
    peak_db: float | None = None  # sample peak of the finished audio
    loudest_lufs: float | None = None
    over_db: float | None = None  # peak over the songs alone, before the limiter
    land_beats_off: float | None = None  # from a bar line of the new song. None: no new beat enters
    dead_s: float = 0.0
    stretch: float = 0.0
    groove: float = 1.0  # tempo after / before
    bridged: bool = True  # something keeps time through the tempo change
    carry_db: float | None = None  # loudest sound across the landing. None: a part plays right through it
    leaves_apart: float | None = None  # beats between the old voice, bass and melody leaving. None as above
    bare_s: float = 0.0  # neither bass nor voice
    # How awkward its voice cuts are, see cuts.Worst.
    mid_word_s: float = 0.0
    over_gap_db: float = 0.0
    off_grid: float = 0.0
    fragment_s: float | None = None
    fade_s: float | None = None
    spike_db: float | None = None
    hanging_s: float = 0.0
    mid_line: int = 0  # cuts in the middle of a line. Costs points in a normal move, never a veto
    voices_s: float = 0.0
    one_voice: float = 1.0
    basslines_s: float = 0.0
    off_key_s: float = 0.0
    window_beats: float = 0.0
    energy_db: float | None = None
    pair: tuple[str, str] = ("", "")  # both songs, first 8 of their ids, for limits.FASTER


def both_s(one: np.ndarray, other: np.ndarray) -> float:
    """The longest time two voices are on together. Joined up over syllables: two raps leave tiny gaps."""
    both = (one > 0.3) & (other > 0.3)
    busy = np.convolve(both, np.ones(25), "same") > 8
    return max((b - a for flags in (both, busy) for a, b in _runs(flags, 1)), default=0) * STEP


def loudness(audio: np.ndarray) -> np.ndarray:
    """K-weighted power every HOP frames."""
    from pyloudnorm import Meter

    heard = audio.astype(np.float64)
    for stage in Meter(SR)._filters.values():
        heard = np.stack([stage.apply_filter(channel) for channel in heard.T], axis=1)
    return np.asarray(np.square(heard[: len(heard) // HOP * HOP]).sum(axis=1).reshape(-1, HOP).mean(axis=1))


def lufs(power: np.ndarray) -> float:
    return float(-0.691 + 10 * np.log10(max(float(power.mean()), 1e-10))) if len(power) else -100.0


def loudest_lufs(power: np.ndarray, seconds: float = 3.0) -> float:
    size = min(len(power), round(seconds / STEP))
    total = np.cumsum(np.r_[0.0, power])
    return lufs(np.array([(total[size:] - total[:-size]).max() / size])) if size else -100.0


def dead_s(audio: np.ndarray, plain: np.ndarray | None = None) -> float:
    """The longest gap, full band or above 300 Hz. plain: the songs by themselves, whose own stops don't
    count."""
    from scipy.signal import butter, sosfilt

    high = butter(4, 300, "highpass", fs=SR, output="sos")
    longest = 0
    for band in (None, high):
        level, own = (None if x is None else _db(x if band is None else sosfilt(band, x, axis=0))
                      for x in (audio, plain))  # fmt: skip
        assert level is not None
        if len(level) < 10:
            continue
        gone = level < np.percentile(level, 70) + limits.DEAD_DB
        if own is not None:
            gone &= own > np.percentile(level, 70) + limits.DEAD_DB
        longest = max([longest, *(b - a for a, b in _runs(gone, 1))])
    return longest * STEP


def bare_s(audio: np.ndarray, voiced: np.ndarray, plain: np.ndarray | None = None) -> float:
    """The longest time with neither bass nor a voice, where the songs themselves have bass."""
    from scipy.signal import butter, sosfilt

    low = butter(4, 150, "lowpass", fs=SR, output="sos")
    level = _db(sosfilt(low, audio, axis=0))
    size = min(len(level), len(voiced))
    if size < 25:
        return 0.0
    bare = (level[:size] < np.percentile(level, 70) + limits.BARE_DB) & ~voiced[:size]
    if plain is not None:
        own = _db(sosfilt(low, plain, axis=0))[:size]
        bare &= own > np.percentile(own, 70) + limits.BARE_DB
    mostly = np.convolve(bare, np.ones(25) / 25, "same") > 0.8
    return max((b - a for a, b in _runs(mostly, 1)), default=0) * STEP


def _plain(made: Rendered, old: np.ndarray, new: np.ndarray) -> np.ndarray:
    """What would be heard with a bare cut on the landing: each song by itself at the same moments."""
    size, land = len(made.audio), made.land
    if any(at > made.plan.land + 1e-6 for at, _ in made.plan.tempo):  # the song isn't at its own speed there
        where = np.interp(np.arange(land, size), np.arange(len(made.b.position_s)) * 256,
                          made.b.position_s * SR).astype(int)  # fmt: skip
        after = new[np.clip(where, 0, len(new) - 1)]
    else:
        after = slice_padded(new, made.b_to - (size - land), size - land)
    return np.concatenate((slice_padded(old, made.a_from, land), after))


def _heard_span(clip: Clip) -> tuple[float, float] | None:
    """First and last beat a clip can be heard, its echo aside."""
    beats = np.linspace(clip.at, clip.at + clip.beats, max(2, round(clip.beats * 16) + 1))
    on = np.flatnonzero(np.interp(beats, [p[0] for p in clip.gain], [p[1] for p in clip.gain]) > ON)
    return (float(beats[on[0]]), float(beats[on[-1]])) if len(on) else None


def _leaving(plan: RenderPlan) -> float | None:
    """Beats between the old song's voice, bass and melody leaving. None when a part of either song plays
    right
    through the landing."""
    last: dict[str, float] = {}
    for clip in plan.clips:
        span = _heard_span(clip)
        if span is None:
            continue
        if clip.deck == "b":
            if clip.fn is None and span[0] < plan.land - 0.5:
                return None
            continue
        if span[1] > plan.land + 0.12 * plan.tempo[-1][1] / 60:
            return None
        for part in ("vocals", "bass", "other") if clip.source == "mix" else (clip.source,):
            last[part] = max(last.get(part, -np.inf), span[1])
    parts = [end for part, end in last.items() if part != "drums"]
    return max(parts) - min(parts) if len(parts) > 1 else 0.0 if parts else None


def _begins(plan: RenderPlan) -> float:
    """The first beat that isn't the old song by itself, with or without its voice."""
    starts = [plan.land]
    for clip in plan.clips:
        span = _heard_span(clip)
        plain = clip.source != "vocals" and clip.fn is None and not clip.sweeps
        if span and (clip.deck == "b" or not plain):
            starts.append(span[0])
    if abs(plan.tempo[-1][1] / plan.tempo[0][1] - 1) > 1e-3:
        starts.append(plan.tempo[0][0])
    return min(starts)


def _stretch(plan: RenderPlan, ctx: TransitionContext) -> float:
    tempo, worst = TempoMap(list(plan.tempo)), 0.0
    for clip in plan.clips:
        span = _heard_span(clip)
        if clip.fn is not None or not clip.follow or span is None:
            continue
        side = ctx.out if clip.deck == "a" else ctx.in_
        for beat in np.linspace(span[0] + 1e-3, span[1] - 1e-3, 9):
            worst = max(worst, abs(tempo.bpm(float(beat)) * side.fold / side.bpm - 1))
    return worst


def _struck(plan: RenderPlan, tempo: TempoMap, at: float) -> bool:
    """Whether a kick or clap of the move's own drum track lands within 5 ms of this moment. Hats don't count:
    there is one on every sixteenth, which would excuse every cut on the grid."""
    for clip in plan.clips:
        if not isinstance(clip.fn, Groove):
            continue
        steps = 8 if clip.fn.double else 4
        i = round((tempo.beat(at) - clip.at) * steps)
        if not 0 <= i < clip.beats * steps or i % 16 not in {*KICKS[clip.fn.kind], *CLAPS[clip.fn.kind]}:
            continue
        beat = clip.at + i / steps
        gain = np.interp(beat, [p[0] for p in clip.gain], [p[1] for p in clip.gain]) if clip.gain else 1.0
        if gain > 0.1 and abs(tempo.seconds(beat) - at) <= 0.005:
            return True
    return False


def facts(made: Rendered, ctx: TransitionContext, old: np.ndarray, new: np.ndarray, outgoing: np.ndarray,
          name: str, sung: dict[str, _Singing] | None = None,
          words: dict[str, lyrics.Lyrics] | None = None) -> Facts:  # fmt: skip
    """Measure a rendered transition, for judge() and mixplan.ear.ear_score().

    outgoing: the old song's share of the audio. sung, words: both voices, looked up when they
    aren't given."""
    from dj.engine.dsp import Limiter

    if words is None:
        words = _voices(ctx)
    if sung is None:
        sung = {d: _look(made.plan, side, d, words[d]) for d, side in _decks(ctx) if d in words}

    plan, tempo = made.plan, made.tempo
    plain = _plain(made, old, new)
    power = loudness(Limiter().run(made.audio))
    alone = max(1.0, float(np.abs(plain).max(initial=0.0)))
    levels = [one.level for one in (sung or {}).values()]
    voiced = np.zeros(len(made.audio) // HOP, bool)
    for level in levels:
        size = min(len(level), len(voiced))
        voiced[:size] |= level[:size] > 0.3
    total = int(voiced.sum())
    shared = int(((levels[0] > 0.3) & (levels[1] > 0.3)).sum()) if len(levels) == 2 else 0

    # Where the new song's bar is when it drops (as mixplan/checks.py finds it).
    drop_s = made.b_to / SR - (plan.tail_end - plan.peak) * 60 / ctx.in_bpm
    grid = ctx.in_.grid
    into = grid.bar_position(grid.beat_at(drop_s))

    begins, two_bars = _begins(plan), 2 * BAR
    begin = made.a_from + round((tempo.seconds(begins) - tempo.seconds(plan.start)) * SR)
    size = round(two_bars * 60 / ctx.out.bpm * SR)
    before = loudness(old[max(0, begin - size) : max(0, begin)])
    after = loudness(np.concatenate((made.audio[made.land :], new[made.b_to : made.b_to + size]))[
        : round(two_bars * 60 / ctx.in_bpm * SR)])  # fmt: skip
    carry = carry_db(made, outgoing)
    found = voice_cuts(plan, ctx, words, name)
    zero = tempo.seconds(plan.start)
    # A drum hit on the cut is as sharp as a click, so neither what a song does there by itself counts nor a
    # kick or clap the move adds right there: gear_shift's clap measured 3.4 dB with the voice taken out.
    songs = [slice_padded(old, made.a_from, len(made.audio)),
             slice_padded(new, made.b_to - len(made.audio), len(made.audio))]  # fmt: skip
    spikes = []
    for cut in found:
        if _struck(plan, tempo, cut.time):
            continue
        here = [cuts.spike_db(x, round((cut.time - zero) * SR), SR) for x in (made.audio, *songs)]
        if here[0] is not None and all(own is None or own < here[0] - 1 for own in here[1:]):
            spikes.append(here[0])
    awkward = cuts.worst(found)
    mid_line = sum(len(_edges(sung[deck], words[deck], plan, deck, 60 / side.bpm))
                   for deck, side in _decks(ctx) if deck in sung and deck in words)  # fmt: skip
    return Facts(
        move=name,
        over_db=round(20 * float(np.log10(max(float(np.abs(made.audio).max(initial=0.0)), 1e-6) / alone)), 1),
        loudest_lufs=round(loudest_lufs(power), 1), land_beats_off=round(min(into, BAR - into), 2),
        dead_s=dead_s(made.audio, plain), stretch=round(_stretch(plan, ctx), 4),
        groove=round(plan.tempo[-1][1] / plan.tempo[0][1], 3), bridged=carry >= limits.CARRY_DB,
        carry_db=round(carry, 1),
        leaves_apart=_leaving(plan), bare_s=bare_s(made.audio, voiced, plain) if len(levels) == 2 else 0.0,
        mid_word_s=awkward.mid_word_s, over_gap_db=awkward.over_gap_db, off_grid=awkward.off_grid,
        fragment_s=awkward.fragment_s, fade_s=awkward.fade_s, hanging_s=awkward.hanging_s,
        spike_db=max(spikes, default=None), mid_line=mid_line,
        voices_s=both_s(*levels) if len(levels) == 2 else 0.0,
        one_voice=1 - shared / max(1, total), basslines_s=bass_overlap_s(outgoing, made.audio - outgoing),
        # In the new song's own beats, as in the golden set: a folded plan counts twice or half as many.
        window_beats=round((plan.land - begins) * ctx.in_.fold, 2),
        energy_db=round(lufs(after) - lufs(before), 1) if len(before) and len(after) else None,
        pair=(ctx.out.track_id[:8], ctx.in_.track_id[:8]),
    )


def allowance(f: Facts) -> limits.Allowance | None:
    """What this mix may do beyond the soft rules: its kind of move, in a short window, landing on the beat,
    with
    one voice in front and the energy held. None when any of that is missing."""
    may = limits.HYPE.get(f.move)
    if (may is None or f.window_beats > may.window + 0.05 or (f.land_beats_off or 0) > limits.OFF_BAR
            or f.one_voice < limits.ONE_VOICE or (f.energy_db is not None and f.energy_db < limits.HOLDS_DB)):
        return None
    return replace(may, faster=limits.FASTER.get((f.move, *f.pair), may.faster))


def judge(f: Facts) -> list[Fault]:
    """Both tiers. Empty is a pass."""
    found: list[Fault] = []

    def bad(rule: str, wrong: bool, what: str, weight: float) -> None:
        if wrong:
            found.append(Fault(what, weight, rule=rule))

    # Tier 1. Nothing here looks at the allowance.
    bad("clipping", f.peak_db is not None and f.peak_db > limits.CEILING_DB + 0.01,
        f"peaks at {f.peak_db} dB", 20)
    bad("clipping", f.over_db is not None and f.over_db > limits.OVER_DB,
        f"peaks {f.over_db} dB over the songs themselves", 5)
    bad("loudness", f.loudest_lufs is not None and f.loudest_lufs > limits.LOUDEST_LUFS + 0.05,
        f"{f.loudest_lufs} LUFS at its loudest", 5)
    bad("landing", f.land_beats_off is not None and f.land_beats_off > limits.OFF_BAR,
        f"lands {f.land_beats_off} beats from a bar line", 20)
    bad("dead gap", f.dead_s > limits.DEAD_S, f"{f.dead_s:.2f}s of silence", 2 * f.dead_s + 1)
    bad("stretch", f.stretch > limits.STRETCH + 0.0005, f"stretched {100 * f.stretch:.0f}%", 10)
    bad("tempo jump", abs(f.groove - 1) > limits.JUMP and not f.bridged,
        f"the tempo jumps {100 * (f.groove - 1):+.0f}% with nothing keeping time through it", 10)
    if f.carry_db is not None:
        bad("nothing carries", f.carry_db < limits.CARRY_DB, "nothing carries across the change", 5)
        bad("leaves at once", f.leaves_apart is not None and f.leaves_apart < limits.APART_BEATS
            and limits.CARRY_DB <= f.carry_db <= limits.ECHO_DB,
            f"the whole old song stops at once under a {f.carry_db:.0f} dB echo", 5)
    bad("no bass, no voice", f.bare_s > limits.BARE_S + 0.005,
        f"no bass and no voice for {f.bare_s:.1f}s", f.bare_s)
    for rule, what in cuts.awkward(cuts.Worst(f.mid_word_s, f.over_gap_db, f.off_grid, f.fragment_s, f.fade_s,
                                              f.hanging_s, f.spike_db)):  # fmt: skip
        bad(rule, True, f"voice cut: {what}", 20)

    # Tier 2.
    may = allowance(f) or limits.Allowance(window=0.0)
    bad("two voices", f.voices_s > may.voices_s + 0.005, "both voices at once", 20)
    bad("two basslines", f.basslines_s > may.basslines_s + 0.005, "two basslines", 10)
    bad("key", f.off_key_s > may.off_key_s + 0.05,
        f"a voice over music it doesn't fit for {f.off_key_s:.1f}s", 5)
    # A kind no sample covers keeps today's rule, which is the planner's: it picks the tempo, not this gate.
    bad("tempo range", f.move in limits.HYPE and f.bridged
        and not may.slower - 0.0005 <= f.groove <= may.faster + 0.0005,
        f"the groove moves {100 * (f.groove - 1):+.0f}%", 5)
    return found


def veto(made: Rendered, ctx: TransitionContext, old: np.ndarray, new: np.ndarray,
         outgoing: np.ndarray, name: str) -> Fault | None:  # fmt: skip
    """The live gate uses the same samples as the monitor. The worst fault comes first."""
    if not np.isfinite(made.audio).all():
        return Fault("invalid samples", np.inf)
    words = _voices(ctx)
    for rule, what, cut in cuts.faults(voice_cuts(made.plan, ctx, words, name)):
        return Fault(_said(what, cut), 20, rule=rule)
    sung: dict[str, _Singing] = {
        deck: _look(made.plan, side, deck, words[deck]) for deck, side in _decks(ctx) if deck in words
    }
    # Off key isn't looked at here: a move picks its spot by key, and check() measures it.
    measured = facts(made, ctx, old, new, outgoing, name, sung, words)
    faults = sorted(judge(measured), key=lambda fault: -fault.weight)
    for fault in faults:
        if fault.rule in ("two voices", "two basslines", "nothing carries"):
            return replace(fault, weight=faults[0].weight, carry=int(fault.rule == "nothing carries"))
    # A dip or hole is named first: that fault knows which song it is in and what would fill it.
    dip = _dip(made, ctx, old, new, name)
    if dip and faults:
        return replace(dip, weight=max(dip.weight, faults[0].weight))
    return dip or (faults[0] if faults else None)


def _dip(made: Rendered, ctx: TransitionContext, old: np.ndarray, new: np.ndarray, name: str) -> Fault | None:
    """Where the mix sinks, stops or loses a part that the songs themselves have."""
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
    if gone := losses(made, old, new, name not in OPEN, bool(ctx.out.stems), ctx.in_.fold):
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


def check(plan: RenderPlan, ctx: TransitionContext, heard: Layers, name: str = "") -> list[Problem]:
    """Everything wrong with a mix, in order. Empty is a pass. name: the move, for what its kind may do."""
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
    read: dict[str, lyrics.Lyrics] = {}
    for deck, side in _decks(ctx):
        words = (lines.sure if deck == "b" else lines.heard)(lyrics.load(side.track_id), side.analysis)
        if words is None:
            what = f"can't check the {deck} voice: song {side.track_id} has no lyrics"
            found.append(Problem(1, plan.start, what))
            continue
        sung[deck] = _look(plan, side, deck, words)
        read[deck] = words
        found += [p for c in plan.clips if c.deck == deck for p in _silent(c, side, words, tempo)]

    for _, what, cut in cuts.faults(voice_cuts(plan, ctx, read, name)):
        found.append(Problem(1, tempo.beat(cut.time), _said(what, cut)))
    may = None
    if heard.originals:
        may = allowance(facts(heard.both, ctx, *heard.originals, heard.a, name, sung, read))
    off_key = _off_key(plan, ctx, sung, beat)
    found += [p for p in off_key if not (may and p.seconds and p.seconds <= may.off_key_s + 0.05)]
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

    if bass_overlap_s(heard.a, heard.b) > (may.basslines_s if may else limits.BASSLINES_S) + 0.005:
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
            found.append(Problem(PITCH, beat(over[0]), what, len(over) * STEP))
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
