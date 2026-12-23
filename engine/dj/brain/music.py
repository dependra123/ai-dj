"""What the set builder reads out of an analysis: tempo gap, key fit, mix points and wild-move fit."""

from __future__ import annotations

from bisect import bisect_left

from dj.contracts import Analysis, WildCandidate

MAX_BLEND_GAP = 0.08  # no blend across a bigger BPM difference
VOCAL_EDGE_S = 0.25
TRUSTED_VOCALS = 0.5
MAX_ENTRY_S = 45.0  # never come in later than this, or past a quarter of the song
# How much of a song is heard, counted from where it came in.
MIN_HEARD_S = 45.0
MAX_HEARD_S = 150.0
AIM_S = 90.0
BANGER_AIM_S = 135.0


def tempo(from_bpm: float, to_bpm: float) -> tuple[float, float]:
    """(gap, rate). rate is the playback speed that puts the incoming track on the outgoing tempo,
    counting half and double time as the same tempo."""
    rates = [from_bpm / (to_bpm * k) for k in (0.5, 1.0, 2.0)]
    rate = min(rates, key=lambda r: abs(r - 1))
    return abs(rate - 1), rate


def key_fit(a: str, b: str) -> float:
    """1 for the same Camelot key, lower the further round the wheel."""
    apart = (int(a[:-1]) - int(b[:-1])) % 12
    apart = min(apart, 12 - apart)
    if a[-1] == b[-1]:
        return {0: 1.0, 1: 0.9, 2: 0.5}.get(apart, 0.15)
    return {0: 0.85, 1: 0.6}.get(apart, 0.15)


def phrase_times(analysis: Analysis) -> list[float]:
    return [analysis.downbeats[i] for i in analysis.phrases if 0 <= i < len(analysis.downbeats)]


def cuts_vocal(analysis: Analysis, at_s: float) -> bool:
    return any(s.start < at_s < s.end for s in analysis.vocal_spans)


def bar_s(analysis: Analysis) -> float:
    return 240.0 / analysis.bpm


def mix_in_point(analysis: Analysis) -> float:
    """The first clear phrase start early in the song. If none is, the first phrase start."""
    times = phrase_times(analysis)
    if not times:
        return analysis.downbeats[0] if analysis.downbeats else 0.0
    end = max(
        max(analysis.downbeats, default=0.0) + bar_s(analysis),
        max((s.end for s in analysis.sections), default=0.0),
        max((s.end for s in analysis.vocal_spans), default=0.0),
    )
    latest = min(MAX_ENTRY_S, end / 4)
    return next((t for t in times if t <= latest and not cuts_vocal(analysis, t)), times[0])


def heard_from(analysis: Analysis, position_s: float) -> float:
    """Where in the file the playing song came in. Play length counts from here, not from 0."""
    return min(position_s, mix_in_point(analysis))


def widest_gap(analysis: Analysis, at_s: float) -> float:
    """Longest stretch with no vocal within a bar of at_s."""
    low, high = at_s - bar_s(analysis), at_s + bar_s(analysis)
    widest, free_from = 0.0, low
    for span in sorted(analysis.vocal_spans, key=lambda s: s.start):
        widest = max(widest, min(span.start, high) - free_from)
        free_from = max(free_from, span.end)
    return max(widest, high - free_from)


def _hook_end(analysis: Analysis, after_s: float, wanted: int) -> float | None:
    """Where the wanted-th verse and hook heard after after_s ends."""
    seen, verse = 0, False
    for section in sorted(analysis.sections, key=lambda s: s.start):
        if section.end <= after_s:
            continue
        if section.label == "verse":
            verse = True
        elif section.label == "hook" and verse:
            seen, verse = seen + 1, False
            if seen == wanted:
                return section.end
    return None


def mix_out_point(
    analysis: Analysis, position_s: float, banger: bool, duration_s: float = 0.0
) -> tuple[float, str]:
    """Where to leave: a phrase start MIN_HEARD_S to MAX_HEARD_S after the song came in.

    Inside that window: clear of vocals first, then after verse + hook (two for bangers), then
    near the aim. Trusted vocal spans are never cut, even if that means leaving the window.
    """
    start = heard_from(analysis, position_s)
    soonest = position_s + 2 * bar_s(analysis)  # time to set the transition up
    ahead = [t for t in phrase_times(analysis) if t >= soonest and (not duration_s or t < duration_s)]
    clear = [t for t in ahead if not cuts_vocal(analysis, t)]
    window = [t for t in ahead if MIN_HEARD_S <= t - start <= MAX_HEARD_S]
    aim = BANGER_AIM_S if banger else AIM_S
    hook = _hook_end(analysis, start, 2 if banger else 1)

    def after_hook(t: float) -> bool:  # section ends sit close to a downbeat
        return hook is not None and t >= hook - bar_s(analysis) / 2

    def chosen(t: float, warning: str = "") -> tuple[float, str]:
        if after_hook(t):
            return t, f"after {'the second' if banger else 'the first'} verse and hook{warning}"
        return t, f"the phrase start nearest {int(aim // 60)}:{int(aim % 60):02d} of play{warning}"

    def play_out() -> tuple[float, str]:
        end = duration_s or max(
            max(analysis.downbeats, default=position_s),
            max((s.end for s in analysis.sections), default=position_s),
            max((s.end for s in analysis.vocal_spans), default=position_s),
        )
        return max(position_s, end), "no clear phrase left, playing to the end"

    clear_window = [t for t in window if t in clear]
    if clear_window:
        return chosen(min(clear_window, key=lambda t: (not after_hook(t), abs(t - start - aim))))
    covered = " (every phrase start has a vocal over it)"
    # Low-confidence vocal spans are a rough guess: they can't keep a song on past the window.
    if analysis.vocal_confidence < TRUSTED_VOCALS and window:
        best = max(
            window,
            key=lambda t: (round(widest_gap(analysis, t), 1), after_hook(t), -abs(t - start - aim)),
        )
        return best, f"the widest gap between lines{covered}"
    later = [t for t in ahead if t - start > MAX_HEARD_S]
    later_clear = [t for t in later if t in clear]
    late = f"phrase after {int(MAX_HEARD_S // 60)}:{int(MAX_HEARD_S % 60):02d} of play"
    if later_clear:
        return later_clear[0], f"the first clear {late}"
    if later and analysis.vocal_confidence < TRUSTED_VOCALS:
        return later[0], f"the first {late}{covered}"
    return play_out()


def free_bars_after(analysis: Analysis, at_s: float) -> float:
    """Bars from at_s until the next vocal."""
    edge = VOCAL_EDGE_S if analysis.vocal_confidence < TRUSTED_VOCALS else 0.0
    starts = [s.start for s in analysis.vocal_spans if s.end > at_s + edge]
    if not starts:
        return float("inf")
    return max(0.0, min(starts) - at_s) / bar_s(analysis)


VOCAL_IN_THE_WAY = "an outgoing vocal line is in the way of the blend"


def blend_bars(analysis: Analysis, at_s: float, duration_s: float, fade: bool) -> tuple[int, str]:
    """(bars, ""), or (0, why no blend fits). Keeps both the grid endpoint and the nominal overlap
    inside the outgoing song."""
    grid = analysis.downbeats
    start = bisect_left(grid, at_s)
    if start >= len(grid) or grid[start] != at_s:
        return 0, "the out point is off the beat grid"
    rough = analysis.vocal_confidence < TRUSTED_VOCALS
    lengths = (8,) if fade else ((8, 16) if rough else (16, 8))
    limit = min(grid[-1], duration_s or grid[-1])
    in_the_way = False
    for bars in lengths:
        end = at_s + bars * bar_s(analysis)
        if start + bars >= len(grid) or end > limit + 1e-6:
            continue
        downbeat = grid[start + bars]
        if downbeat > limit:
            continue
        if rough:
            if cuts_vocal(analysis, end) or cuts_vocal(analysis, downbeat):
                in_the_way = True
                continue
        elif any(s.start < max(end, downbeat) and s.end > at_s for s in analysis.vocal_spans):
            in_the_way = True
            continue
        return bars, ""
    if in_the_way:
        return 0, VOCAL_IN_THE_WAY
    return 0, "too few bars left for an 8-bar blend"


def has_pickup(analysis: Analysis, in_at_s: float) -> bool:
    """A vocal that starts in the beat before the drop."""
    beat = 60.0 / analysis.bpm
    return any(in_at_s - beat * 1.1 <= s.start < in_at_s - 0.05 for s in analysis.vocal_spans)


def wild_candidates(a: Analysis, b: Analysis, *, same_song: bool = False) -> list[WildCandidate]:
    """How well each spicy or wild move suits this pair, for ChaosDial's ctx.candidates."""
    gap, _ = tempo(a.bpm, b.bpm)
    close = gap <= MAX_BLEND_GAP
    key = key_fit(a.key.camelot, b.key.camelot)
    open_intro = free_bars_after(b, mix_in_point(b)) >= 1
    fits = {
        "intro_loop": (0.8 if open_intro else 0.4) if close else 0.0,
        "backspin": 0.6 if close else 0.85,
        "vinyl_brake": 0.55 if close else 0.9,
        "stutter": 0.65,
        "same_song_switch": 1.0 if same_song and close else 0.0,
        "acapella_over_beat": key if close and key >= 0.6 else 0.0,
        "double_drop": key * 0.75 if gap <= 0.04 and key >= 0.85 else 0.0,
        "tempo_jump": 0.0 if close else 0.95,
    }
    return [WildCandidate(move=move, fit=fit) for move, fit in fits.items() if fit > 0]
