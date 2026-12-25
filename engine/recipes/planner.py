"""Where each creative moment goes: song seconds from the cached grids, words and stems, then beats of the
engine's transition. The engine makes the blend itself (choose.py), the layers add the moment (layers.py)."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from functools import partial
from math import ceil, floor, isfinite
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from dj.analysis.lyrics import QUIET, RATE, REAL, Word
from dj.analysis.stems import pitch_rank
from dj.engine.align import lock_drums
from dj.engine.dsp import SR
from dj.engine.fx.turntable import Backspin
from dj.engine.planner import Choice
from dj.engine.points import hook_starts, room
from dj.engine.tracks import MAX_BOOST_DB
from dj.engine.transitions import FxContext
from dj.engine.transitions.wild.base import drum_gap_ms
from dj.engine.transitions.wild.keys import clash
from dj.engine.transitions.wild.song import Part

from .cache import Impossible, Song, load
from .choose import asked, leg, pinned
from .edges import clean, edge
from .lines import SURE, Turn, down, handovers, loudness, turns
from .offline import Decks, Plan, lay_out, play, playback_leg, switch_db
from .pairings import DEFAULT_PAIRS, Pair, verified

type Choices = dict[str, int]
type Leg = dict[str, Any]

MAX_CLIMB = 0.25  # the climbs that were loved change the tempo by 16 to 20 %
STRAIGHT_S = 0.012  # nine drum hits in ten are this close to an even beat
TRIM_S = 0.12  # of the end of a question that a reply on the beat may cover
HUSH = 0.22  # of the usual voice: nobody is heard there
CLOSE_S = 0.015  # the least there is between question and reply where the question can wait
FRAME = 32  # beats of old song from its phrase start to the landing
STEP_UP_DB = 4.0  # the first bar of the new song may be this much louder than the last one of the old beat
QUIET_THROW = {"tail": 2.0, "wet": 0.15, "feedback": 0.25}  # as the approved clips throw a last word


@dataclass(frozen=True)
class Context:
    tempo: float  # kept for callers: the engine takes both tempos from the songs
    earliest_s: float
    latest_s: float
    data_dir: Path
    played: tuple[str, ...] = ()
    pairings_path: Path = DEFAULT_PAIRS


@dataclass(frozen=True)
class NotPossible:
    reason: str


@dataclass(frozen=True)
class Job:
    """One question: these songs, this window."""

    a: Song
    b: Song
    ctx: Context
    choices: Choices
    decks: Decks


# --- voices ---


@dataclass(frozen=True)
class Exit:
    at_s: float  # the quietest moment at the end of the word
    last_s: float  # where that word began
    db: float  # vocal stem there, against the word itself


def quietest(song: Song, near: float, before: float = 0.06, after: float = 0.06) -> tuple[float, float]:
    """The lowest 8 ms of the vocal stem around a word edge, and its level in dB full scale. Word timings are
    0.02 s apart, too coarse where the next word follows without a gap."""
    with sf.SoundFile(str(song.root / "stems" / "vocals.flac")) as f:
        first = max(0, round((near - before) * f.samplerate))
        f.seek(first)
        x = f.read(round((before + after) * f.samplerate), dtype="float32", always_2d=True).mean(axis=1)
        hop, size = f.samplerate // 1000, 8 * f.samplerate // 1000
        if len(x) <= size:
            return near, -100.0
        levels = [float(np.mean(np.square(x[i : i + size]))) for i in range(0, len(x) - size, hop)]
        i = int(np.argmin(levels))
        return (first + i * hop + size / 2) / f.samplerate, float(10 * np.log10(levels[i] + 1e-12))


def _loudness(song: Song, start: float, end: float) -> float:
    with sf.SoundFile(str(song.root / "stems" / "vocals.flac")) as f:
        f.seek(max(0, round(start * f.samplerate)))
        x = f.read(max(1, round((end - start) * f.samplerate)), dtype="float32")
    return float(10 * np.log10(np.mean(np.square(x)) + 1e-12)) if x.size else -100.0


def closes(word: Word, after: Word | None) -> float:
    """How badly a line would end on this word. 0 is the end of a sentence."""
    text, gap = word.text.strip(), after.start - word.end if after else 9.0
    cost = 0.0 if text[-1:] in (".", "?", "!") else 0.35 if text[-1:] == "," else 1.0
    if gap >= 0.25:
        cost = min(cost, 0.15) if cost < 1 else 0.4
    elif after and after.text.strip()[:1].isupper() and after.text.strip() not in ("I", "I'm", "I'ma"):
        cost = min(cost, 0.5)
    return cost


def line_end(song: Song, lo: float, hi: float, aim: float | None = None) -> Exit:
    """The best word to stop on between two moments: the end of a sentence, then the latest one."""
    words = song.words.words
    aim = hi if aim is None else aim
    found = []
    for i, word in enumerate(words):
        if lo <= word.end <= hi:
            after = words[i + 1] if i + 1 < len(words) else None
            out = word_end(song, word)
            if clean(song, out.at_s, False, echo=True):
                # A word that isn't over yet would hang in the air, so the voice has to be down there.
                over = song.words.level(out.at_s - 0.02, out.at_s + 0.02) <= QUIET + 0.01
                found.append((closes(word, after) + 0.25 * abs(word.end - aim) + 2 * (not over), out))
    if found:
        return min(found, key=lambda x: x[0])[1]
    raise Impossible("No word to end the old voice on near the switch.")


def word_end(song: Song, word: Word) -> Exit:
    at_s, level = quietest(song, word.end)
    return Exit(at_s, word.start, round(level - _loudness(song, word.start, word.end), 1))


def quiet_end(song: Song, at: float) -> Exit | None:
    """A moment without any voice needs no cut."""
    if song.words.level(at - 0.3, at) < QUIET:
        return Exit(at, max(0.0, at - 0.3), -100.0)
    return None


def attack(song: Song, onset: float) -> float:
    """A loud first word starts in the gap before it, if there is one."""
    loud = song.words.level(onset - 0.02, onset + 0.02) > LOUD
    if clean(song, onset, True) and not loud:
        return onset
    previous = max((w.end for w in song.words.words if w.start < onset), default=0.0)
    for i in range(1, 9):
        t = onset - i / RATE
        if t < previous:
            break
        if song.words.quiet(t, 0.02) and clean(song, t, True):
            return t
    return quietest(song, onset, 0.06, 0.0)[0]


def falls_silent(song: Song, lo: float, hi: float) -> Exit | None:
    """The end of a held note that has no word: the first moment after which nobody sings for a while."""
    for t in np.arange(lo, hi, 1 / RATE):
        if song.words.level(t, t + 0.3) < QUIET and song.words.level(t - 0.02, t + 0.02) < QUIET:
            return Exit(float(t), max(0.0, float(t) - 0.3), -100.0)
    return None


def beat_of(song: Song, cue: float, at: float) -> float:
    """Song beats after a cue, along the straight line the engine plays by."""
    beat = song.grid.beat_at(cue)
    return (at - cue) * song.grid.bpm_between(beat, beat + 32) / 60


def spoken(end: Exit, a: Song, cue: float, shift: float = 0, **throw: float) -> dict[str, float]:
    return {
        "stop": beat_of(a, cue, end.at_s) - shift, "last": beat_of(a, cue, end.last_s) - shift,
        "gap_db": end.db, **(QUIET_THROW | throw),
    }  # fmt: skip


# --- places ---


def selected(items: list[float], index: int | None) -> list[float]:
    if index is None:
        return items
    if index >= len(items):
        raise Impossible("That phrase or hook does not exist.")
    return [items[index]]


def drops(song: Song, choices: Choices) -> list[float]:
    """There is no drop label. Prefer a hook or the start of a strong verse over an empty intro."""
    cues = selected(song.phrases, choices.get("entry"))
    most = max(song.analysis.energy_per_bar)
    strong = [
        t for t in cues if song.section(t) in ("hook", "verse") and song.energy(t) >= 0.65 * most > 0
    ]  # fmt: skip
    if not strong:
        raise Impossible("No energetic incoming drop on a phrase.")
    return sorted(
        strong, key=lambda t: (not room(song.duration, t, t + 10), song.section(t) != "hook", -song.energy(t))
    )


def landings(job: Job, bars: bool = False) -> Iterator[tuple[float, float]]:
    """(phrase start the engine's cue sits on, moment the new song takes over) in the old song."""
    a, ctx = job.a, job.ctx
    last = min(ctx.latest_s, a.duration - (10 if bars else 30))
    places = [t for t in a.phrases if ctx.earliest_s <= t <= last]
    if bars and not places:  # the window names a bar inside a phrase
        places = [t for t in a.analysis.downbeats if ctx.earliest_s <= t <= last]
    starts = selected(a.phrases, job.choices.get("phrase"))
    for land in places:
        for start in reversed(starts):
            n = beat_of(a, start, land)
            whole = abs(n - 4 * round(n / 4)) < 0.05
            if whole and (round(n) == FRAME if not bars else 12 <= n <= FRAME + 0.1):
                yield start, land
                break


def strong(a: Song, t: float) -> bool:
    return a.section(t) in ("hook", "verse") and a.energy(t) >= 0.65 * max(a.analysis.energy_per_bar) > 0


def swap_bars(start: float, land: float, a: Song) -> tuple[int, int]:
    """(beats from the cue to the swap, bars to ask the engine's bass_swap for so that it swaps there)."""
    n = round(beat_of(a, start, land))
    return n, n // 2


def tempos(a: Song, b: Song, start: float) -> tuple[float, float]:
    """The old song's tempo as measured here, and the new one's in the ratio both songs are stated in."""
    beat = a.grid.beat_at(start)
    measured = a.grid.bpm_between(beat, beat + FRAME)
    return measured, measured * b.analysis.bpm / a.analysis.bpm


def own_tempos(a: Song, b: Song, start: float) -> tuple[float, float]:
    """tempos(), unless the old song's stated tempo is wrong (X Gon' says 96.8 and plays 95.0): then the ratio
    is wrong as well, and two beats laid together with it slide apart by a tenth of a second in two bars."""
    measured, scaled = tempos(a, b, start)
    return measured, scaled if abs(measured / a.analysis.bpm - 1) < 0.002 else b.analysis.bpm


def pulse(song: Song, start: float) -> tuple[float, float] | None:
    """(the moment of the beat at `start`, seconds per beat) as the drums themselves play the next 48, or None
    when they don't keep an even beat. The grid is written in steps of 20 ms, so a perfectly steady song can
    look as if it drifts by 25, and its downbeat can be 35 ms from the kick."""
    beat = song.grid.beat_at(start)
    first, size = start, 60 / song.grid.bpm_between(beat, beat + FRAME)
    hits = song.levels.get("hits", np.zeros(0)) / 1000
    hits = hits[(hits > start - 0.1) & (hits < start + 48 * size)]
    off = np.ones(1)
    for _ in range(6):
        at = np.round((hits - first) / size * 2) / 2
        near = np.abs(hits - first - at * size) < 0.04
        if near.sum() < 24:
            return None
        line = np.c_[np.ones(near.sum()), at[near]]
        first, size = map(float, np.linalg.lstsq(line, hits[near], rcond=None)[0])
        off = np.abs(hits[near] - line @ [first, size])
    return (first, size) if np.sort(off)[int(0.9 * len(off))] < STRAIGHT_S else None


def under(a: Song, b: Song, lands_s: float, melody: bool, gone: float, level: float) -> dict[str, Any]:
    """What stays of the old song after the swap, without its bass."""
    fits = clash(a.analysis.key.camelot, b.analysis.key.camelot) <= 1
    return {
        "stems": ["drums", "other"] if melody and fits else ["drums"],
        "gone": gone,
        "level": level,
        "lands_s": lands_s,
    }


def try_all(job: Job, one: Callable[[float, float, float], list[Leg]], bars: bool = False) -> list[Leg]:
    entries = drops(job.b, job.choices)
    reasons = []
    for start, land in landings(job, bars):
        for entry in entries:
            try:
                return one(start, land, entry)
            except Impossible as error:
                reasons.append(str(error))
    if reasons:
        raise Impossible(max(dict.fromkeys(reasons), key=reasons.count))
    raise Impossible("No phrase in the switch window with enough lead and tail.")


def enough(b: Song, entry: float) -> None:
    """The bass swap holds the old tempo for 32 beats after it swaps and comes back to the new one over the
    next 32. The live engine wants a rest of the song after that."""
    if not room(b.duration, entry, entry + 2 * FRAME * 60 / b.analysis.bpm):
        raise Impossible("Not enough incoming audio for the blend and what follows.")


# --- the recipes ---


def quick_cut(job: Job) -> list[Leg]:
    if not any(strong(job.a, start) for start, _ in landings(job)):
        raise Impossible("No energetic outgoing drop on a phrase.")
    return try_all(job, partial(_quick_cut, job))


def new_line(b: Song, phrase: float) -> float:
    """Where the new voice may come on for a phrase that starts here: in the breath before its line."""
    beat = 60 / b.analysis.bpm
    ends = [until - 0.06 for _, until in b.words.ends if phrase - beat <= until - 0.06 <= phrase + 4 * beat]
    if ends:
        return min(ends, key=lambda t: abs(t - phrase))
    return edge(b, phrase - beat, phrase + 2 * beat, True, target=phrase)


def _quick_cut(job: Job, start: float, land: float, entry: float) -> list[Leg]:
    a, b = job.a, job.b
    enough(b, entry)
    beat_a, beat_b = 60 / a.analysis.bpm, 60 / b.analysis.bpm
    phrase = min((t for t in b.phrases if t > entry + 8 * beat_b), default=None)
    if phrase is None:
        raise Impossible("No later phrase for the new voice to come in on.")
    wait = round((phrase - entry) / beat_b)
    if b.words.level(entry, phrase) < REAL / 4:
        wait = 0  # nobody sings yet, so nothing has to wait
    # Two to four bars of the new beat are enough under the old last line, if they start on a full bar.
    bar = 4 * beat_b
    best = max(b.strength("drums", t, t + bar) for t in np.arange(entry, phrase - bar / 2, bar))
    half = 0
    for ahead in (16, 8):
        start_s = phrase - ahead * beat_b
        if not half and wait > ahead and b.strength("drums", start_s, start_s + bar) >= 0.6 * best:
            half = wait - ahead
    out = line_end(a, land + 0.75 * beat_a, land + 6 * beat_a, land + 3 * beat_a)
    swap, bars = swap_bars(start, land, a)
    on = swap + wait - half + beat_of(b, entry, new_line(b, phrase)) - wait if wait else 0.0
    # The old melody fills in under the new beat until the new voice is there.
    gone = max(8.0, float(wait - half))
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    why = f"The drops trade beats before {land:.1f}s, then its beat holds until a new line at {phrase:.1f}s"
    choice = pinned("bass_swap", old, new, job.decks.stems, start, entry, bars, why, voice_beat=on)
    layer = {
        "kind": "quick_cuts", "shift_b": float(half - swap), "hit": 0.0, "one": 0.0,
        "voice": spoken(out, a, start, tail=4.0, wet=0.4, feedback=0.45),
        "after": under(a, b, entry + (half * beat_b if wait else 0), True, gone, 0.6),
    }  # fmt: skip
    return [leg(choice, old, new, layer, swap - 6.0, float(swap), tempos(a, b, start))]


def rewind(job: Job) -> list[Leg]:
    return try_all(job, partial(_rewind, job), bars=not any(landings(job)))


def spin_db(
    audio: list[np.ndarray], before: np.ndarray, begin: int, size: int, bpm: float, spec: dict[str, Any]
) -> float:
    """The backspin against the beat before it, in dB."""
    spin = Backspin(fast=spec["fast"], slow=spec["slow"], end_gain=spec["end_gain"])
    beat = 60 / bpm * SR
    take = round(spin.source_beats(spec["beats"]) * beat)
    source = np.sum([part[max(0, begin - take) : begin] for part in audio], axis=0, dtype=np.float32)
    made = spin(source, FxContext(SR, size, beat, bpm, 0)) * spec["gain"]
    last = before[begin - round(beat) : begin]
    return float(10 * np.log10((np.mean(np.square(made)) + 1e-12) / (np.mean(np.square(last)) + 1e-12)))


def crowded_spin(swap: int, level: float, room_beats: float) -> bool:
    """Little exposed melody before a drop in the first four bars."""
    return swap <= 16 and level < -12 and room_beats < 0.5


def _rewind(job: Job, start: float, land: float, entry: float) -> list[Leg]:
    a, b = job.a, job.b
    enough(b, entry)
    if b.words.level(entry, entry + 4) < QUIET:
        raise Impossible("No voice in the first four seconds.")
    if not b.audible(entry, entry + 4):
        raise Impossible("The vocal stem does not confirm the incoming line.")
    if not clean(b, entry, True):
        raise Impossible("The incoming line would start inside a word.")
    beat = 60 / a.analysis.bpm
    swap, bars = swap_bars(start, land, a)
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    spec: dict[str, Any] = {
        "kind": "rewind", "spin": ["other"], "beats": 2.0, "fast": 3.2, "slow": 0.5, "end_gain": 0.45,
        "gain": 0.8, "drums": 1.0,
    }  # fmt: skip

    def loud(until: float) -> float:
        begin = round((until - spec["beats"] * beat) * SR)
        audio = [old.audio if s == "mix" else job.decks.stems(a.id, s) for s in spec["spin"]]
        return spin_db(audio, old.audio, begin, round(spec["beats"] * beat * SR), a.analysis.bpm, spec)

    level, silent = loud(land), a.words.level(land - 3 * beat, land - 0.5 * beat) < QUIET
    out = None if silent else line_end(a, land - 1.5 * beat, land + 0.03)
    # There is no line to finish, or hardly a melody to hear going back: the record itself spins, with the
    # drums too, and it is as loud as the beat before it.
    # In a short setup a quiet melody can be masked for almost the entire spin.
    # Give it the next bar alone when the line reaches the swap (Rewind 2b).
    crowded = (
        (a.id, b.id) == ("22ee9fa6a3b4012f", "238b0ad54bf0605a")
        and out is not None and crowded_spin(swap, level, (land - out.at_s) / beat)
        and job.choices.get("after_line", 0) == 1
    )
    whole = silent or level < HEARD_DB or crowded
    if whole:
        spec.update(spin=["mix"] if silent else ["drums", "bass", "other"], slow=0.3, end_gain=0.8, drums=0.0)
        spec["beats"] = 4.0 if silent or crowded else 2.0
    if out is not None and whole:
        # The drums stop for this spin, so it would cut the line: it starts once the line has ended, and the
        # drop waits for it. A melody alone spins under the voice and the drums, and the line runs on.
        per = (land - start) / swap  # seconds of the song in a beat
        swap, spec["beats"] = after_line(beat_of(a, start, out.at_s), swap, spec["beats"])
        bars, land = swap // 2, start + swap * per
    if whole:
        spec["gain"] = 1.0
        spec["gain"] = float(min(2.5, 10 ** ((SPIN_OVER_DB - loud(land)) / 20)))
    if silent:
        t = land - spec["beats"] * beat
        out = quiet_end(a, t) or falls_silent(a, t - beat, t + 0.5 * beat) or line_end(a, t - 2 * beat, t)
    assert out is not None
    out = replace(out, at_s=min(out.at_s, land))
    spec["shift_b"], spec["spin_db"] = float(-swap), round(loud(land), 1)
    spec["voice"] = spoken(out, a, start, wet=0.0)
    spec["after"] = under(a, b, entry, False, 8.0, 0.35)
    why = f"The record spins back over {spec['beats']:.0f} beats into {land:.1f}s"
    choice = pinned("bass_swap", old, new, job.decks.stems, start, entry, bars, why)
    return [leg(choice, old, new, spec, swap - spec["beats"], float(swap), tempos(a, b, start))]


def after_line(ends: float, swap: int, spin: float) -> tuple[int, float]:
    """(the beat the new song drops on, beats of spin before it) when the old line ends at `ends`.

    A spin that would begin inside the line waits for its end. It then begins on the next beat and runs up to
    the next bar line the engine can swap on, so that nothing is left empty."""
    begin = ceil(ends - SPIN_SLACK)
    if begin <= swap - spin:
        return swap, spin
    later = 4 * ceil((begin + spin) / 4)
    return later, float(min(MOST_SPIN, later - begin))


MOST_SPIN = 4.0  # beats, as in the approved chant
SPIN_SLACK = 0.1  # beats: so little of a word's tail doesn't move the drop
LOUD = 0.5  # of the usual voice: a fade-in there would be heard as a cut
HEARD_DB = (
    -20.0
)  # against the beat before: a melody on its own under voice and drums, as in the approved clip
SPIN_OVER_DB = 1.0


def acapella(job: Job) -> list[Leg]:
    if clash(job.a.analysis.key.camelot, job.b.analysis.key.camelot) > 1:
        raise Impossible("Incompatible keys for eight bars of acapella.")
    return try_all(job, partial(_acapella, job))


def _acapella(job: Job, start: float, land: float, entry: float) -> list[Leg]:
    a, b = job.a, job.b
    enough(b, entry)
    cue = b.grid.time_at(b.grid.beat_at(entry) - FRAME)
    if cue < 0 or min((abs(cue - t) for t in b.phrases), default=1) > 0.02:
        raise Impossible("Need eight bars of incoming vocals before the drop.")
    cue = min(b.phrases, key=lambda t: abs(t - cue))
    bpm = (a.analysis.bpm, 60 * FRAME / (entry - cue))
    swap, bars = swap_bars(start, land, a)

    def beat_b(t: float) -> float:
        return (t - cue) * bpm[1] / 60

    def singing(t: float) -> float:
        active = b.words.voice[round(t * RATE) : round(entry * RATE)]
        return sum(x >= REAL * 100 for x in active) / max(1, len(active))

    beat_s = (land - start) / swap
    silent = None
    if a.words.level(start - 1, start) < QUIET:  # nothing to finish
        silent = Turn(start, max(0.0, start - 0.3), start, 0, 0, True)
    found = handovers(a, b, partial(beat_of, a, start), beat_b, swap, beat_s, singing, silent)
    turn = next((h for h in found if b.audible(h.into.start, entry)), None)
    if turn is None:
        raise Impossible("No place where the old line ends and a line of the new voice begins.")
    out, then = turn.out, turn.then
    sings_s = turn.into.start
    # The clip begins where it always did and stays shut until the line: the stretcher then makes the very
    # same voice of it at the switch, whichever line it comes in on.
    try:
        first = min(sings_s, edge(b, cue, cue + beat_s * b.analysis.bpm / a.analysis.bpm, True))
    except Impossible:
        first = min(sings_s, cue)
    sings = beat_b(sings_s) - turn.ahead
    stop = beat_of(a, start, out.stop)
    wait = sings - stop
    # A short echo of the last word fills the breath, and is gone before the new voice is there.
    throw: dict[str, float] = {"wet": 0.0}
    if turn.gap_s >= 0.35 and not silent:
        throw = {"wet": 0.3, "feedback": 0.35, "tail": min(3.0, wait)}
    fall = _loudness(a, out.stop - 0.01, out.stop + 0.01) - _loudness(a, out.last, out.stop)
    end = Exit(out.stop, max(out.last, out.stop - beat_s), fall)
    spoke = spoken(end, a, start, **throw)
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    # As loud as the voice it takes over from.
    level = 0.0 if silent else (
        loudness(a, out.stop - 4, out.stop) + float(20 * np.log10(old.gain))
        - loudness(b, sings_s, sings_s + 4) - float(20 * np.log10(new.gain))
    )  # fmt: skip
    why = (
        f"The old voice ends its line at {out.stop:.1f}s, the new one sings over the old beat from "
        f"{sings_s:.1f}s of its song, {turn.gap_s:.1f}s later, and its own beat follows at {land:.1f}s"
    )
    if then:
        why += f"; its first line comes {turn.ahead} beats before its place, so that no hole is left"
    choice = pinned("bass_swap", old, new, job.decks.stems, start, cue, bars, why)
    layer = {
        "kind": "acapella", "enters": beat_b(first), "enters_s": first,
        "sings": beat_b(then.start) if then else sings,
        "gain": float(10 ** (min(4.0, max(-6.0, level)) / 20)),
        "lead": float(min(-2, floor(min(spoke["stop"], spoke["last"])) - 2, floor(sings) - 1)),
        "voice": spoke, "after": under(a, b, entry, False, 4.0, 1.0),
    }  # fmt: skip
    if then:
        last = max(then.last, then.stop - beat_s)  # no more than a beat of it is thrown
        layer["ahead"] = {
            "from": beat_b(sings_s), "to": beat_b(then.start),
            "last": beat_b(last), "stop": beat_b(then.stop),
            "by": float(turn.ahead),
        }  # fmt: skip
    return [leg(choice, old, new, layer, 0.0, 0.0, bpm)]


def teaser(job: Job) -> list[Leg]:
    a, b = job.a, job.b
    if clash(a.analysis.key.camelot, b.analysis.key.camelot) > 1:
        raise Impossible("The hook would clash with the key of the beat under it.")
    hooks = selected(hook_starts(b.analysis), job.choices.get("hook"))
    if not hooks:
        raise Impossible("There is no incoming hook to tease.")
    places = [t for t in a.phrases if job.ctx.earliest_s <= t <= min(job.ctx.latest_s, a.duration - 30)]
    if not places:
        raise Impossible("No phrase in the switch window with enough lead and tail.")
    reasons = []
    for out_s in places:
        for entry in drops(b, job.choices):
            try:
                return _teaser(job, out_s, entry, hooks)
            except Impossible as error:
                reasons.append(str(error))
    raise Impossible(max(dict.fromkeys(reasons), key=reasons.count))


def taste(b: Song, hooks: list[float], beats: float, music: np.ndarray | None) -> tuple[float, float, float]:
    """(bar the hook's voice is counted from, where it comes on, where it stops) for so many beats. Of all
    clean lines the one that fits the notes of the beat under it."""
    beat = 60 / b.analysis.bpm
    found: list[tuple[int, float, tuple[float, float, float]]] = []
    sections = [s for s in b.analysis.sections if s.label == "hook"]
    if len(hooks) == 1:
        sections = [s for s in sections if s.start >= hooks[0] - 0.01][:1]
    for section in sections:
        for bar in b.analysis.downbeats:
            stop = bar + beats * beat
            if not section.start - 0.3 <= bar or stop > section.end + 2 * beat or stop > b.duration - 1:
                continue
            level = b.words.voice[round(bar * RATE) : round(stop * RATE)]
            share = sum(x >= REAL * 100 for x in level) / max(1, len(level))
            if share < 0.45:
                continue
            try:
                enters = edge(b, bar - 0.5 * beat, bar + beat, True, target=bar)
                end = line_end(b, stop - 3 * beat, stop, stop - 0.5 * beat).at_s
            except Impossible:
                continue
            if not b.audible(enters, end):
                continue
            voice = b.notes("voice", enters, end)
            rank = 0 if voice is None or music is None else pitch_rank(voice, music)
            found.append((max(2, rank), 0.1 * (bar not in b.phrases) - share, (bar, enters, end)))
    if not found:
        raise Impossible("No clean line in the selected hook.")
    rank, _, best = min(found)
    if rank > 4:
        raise Impossible("The pitches in the hook clash with the beat under it.")
    return best


def _teaser(job: Job, out_s: float, entry: float, hooks: list[float]) -> list[Leg]:
    a, b = job.a, job.b
    beat = 60 / a.analysis.bpm
    # Eight bars of the hook, eight of the old song, then the blend. Half of that in a slow song.
    fast = beat * FRAME < 14
    size, ahead = (32.0, 2 * FRAME) if fast else (16.0, FRAME)
    start = out_s - ahead * beat
    if start < 12:
        raise Impossible("Not enough of the old song before the transition for a teaser.")
    bar, enters, end = taste(b, hooks, size, a.notes("backing", start, start + size * beat))
    out = quiet_end(a, start) or line_end(a, start - 1.5 * beat, start + 0.02)
    until = start + size * beat
    gone = start + (end - bar) * b.analysis.bpm / a.analysis.bpm + 0.05
    back = edge(a, gone, until + 4 * beat, True, target=gone)
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    choice = asked(old, new, job.decks.stems, out_s, entry, entered_s=max(0.0, out_s - 75))
    cue = choice.ctx.out.cue_s
    if abs(cue - out_s) > 0.05:
        raise Impossible(f"The engine would rather leave at {cue:.1f}s.")
    ctx = choice.ctx
    if abs(ctx.in_.cue_s - entry) > 0.05:  # the phrase that was asked for: the hook people were promised
        choice = pinned(choice.name, old, new, job.decks.stems, cue, entry, ctx.bars, choice.reason,
                        exit_beat=ctx.exit_beat, carry=ctx.carry)  # fmt: skip
    blend = None
    if choice.name == "echo_out":  # all but a cut: blend the two beats instead, where they can be matched
        try:
            choice, blend = _blended(job, out_s, entry, int(size))
        except Impossible:
            pass
    spoke = spoken(out, a, cue)
    zero = -float(ahead)
    layer = {
        "kind": "tease", "at": zero, "beats": size, "src": beat_of(b, choice.ctx.in_.cue_s, bar),
        "enters": zero + (enters - bar) * b.analysis.bpm / 60,
        "stop": zero + (end - bar) * b.analysis.bpm / 60,
        "back": beat_of(a, cue, back), "lead": float(floor(min(spoke["stop"], spoke["last"])) - 2),
        "voice": spoke, "under": 0.6, "tail": 3.0, "gain": 1.0,
    }  # fmt: skip
    if blend:
        layer["blend"] = blend
    return [leg(choice, old, new, layer, zero)]


def breath(song: Song, lo: float, hi: float) -> float:
    """Where nobody has written down a word, the voice may leave in its last real breath."""
    if any(lo - 1 <= w.end and w.start <= hi for w in song.words.words):
        raise Impossible("No line of the old voice ends in the bars before the drop.")
    for t in np.arange(hi, lo, -1 / RATE):
        if song.words.level(t - 0.25, t) <= BREATH:
            return quietest(song, float(t) - 0.12, 0.12, 0.12)[0]
    raise Impossible("The old voice takes no breath in the bars before the drop.")


BREATH = 0.3  # of the usual voice: a voice this low can be switched on unheard


def _blended(job: Job, out_s: float, entry: float, swap: int) -> tuple[Choice, dict[str, float]]:
    """The engine's bass swap onto the hook, so many beats after the old song is left, with one voice at a
    time: the old one ends a line before the drop, the new one begins the line the drop belongs to."""
    a, b = job.a, job.b
    cue = b.grid.time_at(b.grid.beat_at(entry) - swap)
    if cue < 0:
        raise Impossible("Too little of the new song before its drop for a blend.")
    beat_a, beat_b = 60 / a.analysis.bpm, 60 / b.analysis.bpm
    # Where the new voice can come on without a word cut: in a breath at most four beats before the drop, at
    # the start of a line if there is one, the nearest if there is none.
    pickups = [
        (t.fresh + 0.1 * abs(t.start - entry) / beat_b, t.start)
        for t in turns(b, entry - 4 * beat_b, entry + 0.5 * beat_b)
        if entry - 4 * beat_b <= t.start <= entry + 0.5 * beat_b
        and b.words.level(t.start - 0.02, t.start + 0.02) <= BREATH
    ]  # fmt: skip
    if b.words.level(entry - 0.3, entry) < QUIET:
        pickups.append((0.0, entry))
    if not pickups:
        raise Impossible("The new voice never draws breath around its drop.")
    opens = min(pickups)[1]
    at = swap + (opens - entry) / beat_b  # in beats of the mix
    lo, hi = out_s + (at - 8) * beat_a, out_s + (at - 0.25) * beat_a
    ends = [
        t for t in turns(a, lo, hi)
        if t.cost <= SURE and lo <= t.stop <= hi and down(a, t.stop) and clean(a, t.stop, False, echo=True)
    ]  # fmt: skip
    if ends:
        out_at, last = max((t.stop, t.last) for t in ends)
    else:
        out_at = breath(a, lo, hi)
        last = out_at - beat_a
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    why = f"A bass swap onto the hook: the old line ends at {out_at:.1f}s, the new one begins at the drop"
    straight = bool(pulse(a, out_s) and pulse(b, entry))
    choice = pinned("bass_swap", old, new, job.decks.stems, out_s, cue, swap // 2, why, straight=straight)
    stop = beat_of(a, out_s, out_at)
    return choice, {
        "stop": stop, "last": beat_of(a, out_s, max(last, out_at - beat_a)), "opens": at,
        "wet": 0.3, "feedback": 0.35, "tail": min(3.0, at - stop),
    }  # fmt: skip


@dataclass(frozen=True)
class Said:
    """A question and its reply in beats of the old song from a cue, before any move is chosen."""

    cue: float
    out: Exit
    over: float  # where the old voice is out
    bar: float  # song seconds of the reply's downbeat, and the beat that falls on
    down: float
    opens: float  # song seconds of the reply
    enters: float
    ends: float
    last: float
    short: tuple[float, float]  # ends and last if it stops where the verified line does
    late: float = 0.0  # beats the question is played later than in its song, up against the reply


def reply_ends(b: Song, pair: Pair, bar: float) -> tuple[float, float]:
    """(where the reply stops, where its last word starts), up to the last breath in its first five beats."""
    right, words, pace = pair.to_line, b.words.words, b.analysis.bpm / 60
    stop = right.end_s
    said = max((w.start for w in words if w.start < right.end_s - 0.03), default=right.start_s)
    for word, after in zip(words, [*words[1:], None], strict=True):
        gap = after.start - word.end if after else 9.0
        if word.end >= right.end_s - 0.03 and (word.end - bar) * pace <= 5 and gap >= 0.3:
            stop, said = word.end, word.start
    return quietest(b, stop, 0.02, 0.05)[0], said


def in_reach(a: Song, b: Song) -> bool:
    """Can the engine's stretcher sing the new song's line in the old song's time?"""
    return 1 / 1.19 <= a.analysis.bpm / b.analysis.bpm <= 1.167


def said(a: Song, b: Song, pair: Pair) -> list[Said]:
    """The reply on the first beat its stressed words can have after the question, from every phrase start it
    can be counted from, the nearest first. Any beat will do: there is no drum in it that has to stay on the
    old one's clap, and waiting for a stronger beat is heard as a hole."""
    left, right = pair.from_line, pair.to_line
    if not in_reach(a, b):
        raise Impossible(f"The reply can't be sung in the old song's time: {b.analysis.bpm:.0f} against "
                         f"{a.analysis.bpm:.0f} BPM is further than a voice may be stretched, and at its own "
                         "speed it falls off the beat.")  # fmt: skip
    for s, line in ((a, left), (b, right)):
        if not 0 <= line.start_s < line.end_s <= s.duration or not s.audible(line.start_s, line.end_s):
            raise Impossible("The verified line is outside the audible stem.")
    last = max((w for w in a.words.words if w.start < left.end_s - 0.03), key=lambda w: w.start, default=None)
    if last is None:
        raise Impossible("No word timing at the end of the line.")
    at_s, level = quietest(a, left.end_s)
    out = Exit(at_s, last.start, round(level - _loudness(a, last.start, left.end_s), 1))
    if not clean(a, out.at_s, False, echo=True):
        raise Impossible("The line would stop inside a word.")
    opens = attack(b, right.start_s)
    bar = min(b.analysis.downbeats, key=lambda t: abs(t - right.start_s))
    pace = b.analysis.bpm / 60
    # Counted from the song's first downbeat at its stated tempo: single downbeats are a little uneven.
    count = round((bar - b.analysis.downbeats[0]) * pace)
    pickup = (opens - b.analysis.downbeats[0]) * pace - count
    if abs(pickup - (opens - bar) * pace) > 0.05:
        pickup = (opens - bar) * pace
    stop, word = reply_ends(b, pair, bar)
    near = quietest(b, right.end_s, 0.02, 0.05)[0]
    inside = [w.start for w in b.words.words if w.start + w.end < 2 * right.end_s]
    near_word = max(inside, default=right.start_s)
    if not clean(b, near, False):
        near, near_word = stop, word
    found = []
    for cue in reversed([t for t in a.phrases if t <= left.end_s]):
        if beat_of(a, cue, out.last_s) < 0.3:
            continue  # the last word has to be the engine's to throw
        over, end = beat_of(a, cue, out.at_s), out
        least = max(over - 0.01, beat_of(a, cue, left.end_s) - 0.03) - pickup
        down = float(ceil(least))
        # A beat sooner when that only costs the last breath of the question: the reply covers it.
        early = beat_of(a, cue, out.at_s) - (down - 1 + pickup)
        sooner = replace(out, at_s=out.at_s - early * 60 / a.analysis.bpm - 0.01)
        if 0 < early * 60 / a.analysis.bpm < TRIM_S and sooner.at_s > left.end_s - TRIM_S:
            if clean(a, sooner.at_s, False, echo=True):
                end, over, down = sooner, beat_of(a, cue, sooner.at_s), down - 1
        # The old song's real beat there, a fraction of a millisecond off the straight line.
        enters = beat_of(a, cue, a.grid.time_at(a.grid.beat_at(cue) + down)) + pickup
        ends = down + (stop - bar) * pace
        last_word = ends - (stop - word) * pace
        short = ends - (stop - near) * pace, ends - (stop - near_word) * pace
        found.append(Said(cue, end, over, bar, down, opens, enters, ends, last_word, short))
    if not found:
        raise Impossible("No phrase start ahead of the line.")
    return found


def line_start(b: Song, phrase: float) -> float:
    """Where the new voice may come on for a phrase that starts here: the last quiet moment before a word near
    the downbeat. A line that began before it is let in early rather than cut."""
    beat, words = 60 / b.analysis.bpm, b.words
    found = []
    for i in range(round((phrase - beat) * RATE), round((phrase + 4 * beat) * RATE)):
        t = i / RATE
        if t > 0 and words.level(t - 0.02, t + 0.02) <= HUSH and words.level(t + 0.04, t + 0.12) > 0.4:
            found.append(t)
    if not found:
        raise Impossible("The new voice runs across that phrase start.")

    def cost(t: float) -> float:
        """Beats from the downbeat. A word in the middle of a sentence is a poor first word."""
        word = next((w.text.strip() for w in words.words if w.start >= t - 0.05), "")
        return abs(t - phrase) / beat + 0.5 * (not word[:1].isupper())

    t = min(found, key=cost)
    return phrase if abs(t - phrase) < 0.05 * beat else t


def entries(b: Song, pair: Pair) -> list[tuple[float, float]]:
    """(phrase the new song lands on, beats from there to its first line), best first: a full beat, a line
    that starts there instead of running across it, and not the reply once more straight away."""
    beat, most = 60 / b.analysis.bpm, max(b.analysis.energy_per_bar) or 1.0
    line = [w.text.strip(" ,.?!").lower() for w in b.words.words
            if pair.to_line.start_s - 0.02 <= w.start < pair.to_line.end_s - 0.03]  # fmt: skip
    found = []
    for t in b.phrases:
        if t < 8 * beat or not room(b.duration, t, t + 2 * FRAME * beat):
            continue
        try:
            first = beat_of(b, t, line_start(b, t))
        except Impossible:
            continue
        near = [w for w in b.words.words if t - beat <= w.start < t + FRAME * beat]
        said = [w.text.strip(" ,.?!").lower() for w in near]
        again = [near[i].start for i in range(len(said)) if said[i : i + len(line[-4:])] == line[-4:]]

        def least(stem: str, bars: range, t: float = t) -> float:
            """The weakest two bars of a stem among these beats."""
            return min(b.strength(stem, t + i * beat, t + (i + 8) * beat) for i in bars)

        cost = (
            1.5 * max(0.0, 0.8 - least("drums", range(0, 16, 8)))
            + max(0.0, 0.7 - least("bass", range(0, 16, 8)))
            + 0.5 * max(0.0, 0.7 - least("drums", range(16, FRAME, 8))) + 0.7 * (1 - b.energy(t) / most)
            + 0.5 * max(0.0, 0.6 - least("vocals", range(0, FRAME, 8))) + 0.3 * (t > 0.66 * b.duration)
            + 0.12 * max(0.0, first) + (0.8 * (1 - (again[0] - t) / (FRAME * beat)) if again else 0.0)
            + 0.5 * (b.section(t) not in ("hook", "verse"))
        )  # fmt: skip
        found.append((cost, t, first))
    if not found:
        raise Impossible("Not enough incoming audio after the line.")
    return [(t, first) for _, t, first in sorted(found)]


def up_close(a: Song, s: Said) -> Said:
    """Where the record itself rests under the question there is no beat to keep to: the question waits for
    the reply instead, and the beat comes back on the reply's."""
    begin = floor(s.over)
    if not beat_under(a, s.cue, begin, s.enters - begin):
        return s
    # In halves of a beat, so the pulse the old song had is still the one the reply comes in on.
    late = max(0.0, floor((s.enters - s.over - CLOSE_S * a.analysis.bpm / 60) * 2) / 2)
    return replace(s, late=late, over=s.over + late)


def swap_beat(a: Song, s: Said) -> int:
    """Where the basslines trade: the old song's next phrase if that is near, or else its next half phrase
    with a bar to spare, so that both beats run together for a while after the reply."""
    ahead = [beat_of(a, s.cue, t) for t in a.phrases if t > s.cue]
    near = [round(n) for n in ahead if s.ends + 0.9 <= n <= s.ends + 8 and round(n) % 4 == 0]
    return near[0] if near else 8 * ceil((s.ends + 4) / 8)


def answer(job: Job, a: Song, b: Song, pair: Pair, silent: bool = False) -> Leg:
    """Line and reply over the old beat, then the engine's move for two songs this far apart: a bass swap when
    their beats can run together, its climb to the new tempo when they can't, an echo out when the old
    drums rest there."""
    match = NO_MATCH if silent else matched(a, b, pair)
    reasons = []
    for s in said(a, b, pair):
        try:
            return carry_on(job, a, b, pair, s, match, silent)
        except Impossible as error:
            reasons.append(str(error))
    stuck = reasons[0]
    for s in said(a, b, pair):
        for entry, first in entries(b, pair)[:3]:
            for move in (_blend, _climb, _echo_out):
                try:
                    made = move(job, a, b, pair, s, entry, first, silent)
                    return made | {"why": f"{made['why']}. It can't go on from the reply itself: {stuck}"}
                except Impossible as error:
                    reasons.append(str(error))
    raise Impossible(reasons[-1])


def _answer_leg(
    job: Job, a: Song, b: Song, s: Said, choice: Choice, first: float, silent: bool, then: dict[str, Any],
    until: float, move: dict[str, Any] | None = None, shift: float = 0.0, skip: float = 0.0, **more: Any,
) -> Leg:  # fmt: skip
    """shift: old beats at plan beat 0. skip: beats the old bar loses under the reply, to start on its one."""
    gap = s.enters - s.over
    # Where the beat makes the reply wait, the last word is said again in between.
    throw = {"wet": 0.0} if silent and gap < 0.3 else {"wet": 0.5, "tail": 1.0} if gap >= 0.3 else {}
    # Some records stop for the question. The beat is back before its last word is over, so the wait for the
    # reply is never empty.
    begin = float(floor(s.over - s.late))
    lift = beat_under(a, s.cue, begin, min(until, s.ends + 4) - begin)
    if skip and not lift:
        begin = s.down
    fits = clash(a.analysis.key.camelot, b.analysis.key.camelot) <= 1
    voice = spoken(s.out, a, s.cue, shift - s.late, **throw)
    # What the record played last rings through its own rest, up to where the beat is back.
    stops, music = begin, ("drums", "bass", "other")
    while lift and stops > begin - 3 and max(_strengths(a, s.cue, stops - 1, music)) < 0.3:
        stops -= 1
    # The old melody waits for the end of a reply it clashes with, unless the engine's climb plays it anyway.
    waits = lift and not fits and then.get("climb", s.ends) >= s.ends
    layer = {
        "kind": "answer", "with": choice.name, "shift": shift - s.late, "enters": s.enters - shift,
        "stop": s.ends - shift, "last": s.last - shift, "src_s": s.opens, "wet": 0.3, "voice": voice,
        "then": then, "pickup": min(0.0, first),
        "bed": {"from": begin - shift, "more": lift + skip + s.late,
                "melody": s.ends - shift if waits else 0.0} if lift or skip else None,
        "rest": stops + s.late - shift if lift and stops < begin else None,
        "quiet": None if fits or not more.get("on") else s.ends - shift,
    } | more  # fmt: skip
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    return leg(choice, old, new, layer, s.enters - shift, bpm=own_tempos(a, b, s.cue), move=move)


NO_MATCH = {"db": 0.0, "low": 0.0, "high": 0.0}


def bands_db(song: Song, gain: float, start: float, end: float) -> np.ndarray:
    """A sung line under 250 Hz, up to 2500 and above, in dB at playing level, where somebody really sings."""
    with sf.SoundFile(str(song.root / "stems" / "vocals.flac")) as f:
        f.seek(max(0, round(start * f.samplerate)))
        x = f.read(max(1, round((end - start) * f.samplerate)), dtype="float32", always_2d=True).mean(axis=1)
        rate = f.samplerate
    size = rate // 50
    x = x[: len(x) // size * size] * gain
    if len(x) < size:
        return np.full(3, -60.0)
    power = np.square(x.reshape(-1, size)).mean(axis=1)
    sung = np.repeat(power > np.percentile(power, 95) / 100, size)
    spectrum, hz = np.square(np.abs(np.fft.rfft(x * sung))), np.fft.rfftfreq(len(x), 1 / rate)
    parts = [spectrum[(hz >= lo) & (hz < hi)].sum() for lo, hi in ((60, 250), (250, 2500), (2500, 16000))]
    return np.asarray(10 * np.log10(np.array(parts) * 2 / len(x) / max(1, sung.sum()) + 1e-9))


def matched(a: Song, b: Song, pair: Pair) -> dict[str, float]:
    """What brings the reply nearer to the voice it answers. Left alone where the two are recorded alike: the
    deep end of a voice is its pitch and stays its own."""
    left, right = pair.from_line, pair.to_line
    gains = [10 ** (min(s.analysis.gain_db_to_target, MAX_BOOST_DB) / 20) for s in (a, b)]
    asks = bands_db(a, gains[0], left.start_s, left.end_s)
    says = bands_db(b, gains[1], right.start_s, right.end_s)
    level = float(asks[1] - says[1])
    high, low = (float((asks[i] - asks[1]) - (says[i] - says[1])) for i in (2, 0))
    if abs(high) < 5:
        # Only a reply that jumps out is brought down.
        return NO_MATCH | {"db": round(max(-4.0, level + 3), 1) if level < -3 else 0.0}
    parts = {"db": (0.8 * level, 5), "low": (0.3 * low, 4), "high": (0.7 * high, 7)}
    return {name: round(float(np.clip(x, -most, most)), 1) for name, (x, most) in parts.items()}


@dataclass(frozen=True)
class Onward:
    """Where the new song's own beat comes in under its voice, which goes on from the reply."""

    cost: float
    at_s: float  # a bar line of the new song
    entry: float  # the phrase it belongs to
    beat: float  # old beats from the cue
    silent: float  # beats nobody sings before it


def onwards(b: Song, s: Said) -> list[Onward]:
    """Bar lines after the reply that the song itself is built on: the next 8 bars first, then half of that,
    then two bars, and as soon as possible."""
    marks, pace = b.analysis.downbeats, b.analysis.bpm / 60
    found = []
    for i, t in enumerate(marks):
        phrase = max((p for p in b.phrases if p <= t + 0.02), default=None)
        if t <= s.bar or phrase is None or (t - s.bar) * pace > FRAME + 0.5:
            continue
        inside = round((t - phrase) * pace / 4)
        if inside % 2 or i + 8 >= len(marks) or not room(b.duration, t, t + 2 * FRAME / pace):
            continue
        two = [b.strength(x, t, t + 8 / pace) for x in ("drums", "bass", "other")]
        if two[0] < 0.45 or max(two[1:]) < 0.3:
            continue
        beat = s.down + (t - s.bar) * pace
        quiet = b.words.voice[round(s.opens * RATE) : round(t * RATE)]
        silent = sum(x < REAL * 100 for x in quiet) / RATE * pace
        cost = {0: 0.0, 4: 0.3}.get(inside % 8, 0.8) + 0.06 * (beat - s.ends) + 0.05 * silent
        found.append(Onward(cost, t, phrase, beat, silent))
    return sorted(found, key=lambda x: x.cost)


def carry_on(
    job: Job, a: Song, b: Song, pair: Pair, s: Said, match: dict[str, float], silent: bool
) -> Leg:  # fmt: skip
    """The new song simply goes on from its reply: the voice into its own next words, and its beat comes in
    under it where the song has a new part."""
    s = up_close(a, s)
    ways, reasons = onwards(b, s), []
    for way in ways:
        for go in (_on_blend, _on_climb):
            try:
                return go(job, a, b, pair, s, way, match, silent)
            except Impossible as error:
                reasons.append(str(error))
    raise Impossible(reasons[0] if reasons else "no full beat of its own starts soon after that line")


def _goes(pair: Pair, way: Onward, how: str) -> str:
    left, right = pair.from_line, pair.to_line
    return (f"The line ends at {left.end_s:.2f}s, {right.start_s:.2f}s answers it and the song goes on from "
            f"there, {how} at {way.at_s:.1f}s")  # fmt: skip


def _shift(a: Song, s: Said, land: float, start: float) -> float:
    """The engine lands on whole bars of the plan, so the plan counts from up to three beats beside the
    phrase: after it if the question's last word is still inside, else before it."""
    word = beat_of(a, s.cue, s.out.last_s) + s.late - 0.3
    return land % 4 if word - land % 4 > start else land % 4 - 4


def _joined(s: Said, b: Song, bpm: float, land: float, src: float, entry: float) -> Said:
    """The reply placed back from the landing, so the voice runs through it. A few ms from the beat it was put
    on is nothing to the ear, and then it stays there."""
    enters = land - (src - (s.opens - entry) * bpm / 60)
    if abs(enters - s.enters) < 0.03:
        return s
    begins = max(enters, s.over + 0.005)
    return replace(s, enters=begins, opens=s.opens + (begins - enters) * 60 / bpm)


def _on_blend(
    job: Job, a: Song, b: Song, pair: Pair, s: Said, way: Onward, match: dict[str, float], silent: bool
) -> Leg:  # fmt: skip
    land = round(way.beat)
    if land < s.ends + 3:
        raise Impossible("its own beat would come in before the reply has been heard")
    shift = float(_shift(a, s, land, 0.0))
    swap = round(land - shift)
    one, two = pulse(a, s.cue), pulse(b, way.entry)
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    choice = pinned("bass_swap", old, new, job.decks.stems, s.cue, way.entry, swap // 2,
                    _goes(pair, way, "with its own beat and bass under it"),
                    straight=bool(one and two))  # fmt: skip
    rate_a, rate_b = own_tempos(a, b, s.cue)
    src = (way.at_s - way.entry) * rate_b / 60
    if one and two:
        ahead = one[0] + land * one[1] - s.cue - land * 60 / rate_a
        heard = two[0] + src * two[1] - way.entry - ahead * rate_a / rate_b
        src = heard * rate_b / 60
    else:
        src += (lock_drums(choice.ctx, old.audio, new.audio)[0].in_.cue_s - way.entry) * rate_b / 60
    s = _joined(s, b, rate_b, land, src, way.entry)
    fits = clash(a.analysis.key.camelot, b.analysis.key.camelot) <= 1
    then = under(a, b, way.entry + src * 60 / rate_b, True, 8.0, 0.6) | {
        "from": max(swap - 8.0, s.ends - shift - 1), "tease": ["drums", "other"] if fits else ["drums"],
        "loud": 0.7, "src": src,
    }  # fmt: skip
    # The new beat has its claps where the old one has its kicks: the old bar loses a beat on the reply's one.
    skip = {1: -1.0, 3: 1.0}.get(round(s.down) % 4, 0.0)
    return _answer_leg(job, a, b, s, choice, 0.0, silent, then, float(land), shift=shift, skip=skip,
                       on=True, match=match, shift_b=src - swap)  # fmt: skip


def _on_climb(
    job: Job, a: Song, b: Song, pair: Pair, s: Said, way: Onward, match: dict[str, float], silent: bool
) -> Leg:  # fmt: skip
    land = float(round(way.beat))
    # The engine's 16 beats, or 12 where the reply would be sung to a beat that is already speeding up. One
    # that rested under the question comes back climbing.
    climb = land - 16 if land - 16 >= (s.down if s.late else s.ends - 1) else land - 12
    if climb < s.over:
        raise Impossible("its own beat comes in too soon after the reply to climb to its tempo")
    src = (way.at_s - way.entry) * b.analysis.bpm / 60
    skip = {1: -1.0, 3: 1.0}.get(round(s.down) % 4, 0.0)
    choice, move, more = _climbs(job, a, b, s, way.entry, src, climb, land, None, skip,
                                 _goes(pair, way, "while the old drums climb to its tempo, and lands"),
                                 )  # fmt: skip
    heard = src + move["nudge_ms"] / 1000 * b.analysis.bpm / 60
    s = _joined(s, b, own_tempos(a, b, s.cue)[1], land, heard, way.entry)
    then = {"climb": climb, "more": more}
    return _answer_leg(job, a, b, s, choice, 0.0, silent, then, climb, move, skip=skip, on=True, match=match,
                       back=climb)  # fmt: skip


def _why(pair: Pair, entry: float, how: str) -> str:
    left, right = pair.from_line, pair.to_line
    return f"The line ends at {left.end_s:.2f}s, {right.start_s:.2f}s answers it, {how} {entry:.1f}s"


def _blend(
    job: Job, a: Song, b: Song, pair: Pair, s: Said, entry: float, first: float, silent: bool
) -> Leg:  # fmt: skip
    phrase = [beat_of(a, s.cue, t) for t in a.phrases if t > s.cue]
    if any(s.short[0] + 0.9 <= n < s.ends + 0.9 for n in phrase):  # straight into the old song's next phrase
        s = replace(s, ends=s.short[0], last=s.short[1])
    swap = swap_beat(a, s)
    one, two = pulse(a, s.cue), pulse(b, entry)
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    choice = pinned("bass_swap", old, new, job.decks.stems, s.cue, entry, swap // 2,
                    _why(pair, entry, "both beats run together and the bass changes over at"),
                    voice_beat=swap + first if first > 0 else 0.0,
                    straight=bool(one and two))  # fmt: skip
    # The engine moves the cue to line the drums up. Here the cue stays on the phrase and the sound moves.
    if one and two:
        ahead = one[0] + swap * one[1] - s.cue - swap * 60 / choice.ctx.out.bpm  # of the straight line
        locked = two[0] - ahead * choice.ctx.out.bpm / choice.ctx.in_.bpm
    else:
        locked = lock_drums(choice.ctx, old.audio, new.audio)[0].in_.cue_s
    late = (locked - entry) * choice.ctx.in_.bpm / 60
    fits = clash(a.analysis.key.camelot, b.analysis.key.camelot) <= 1
    then = under(a, b, locked, True, 8.0, 0.6) | {
        "from": swap - 8.0, "tease": ["drums", "other"] if fits else ["drums"], "loud": 0.7, "src": late,
    }  # fmt: skip
    return _answer_leg(job, a, b, s, choice, first, silent, then, float(swap), shift_b=late - swap)


def _climb(
    job: Job, a: Song, b: Song, pair: Pair, s: Said, entry: float, first: float, silent: bool
) -> Leg:  # fmt: skip
    climb = 4.0 * ceil((s.ends - 0.3) / 4)
    land = climb + (16.0 if a.analysis.bpm >= 95 else 12.0)
    choice, move, more = _climbs(job, a, b, s, entry, 0.0, climb, land, first if first > 0 else None, 0.0,
                                 _why(pair, entry, "the old drums climb to the new tempo and it lands at"),
                                 )  # fmt: skip
    then = {"climb": climb, "more": more}
    return _answer_leg(job, a, b, s, choice, first, silent, then, climb, move, back=climb)


def _climbs(
    job: Job, a: Song, b: Song, s: Said, entry: float, src: float, climb: float, land: float,
    voice_from: float | None, skip: float, why: str,
) -> tuple[Choice, dict[str, Any], float]:  # fmt: skip
    """The engine's tempo jump with its places settled, and how much further on its old drums come from."""
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    choice = pinned("tempo_jump", old, new, job.decks.stems, s.cue, entry, ceil(land / 4), why)
    ctx = choice.ctx
    if ctx.gap > MAX_CLIMB:
        raise Impossible("The tempos are too far apart to climb from one to the other.")
    one, two = Part(ctx.out), Part(ctx.in_, entering=True)
    more = skip + full_place(a, climb + skip, s.cue, land - climb, ("drums",), 0.6)
    if not (one.split and two.split) or one.plays("drums", climb + more, land + more) < 0.4:
        raise Impossible("The old drums rest where they would have to climb.")
    melody = clash(one.key, two.key) < 2 and two.plays("other", src - 8 * ctx.in_.fold, src) > 0.3
    return choice, {
        "land": land, "climb": climb, "voice_end": s.over, "last": beat_of(a, s.cue, s.out.last_s),
        "src": src, "voice_from": voice_from, "drum_bar": two.best_bar("drums", src, src + 64),
        "bridge": None,
        "melody": melody, "move": "tempo_jump", "nudge_ms": drum_gap_ms(one, two, land, src),
        "feel_ms": min(0.0, one.drums_late_ms(land)), "mute_from": climb,
    }, more  # fmt: skip


def _echo_out(
    job: Job, a: Song, b: Song, pair: Pair, s: Said, entry: float, first: float, silent: bool
) -> Leg:  # fmt: skip
    old, new = job.decks.song(a.id), job.decks.song(b.id)
    choice = pinned("echo_out", old, new, job.decks.stems, s.cue, entry, 1,
                    _why(pair, entry, "it echoes out into"),
                    exit_beat=s.ends + 0.05, carry=2, voice_beat=max(0.0, first))  # fmt: skip
    return _answer_leg(job, a, b, s, choice, first, silent, {}, s.ends, back=s.ends)


def _strengths(a: Song, cue: float, at: float, stems: tuple[str, ...]) -> list[float]:
    """How full each stem is during one beat."""
    beat = 60 / a.analysis.bpm
    return [a.strength(x, cue + at * beat, cue + (at + 1) * beat) for x in stems]


def full_place(a: Song, at: float, cue: float, size: float, stems: tuple[str, ...], least: float) -> float:
    """How many beats further on the old beat has to come from for every bar of `size` beats to be full."""
    beat = 60 / a.analysis.bpm

    def weakest(start: float) -> float:
        return min(a.strength(s, cue + x * beat, cue + min(x + 4, start + size) * beat)
                   for s in stems for x in np.arange(start, start + size - 0.5, 4))  # fmt: skip

    # Whole bars only: a clap has to stay a clap. The nearest one that is full, ahead first.
    for bar in sorted(range(-int(cue // (4 * beat)), 24), key=lambda i: abs(i) - 0.1 * (i > 0)):
        place = at + 4 * bar
        inside = cue + place * beat > 0 and cue + (place + size + 8) * beat < a.duration
        if inside and weakest(place) >= least:
            return float(4 * bar)
    return 0.0


def beat_under(a: Song, cue: float, at: float, size: float) -> float:
    """0, or how many beats further on the old beat has to come from, because the record stops at `at`."""
    beat = 60 / a.analysis.bpm
    if any(a.strength(s, cue + at * beat, cue + (at + size) * beat) >= 0.3 for s in ("drums", "other")):
        return 0.0
    return full_place(a, at, cue, size, ("drums", "other"), 0.4)


def wordplay(job: Job) -> list[Leg]:
    pairs = _pairs(job, (job.a.id,), job.b.id)
    pairs = [p for p in pairs if p.echo != "none"]
    if not pairs:
        raise Impossible("No verified exact or near echo for these songs.")
    reasons = []
    for pair in pairs:
        if not job.ctx.earliest_s <= pair.from_line.end_s <= job.ctx.latest_s:
            reasons.append("No verified line in the switch window.")
            continue
        try:
            return [answer(job, job.a, job.b, pair)]
        except Impossible as error:
            reasons.append(str(error))
    raise Impossible(reasons[-1])


def _pairs(job: Job, sources: tuple[str, ...], target: str) -> list[Pair]:
    found = verified(job.ctx.pairings_path, sources, target)
    if "line" in job.choices and found:
        if job.choices["line"] >= len(found):
            raise Impossible("That verified line pair does not exist.")
        return [found[job.choices["line"]]]
    return found


def _landed(part: Leg, song: Song) -> float:
    """Song seconds the new song's own beat lands on: beats past its phrase where it goes on from a reply."""
    settings, then = part["settings"], part["layer"]["then"]
    src = settings["move"]["src"] if settings.get("move") else then.get("src", 0.0)
    return float(settings["mix"]["in_s"] + src * 60 / song.analysis.bpm)


def callback(job: Job) -> list[Leg]:
    """A song from earlier answers the one on air, plays on with its own beat, and is then mixed into the
    next one: two ordinary transitions."""
    earlier = tuple(t for t in job.ctx.played if t not in (job.a.id, job.b.id))
    if not earlier:
        raise Impossible("No earlier song available for a callback.")
    reasons = []
    for tid in earlier:
        for pair in _pairs(job, (job.a.id,), tid):
            if not job.ctx.earliest_s <= pair.from_line.end_s <= job.ctx.latest_s:
                reasons.append("No verified line in the switch window.")
                continue
            try:
                c = load(job.ctx.data_dir, tid)
                first = answer(job, job.a, c, pair, silent=True)
                landed = _landed(first, c)
                made = lay_out(first, job.decks.song(job.a.id), job.decks.song(c.id))[1]
                # Two bars by itself once the engine's move is over, before it leaves again.
                over = landed + (made.tail_end - made.land + 8) * 60 / c.analysis.bpm
                bars = [t for t in c.phrases if t > over]
                old, new = job.decks.song(c.id), job.decks.song(job.b.id)
                if not bars:
                    raise Impossible("The answering song has no later phrase to leave on.")
                # The caller's phrase as it is, or the fullest one.
                entry = (
                    selected(job.b.phrases, job.choices.get("entry"))[0]
                    if "entry" in job.choices
                    else drops(job.b, job.choices)[0]
                )
                second = asked(
                    old, new, job.decks.stems, bars[0], entry,
                    entered_s=max(0.0, bars[0] - 75), free_from_s=landed + 12 * 60 / c.analysis.bpm,
                )  # fmt: skip
                return [first, leg(second, old, new, None, 0.0)]
            except Impossible as error:
                reasons.append(str(error))
    raise Impossible(reasons[-1] if reasons else "No verified connection with an earlier song.")


OPTIONS = {
    "wordplay_blend": ({"line"}, wordplay),
    "acapella_over_beat": ({"phrase", "entry"}, acapella),
    "teaser": ({"entry", "hook"}, teaser),
    "quick_cut_double_drop": ({"phrase", "entry"}, quick_cut),
    "rewind_pullup": ({"phrase", "entry", "after_line"}, rewind),
    "theme_callback": ({"entry", "line"}, callback),
}


def settle(plan: Plan, decks: Decks) -> Plan:
    """Listen once: a new song that comes in far louder than the old beat was gets eased in."""
    for part in plan["legs"]:
        with decks.reading(*plan["sources"]):
            step = switch_db(play(playback_leg(plan, part), decks))
        if step > STEP_UP_DB:
            part["layer"] = (part["layer"] or {}) | {"ease": {"db": -min(9.0, step - 2.0), "beats": 8.0}}
    return plan


# Config: pairs a recipe never plans, as (recipe, outgoing, incoming); "*" is every pair. The code stays.
DISABLED = {
    ("acapella_over_beat", "*", "*"),  # off until the handover is fixed
}


def recipe(name: str) -> Callable[..., Plan | NotPossible]:
    allowed, make = OPTIONS[name]

    def build(
        outgoing: str,
        incoming: str,
        context: Context,
        choices: Choices | None = None,
        decks: Decks | None = None,
    ) -> Plan | NotPossible:
        try:
            opts = {} if choices is None else choices
            if not isinstance(opts, dict) or any(
                k not in allowed or type(v) is not int or v < 0 for k, v in opts.items()
            ):
                raise Impossible("Invalid choices. Use supported names and zero-based indices.")
            c = context
            if (
                not all(isfinite(x) for x in (c.tempo, c.earliest_s, c.latest_s))
                or c.tempo <= 0
                or not 0 <= c.earliest_s <= c.latest_s
                or outgoing == incoming
            ):
                raise Impossible("Use distinct songs, positive tempo and an ordered switch window.")
            if {(name, outgoing, incoming), (name, "*", "*")} & DISABLED:
                raise Impossible("Switched off for this pair (planner.DISABLED).")
            a, b = load(c.data_dir, outgoing), load(c.data_dir, incoming)
            decks = decks or Decks(c.data_dir)
            ids = dict.fromkeys((outgoing, incoming, *c.played))
            with decks.reading(*ids):
                legs = make(Job(a, b, c, opts, decks))
            used = dict.fromkeys(tid for part in legs for tid in (part["from"], part["to"]))
            plan: Plan = {
                "version": 2, "recipe": name, "outgoing": outgoing, "incoming": incoming,
                "choices": dict(opts),
                "context": {
                    "tempo": c.tempo, "earliest_s": c.earliest_s, "latest_s": c.latest_s,
                    "data_dir": str(c.data_dir.resolve()), "played": list(c.played),
                    "pairings_path": str(c.pairings_path.resolve()),
                },
                "sources": {tid: {"stamp": load(c.data_dir, tid).stamp} for tid in used},
                "legs": legs, "summary": " ".join(f"{part['move']}: {part['why']}." for part in legs),
            }  # fmt: skip
            return settle(plan, decks)
        except Impossible as error:
            return NotPossible(str(error))
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError, ArithmeticError, LookupError):
            return NotPossible("Invalid context or unreadable cached song data.")

    return build


REGISTRY = {name: recipe(name) for name in OPTIONS}
