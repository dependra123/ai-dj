"""Where to leave one song and enter the next, and which clean move fits. Every choice carries its reason."""

from __future__ import annotations

from dataclasses import dataclass

from dj.analysis.lyrics import Lyrics
from dj.contracts import Analysis
from dj.engine.grid import BAR, Grid
from dj.engine.transitions import Side, TransitionContext

MAX_GAP = 0.08  # no long blend across a bigger tempo change
MAX_WOBBLE_S = 0.015  # beats further than this off a straight line would flam
TRUSTED = 0.5  # vocal_confidence from here on is worth obeying to the letter

MIN_PLAY_S, SWEET_PLAY_S, MAX_PLAY_S = 45.0, 75.0, 120.0


def phrase_starts(analysis: Analysis) -> list[float]:
    return [analysis.downbeats[i] for i in analysis.phrases if i < len(analysis.downbeats)]


def room(duration: float, entry: float, resume: float = 0.0) -> bool:
    """Keep a minute from the entry and room for the next phrase after the mix."""
    return (0 <= entry <= duration - min(60.0, 0.75 * duration)
            and 0 <= resume <= duration - min(25.0, 0.4 * duration))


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
