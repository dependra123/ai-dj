"""Where to leave one song and enter the next, and which clean move fits. Every choice carries its reason."""

from __future__ import annotations

from dataclasses import dataclass

from dj.contracts import Analysis
from dj.engine.grid import BAR, Grid
from dj.engine.transitions import Side, TransitionContext

MAX_GAP = 0.08  # no long blend across a bigger tempo change
MAX_WOBBLE_S = 0.015  # beats further than this off a straight line would flam
TRUSTED = 0.5  # vocal_confidence from here on is worth obeying to the letter

MIN_PLAY_S, SWEET_PLAY_S, MAX_PLAY_S = 45.0, 75.0, 120.0


def phrase_starts(analysis: Analysis) -> list[float]:
    return [analysis.downbeats[i] for i in analysis.phrases if i < len(analysis.downbeats)]


def cuts_vocal(analysis: Analysis, at: float, slack_s: float = 0.12) -> bool:
    """Would stopping the song at `at` chop a line?"""
    return any(s.start < at - slack_s and s.end > at + slack_s for s in analysis.vocal_spans)


def sings_until(side: Side, beat: float, slack_s: float = 0.12) -> bool:
    """Is there a trusted vocal line between the cue and plan beat `beat`?"""
    if side.analysis.vocal_confidence < TRUSTED:
        return False
    end = side.grid.time_at(side.cue_beat + beat * side.fold)
    return any(s.start < end - slack_s and s.end > side.cue_s + slack_s for s in side.analysis.vocal_spans)


def mix_in(analysis: Analysis, blend: bool) -> tuple[float, str]:
    """Blends use the intro. Cuts skip to the last phrase that starts before the first line."""
    starts = phrase_starts(analysis) or [analysis.downbeats[0] if analysis.downbeats else 0.0]
    if blend or not analysis.vocal_spans:
        return starts[0], "first phrase"
    vocal = analysis.vocal_spans[0].start
    before = [t for t in starts if t <= vocal + 0.12]
    return (before[-1], "phrase with the first vocal") if before else (starts[0], "first phrase")


@dataclass(frozen=True)
class OutPoint:
    at_s: float
    reason: str


def out_points(
    analysis: Analysis, entered_s: float, earliest_s: float, latest_s: float, cut_beat: float = 0.0,
    soon: bool = False,
) -> list[OutPoint]:  # fmt: skip
    """Phrase starts we could leave on, best first. `soon` (a skip) prefers the next one.

    A phrase start with a line running over it is left out when the vocal spans come from stems. While they
    are only a guess it is ranked down instead, or most songs would have no way out.
    """
    beat_s = 60 / analysis.bpm
    hooks = [s.end for s in analysis.sections if s.label == "hook" and s.end >= entered_s + MIN_PLAY_S]
    sweet = min(hooks[0], entered_s + MAX_PLAY_S) if hooks else entered_s + SWEET_PLAY_S
    found: list[tuple[float, OutPoint]] = []
    for at in phrase_starts(analysis):
        if not earliest_s <= at <= latest_s:
            continue
        cut = cuts_vocal(analysis, at + cut_beat * beat_s)
        if cut and analysis.vocal_confidence >= TRUSTED:
            continue
        near = any(abs(end - at) < 2 * BAR * beat_s for end in hooks)
        cost = at - earliest_s if soon else abs(at - sweet)
        if at < entered_s + MIN_PLAY_S and not soon:
            cost += 60
        cost += (12 if cut else 0) - (8 if near and not soon else 0)
        why = f"phrase start at {at:.1f}s, {at - entered_s:.0f}s after it came in"
        if near:
            why += ", end of a hook"
        if cut:
            why += " (a vocal may be running there, but the spans are only a guess)"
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
