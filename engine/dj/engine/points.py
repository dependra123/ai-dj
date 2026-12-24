"""Where to leave one song and enter the next, and which clean move fits. Every choice carries its reason."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from dj.analysis.lyrics import Lyrics
from dj.contracts import Analysis
from dj.engine.dsp import SR
from dj.engine.grid import BAR, Grid
from dj.engine.transitions import Side, TransitionContext

MAX_GAP = 0.08  # no long blend across a bigger tempo change
MAX_WOBBLE_S = 0.015  # beats further than this off a straight line would flam
TRUSTED = 0.5  # vocal_confidence from here on is worth obeying to the letter

SOFT_DB = 10.0  # a new song that opens this far under the old one sounds like the music sank

SAG_DB = 7.5  # the bars before the drop may be this much softer than the four before them

MIN_PLAY_S, SWEET_PLAY_S, MAX_PLAY_S = 45.0, 75.0, 100.0


def phrase_starts(analysis: Analysis) -> list[float]:
    return [analysis.downbeats[i] for i in analysis.phrases if i < len(analysis.downbeats)]


def room(duration: float, entry: float, resume: float = 0.0) -> bool:
    """Keep a minute from the entry and room for the next phrase after the mix."""
    return (0 <= entry <= duration - min(60.0, 0.75 * duration)
            and 0 <= resume <= duration - min(25.0, 0.4 * duration))


def power(x: np.ndarray) -> float:
    return float(np.mean(np.square(x, dtype=np.float64))) + 1e-9 if len(x) else 1e-9


def opening(audio: np.ndarray, beat: float) -> float:
    """Power of the softest two bars in a row among the first four. beat is the length of one in frames."""
    parts = [audio[round(i * BAR * beat) : round((i + 2) * BAR * beat)] for i in range(3)]
    return min((power(part) for part in parts if len(part) >= BAR * beat), default=1e-9)


def sag(audio: np.ndarray, end: int, beat: float) -> float:
    """dB that the last two bars before `end` sink under the four before them. 0 near the start of a song."""
    first = end - round(6 * BAR * beat)
    split = end - round(2 * BAR * beat)
    if first < 0 or end > len(audio):
        return 0.0
    before = power(audio[first:split])
    bar = round(BAR * beat)
    bars = [power(audio[at : at + bar]) for at in range(split, end - bar + 1, max(1, round(beat)))]
    bars.append(power(audio[end - round(1.5 * beat) : end]) * 10**0.15)  # a short stretch swings more
    return float(max(0.0, 10 * np.log10(before / min(bars)))) if before > 1e-6 else 0.0


def landing_cost(under_db: float, bass_db: float, talk_s: float) -> float:
    """How weak the seconds after a drop are, 0 = strong: level and bass under the song's own, and how long
    until somebody raps or sings. 1 is a flaw, 3 a landing to avoid."""
    return max(0.0, under_db - 2) / 3 + max(0.0, bass_db - 3) / 4 + max(0.0, talk_s - 6) / 6


def thinned(audio: np.ndarray) -> np.ndarray:
    """Mono at 1500 Hz: enough to measure bass by, and quick to filter."""
    step = SR // 1500
    part = audio[: len(audio) // step * step].mean(axis=1, dtype=np.float32)
    return np.asarray(part.reshape(-1, step).mean(axis=1))


def bass(audio: np.ndarray) -> np.ndarray:
    """The part under 150 Hz of what `thinned` returns."""
    from scipy.signal import butter, sosfilt

    return np.asarray(sosfilt(butter(4, 150, "lowpass", fs=1500, output="sos"), audio))


def rests(audio: np.ndarray, beat: float) -> bool:
    """Does the song stop by itself for over half a beat in its first two bars?"""
    hop = SR // 100
    part = audio[: round(2 * BAR * beat)]
    level = np.square(part[: len(part) // hop * hop], dtype=np.float64).reshape(-1, hop * 2).mean(axis=1)
    if not len(level):
        return True
    loud = np.flatnonzero(np.r_[True, level >= np.percentile(level, 70) / 16, True])
    return bool(np.diff(loud).max() - 1 > max(0.3, beat / SR / 2) * SR / hop)


def singing(analysis: Analysis, start: float, end: float, words: Lyrics | None = None) -> bool:
    if words is not None:
        from dj.analysis.lyrics import RATE
        return max(words.voice[max(0, int(start * RATE)):round(end * RATE) + 1], default=0) >= 12
    if analysis.vocal_spans:
        return any(s.start < end + 0.15 and s.end > start - 0.15 for s in analysis.vocal_spans)
    if any(s.start <= start and s.end >= end for s in analysis.vocal_free):
        return False
    return analysis.vocal_confidence < TRUSTED or bool(analysis.vocal_free)


def cuts_vocal(
    analysis: Analysis, at: float, *, words: Lyrics | None = None, leaving: bool = False
) -> bool:  # fmt: skip
    """leaving: the voice stops here for good, so its sentence has to be over too."""
    if at <= 0:
        return False
    if words is None:
        return singing(analysis, at, at)
    return not (words.finished(at) if leaving else words.safe(at))


def title_lines(words: Lyrics | None, title: str) -> list[float]:
    """Where the lines that say the song's title begin."""
    def plain(text: str) -> str:
        return "".join(c for c in text.lower() if c.isalnum())

    name = [w for w in map(plain, title.split("(")[0].split(" - ")[-1].split()) if w and not w.isdigit()]
    if words is None or not name:
        return []
    said = [plain(w.text) for w in words.words]
    found = []
    for i in range(len(said) - len(name) + 1):
        if said[i : i + len(name)] == name:
            at = words.words[i].start
            found.append(max((until for _, until in words.breaths if until <= at + 0.1), default=at))
    return sorted(set(found))


def hook_starts(analysis: Analysis) -> list[float]:
    parts = analysis.sections
    before = [None, *(s.label for s in parts)]
    return [s.start for s, last in zip(parts, before, strict=False) if s.label == "hook" and last != "hook"]


def sings_until(side: Side, beat: float) -> bool:
    return singing(side.analysis, side.cue_s, side.cue_s + beat * side.fold * 60 / side.bpm)


def mix_in(analysis: Analysis, blend: bool, words: Lyrics | None = None) -> tuple[float, str]:
    """Blends use the intro. Cuts skip to the last phrase that starts before the first line."""
    starts = phrase_starts(analysis) or [analysis.downbeats[0] if analysis.downbeats else 0.0]
    lines = [w.start for w in words.words[:1]] if words else [s.start for s in analysis.vocal_spans[:1]]
    if blend or not lines:
        return starts[0], "first phrase"
    vocal = lines[0]
    before = [t for t in starts if t <= vocal + 0.12]
    return (before[-1], "phrase with the first vocal") if before else (starts[0], "first phrase")


@dataclass(frozen=True)
class OutPoint:
    at_s: float
    reason: str


def out_points(
    analysis: Analysis, entered_s: float, earliest_s: float, latest_s: float, cut_beat: float = 0.0,
    soon: bool = False, words: Lyrics | None = None, any_line: bool = False,
) -> list[OutPoint]:  # fmt: skip
    """Phrase starts we could leave on, best first. `soon` (a skip) prefers the next one.

    Measured breaths take priority over estimated spans.

    any_line: the move lets the voice finish by itself, so what is sung here doesn't matter.
    """
    beat_s = 60 / analysis.bpm
    hooks = [s.end for s in analysis.sections if s.label == "hook" and s.end >= entered_s + MIN_PLAY_S]
    sweet = min(hooks[0], entered_s + MAX_PLAY_S) if hooks else entered_s + SWEET_PLAY_S
    found: list[tuple[float, OutPoint]] = []
    for at in phrase_starts(analysis):
        if not earliest_s <= at <= latest_s:
            continue
        leaves = at + cut_beat * beat_s
        if not any_line and cuts_vocal(analysis, leaves, words=words, leaving=True):
            continue
        near = any(abs(end - at) < 2 * BAR * beat_s for end in hooks)
        cost = at - earliest_s if soon else abs(at - sweet)
        if at < entered_s + MIN_PLAY_S and not soon:
            cost += 60
        cost -= 8 if near and not soon else 0
        why = f"phrase start at {at:.1f}s, {at - entered_s:.0f}s after it came in"
        if near:
            why += ", end of a hook"
        found.append((cost, OutPoint(at, why)))
    return [point for _, point in sorted(found, key=lambda item: item[0])]


def fold_for(out_bpm: float, in_bpm: float) -> float:
    """1, 0.5 or 2 incoming beats per outgoing beat, whichever needs the least stretching."""
    return min(
        (1.0, 0.5, 2.0), key=lambda fold: abs(out_bpm / (in_bpm / fold) - 1) + (0.02 if fold != 1 else 0)
    )


def side(
    tid: str, analysis: Analysis, grid: Grid, cue_s: float, beats: float, stems: frozenset[str] = frozenset(),
    fold: float = 1.0,
) -> Side:  # fmt: skip
    """The song as seen from cue_s, with its tempo measured over the `beats` that follow."""
    beat = grid.beat_at(cue_s)
    return Side(tid, analysis, grid, cue_s, beat, grid.bpm_between(beat, beat + beats), fold, stems)


def why_not_synced(ctx: TransitionContext) -> str | None:
    """The reason these two can't be beatmatched for ctx.bars, or None when they can."""
    if ctx.gap > MAX_GAP:
        return f"{ctx.out.bpm:.1f} to {ctx.in_bpm:.1f} BPM is a {ctx.gap:.1%} change, over the 8% blend limit"
    for song, name in ((ctx.out, "outgoing"), (ctx.in_, "incoming")):
        wobble = song.grid.wobble_s(song.cue_beat, song.cue_beat + ctx.bars * BAR * song.fold)
        if wobble > MAX_WOBBLE_S:
            return f"the {name} beat grid drifts by {wobble * 1000:.0f} ms, so a long overlap would flam"
    return None


def has_pickup(analysis: Analysis, in_s: float) -> bool:
    """Does the vocal start on beat 4, just ahead of the downbeat at in_s?"""
    beat = 60 / analysis.bpm
    return any(
        in_s - 1.3 * beat <= s.start <= in_s - 0.1 * beat and s.end > in_s for s in analysis.vocal_spans
    )
