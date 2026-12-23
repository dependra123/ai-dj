"""Every clean move, checked click by click. Song A is in the left channel, song B in the right."""

from dataclasses import replace

import numpy as np
import pytest
import soundfile as sf
from click_songs import click_song, click_times

from dj.engine import mixdown as mixdown_module
from dj.engine import points
from dj.engine.align import drum_lag_ms, lock_drums
from dj.engine.dsp import SR
from dj.engine.mixdown import mixdown
from dj.engine.offline import context, join
from dj.engine.transitions import REGISTRY, Clip, Overlay, RenderPlan

A, B = "a" * 16, "b" * 16
CLEAN = ["bass_swap", "drop_on_1", "drop_on_4", "echo_out", "filter_fade", "last_line"]
CUTS = CLEAN[1:]


def test_all_clean_moves_are_registered():
    assert set(CLEAN) <= set(REGISTRY)


def render(name, bpm_a=100.0, bpm_b=95.0, bars=4):
    a, b = (
        click_song(bpm_a, channel=0, tid=A),
        click_song(bpm_b, first=0.731, channel=1, tid=B, vocals=[(25, 30)] if name != "bass_swap" else None),
    )
    ctx, _ = context(a, b, name, bars)
    made = mixdown(REGISTRY[name].render(ctx), ctx, a.audio, b.audio)
    return a, b, ctx, made


SLOW = pytest.mark.slow


FAR_APART = [(120.0, 90.0), (90.0, 120.0), (134.0, 97.0)]


@pytest.mark.parametrize("bpms", [(100.0, 95.0), *FAR_APART])
def test_cuts_never_stretch(monkeypatch, bpms):
    """Clips start 12 ms early, on the other side of the tempo step. They must keep their own tempo there."""

    def stretch(*args):
        raise AssertionError("a cut went through the stretcher")

    monkeypatch.setattr(mixdown_module, "stretch_span", stretch)
    for name in CUTS:
        _, _, ctx, made = render(name, *bpms)
        if bpms in FAR_APART:
            assert points.why_not_synced(ctx)  # so bass_swap, the only other clean move, is never picked here
        for deck in (made.a, made.b):
            assert deck.rate[deck.rate > 0] == pytest.approx(1, abs=1e-6)


@pytest.mark.parametrize(
    ("name", "bpms"),
    [(n, (100.0, 95.0)) for n in CLEAN]
    + [(n, bpms) for n in CUTS for bpms in FAR_APART]
    + [pytest.param(n, (92.0, 98.5), marks=SLOW) for n in CLEAN],
)
def test_both_songs_stay_on_their_grid(name, bpms):
    a, b, ctx, made = render(name, *bpms)
    mix = join(a, b, made, 5, 10)
    zero = 5 + made.start / SR if made.a_from >= 5 * SR else made.a_from / SR + made.start / SR
    # A is untouched right up to the cut.
    heard_a = click_times(mix[:, 0])
    before = heard_a[heard_a < zero - 0.1]
    grid_a = np.array(a.analysis.beats) - made.a_from / SR + min(5, made.a_from / SR)
    assert len(before) >= 6
    assert np.abs(before[:, None] - grid_a).min(axis=1).max() < 1.5 / SR
    # B lands on a plan beat, and after the join it runs at its own tempo with nothing lost or added.
    heard_b = click_times(mix[:, 1])
    land = zero + (made.land - made.start) / SR
    assert np.abs(heard_b - land).min() < 0.001
    if name in CUTS:  # it isn't stretched, so its first clicks are exact too
        first = heard_b[(heard_b > land - 0.002) & (heard_b < land + 2)]
        assert np.diff(first) == pytest.approx(60 / bpms[1], abs=1.5 / SR)
    alone = zero + (len(made.audio) - made.start) / SR
    after = heard_b[heard_b > alone + 0.05]
    grid_b = np.array(b.analysis.beats) - made.b_to / SR + alone
    assert len(after) >= 10
    assert np.abs(after[:, None] - grid_b).min(axis=1).max() < 1.5 / SR


@pytest.mark.parametrize("bpm_b", [94.0, *(pytest.param(bpm, marks=SLOW) for bpm in (93.0, 98.0, 106.0))])
def test_no_flam_while_two_songs_overlap(bpm_b):
    _, b, ctx, _ = render("bass_swap", 100.0, bpm_b, 4)
    # B on its own, against the plan's beats: A is untouched, so those are A's beats too.
    made = mixdown(REGISTRY["bass_swap"].render(ctx), ctx, b.audio * 0, b.audio)
    heard = click_times(made.audio[:, 1], 0.03)
    beats = np.array([made.tempo.seconds(beat) for beat in range(round(made.plan.tail_end) + 1)])
    error = heard - beats[np.abs(heard[:, None] - beats).argmin(axis=1)]
    assert len(heard) >= 45
    assert np.abs(error[heard < made.end / SR]).max() < 0.001  # while both play
    assert np.abs(error).max() < 0.005  # B alone, ramping back


def test_bass_never_doubles():
    a, b = click_song(100, tone=60, tid=A), click_song(97, tone=60, tid=B)
    ctx, _ = context(a, b, "bass_swap", 4)
    made = mixdown(REGISTRY["bass_swap"].render(ctx), ctx, a.audio, b.audio)
    window = SR // 10
    level = [np.sqrt((made.audio[i : i + window, 0] ** 2).mean()) for i in range(0, made.end, window)]
    assert max(level) < 1.15 * 0.3 / np.sqrt(2)


def test_ramp_back_is_smooth_and_joins_in_phase():
    a, b = click_song(100, tone=200, tid=A), click_song(95, tone=313, tid=B)
    ctx, _ = context(a, b, "bass_swap", 4)
    made = mixdown(REGISTRY["bass_swap"].render(ctx), ctx, a.audio, b.audio)
    mix = join(a, b, made)
    at = min(20 * SR, made.a_from) + len(made.audio)
    # A 313 Hz tone at 0.3 can't move more than this between samples; a click would.
    assert np.abs(np.diff(mix[at - 2 * SR : at + SR, 0])).max() < 0.3 * 2 * np.pi * 313 / SR * 1.1
    level = np.abs(mix[at - SR // 10 : at + SR // 10, 0]).max()
    assert 0.28 < level < 0.32


@SLOW
def test_halftime_songs_blend_on_every_other_beat():
    _, _, ctx, made = render("bass_swap", 140.0, 72.0)
    assert ctx.in_.fold == 0.5 and ctx.gap < 0.03
    a, b = click_times(made.audio[: made.end, 0], 0.1), click_times(made.audio[: made.end, 1], 0.03)
    overlap = b[b < a[-1]]
    assert np.abs(overlap[:, None] - a).min(axis=1).max() < 0.0015


def test_old_song_leaves_before_its_next_line():
    a = click_song(100, channel=0, tid=A, vocals=[(20, 25)])
    b = click_song(98, channel=1, tid=B)
    ctx, _ = context(a, b, "bass_swap", 8)
    line = ctx.out.cue_s + 6 * 4 * 0.6  # bar 6 of 8
    song = click_song(100, channel=0, tid=A, vocals=[(20, 25), (line, line + 5)])
    ctx, _ = context(song, b, "bass_swap", 8)
    made = mixdown(REGISTRY["bass_swap"].render(ctx), ctx, song.audio, b.audio * 0)
    assert click_times(made.audio[: made.end, 0], 0.03)[-1] < line - ctx.out.cue_s


def test_drop_on_4_brings_the_new_song_in_a_beat_early():
    _, _, _, made = render("drop_on_4")
    b = click_times(made.audio[:, 1])
    assert b[0] * SR == pytest.approx(made.land, abs=48)
    assert (made.peak - made.land) / SR == pytest.approx(60 / 95, abs=0.001)


@pytest.mark.parametrize("name", ["drop_on_1", "drop_on_4", "filter_fade"])
def test_old_beat_echoes_over_the_drop(name):
    _, _, _, made = render(name)
    tail = made.audio[made.land :, 0]
    assert np.max(np.abs(tail[:SR])) > 0.02
    assert np.max(np.abs(tail[-SR // 4 :])) < 0.01
    assert any(cue.name == "echo" for _, _, cue in made.cues)


@pytest.mark.parametrize("name", ["drop_on_1", "drop_on_4", "filter_fade"])
def test_incoming_swell_covers_a_silent_last_beat(name):
    a, b, ctx, made = render(name)
    mix = mixdown(made.plan, ctx, np.zeros_like(a.audio), b.audio)
    lead = mix.audio[mix.land - SR // 3 : mix.land - SR // 8, 1]
    assert np.max(np.abs(lead)) > 0.005


def test_echo_repeats_fall_on_half_beats():
    old, new, ctx, made = render("echo_out")
    made = mixdown(made.plan, ctx, old.audio, np.zeros_like(new.audio))  # without the new song's swell
    a = click_times(made.audio[made.start - 480 : made.land, 0], 0.02) - 0.01
    beat = 60 / ctx.out.bpm
    phase = np.abs(a / (beat / 2) - np.round(a / (beat / 2))) * beat / 2
    assert len(a) >= 6
    assert phase.max() < 0.001


def test_a_job_h_move_needs_no_engine_changes():
    """Backspin-style: an audio function on the last beat, a stem-free plan, and an fx cue."""
    from dj.engine.transitions import FxCue

    seen = {}

    def reverse(audio, fx):
        seen["frames"], seen["out"] = len(audio), fx.frames_out
        return audio[::-1][: fx.frames_out]

    a, b = click_song(100, tid=A), click_song(90, tid=B)
    ctx, _ = context(a, b, "drop_on_1", 1)
    plan = RenderPlan(
        clips=(Clip("a", -4, 3, -4), Clip("a", -1, 1, -4, fn=reverse, src_beats=4), Clip("b", 0, 4, 0)),
        tempo=((0, ctx.out.bpm), (0, ctx.in_bpm)), start=-4, land=0, peak=0, end=4, tail_end=4,
        cues=(FxCue("backspin", -1, 1, {"beats": 4.0}),),
    )  # fmt: skip
    made = mixdown(plan, ctx, a.audio, b.audio)
    assert seen == {"frames": round(4 * 0.6 * SR), "out": round(0.6 * SR)}
    at, length, cue = made.cues[0]
    assert (at, length, cue.name) == (round(3 * 0.6 * SR), round(0.6 * SR), "backspin")


def test_out_point_waits_for_the_line_to_finish():
    song = click_song(100, 200, vocals=[(57.0, 60.0), (76.0, 80.0)])
    starts = points.phrase_starts(song.analysis)
    best = points.out_points(song.analysis, 0, 0, 180)
    assert all(not points.cuts_vocal(song.analysis, p.at_s) for p in best)
    assert best[0].at_s in starts
    blocked = [t for t in starts if points.cuts_vocal(song.analysis, t)]
    assert blocked and all(t not in [p.at_s for p in best] for t in blocked)


def test_big_tempo_gaps_are_not_blended():
    ctx, _ = context(click_song(100, tid=A), click_song(115, tid=B), "bass_swap", 16)
    assert "over the 8% blend limit" in (points.why_not_synced(ctx) or "")


def test_drums_that_sit_off_their_grid_are_lined_up():
    a, b = click_song(100, tid=A), click_song(96, tid=B)
    ctx, _ = context(a, b, "bass_swap", 8)
    assert abs(drum_lag_ms(ctx, a.audio, b.audio)) <= 1
    late = np.roll(b.audio, round(0.009 * SR), axis=0)  # hits 9 ms behind the grid
    moved, note = lock_drums(ctx, a.audio, late)
    assert "line up the drums" in note
    assert moved.in_.cue_s - ctx.in_.cue_s == pytest.approx(0.009, abs=0.0012)
    assert lock_drums(ctx, a.audio, b.audio * 0) == (ctx, "")


def test_overlay_hit_and_stem_clip_land_on_the_beat(tmp_path):
    """What job H's risers and acapellas will rely on."""
    riser = np.zeros((SR * 2, 2), np.float32)
    riser[round(1.5 * SR)] = 0.5
    sf.write(tmp_path / "riser.wav", riser, SR, subtype="FLOAT")
    a, b = click_song(100, tid=A), click_song(90, tid=B)
    ctx, _ = context(a, b, "drop_on_1", 1)
    silent = a.audio * 0
    plan = RenderPlan(
        clips=(Clip("a", 0, 8, 0), Clip("a", 2, 4, 4, source="vocals"), Clip("b", 8, 4, 0)),
        tempo=((8, ctx.out.bpm), (8, ctx.in_bpm)), start=0, land=8, peak=8, end=12, tail_end=12,
        overlays=(Overlay(str(tmp_path / "riser.wav"), hit_beat=4, hit_at_s=1.5, start_offset_s=0.25),),
    )  # fmt: skip
    asked = []

    def stems(track_id, name):
        asked.append((track_id, name))
        return a.audio

    made = mixdown(plan, ctx, silent, silent, stems)
    beat = 0.6 * SR
    assert asked == [(A, "vocals")]
    assert click_times(made.audio[:, 0], 0.3) * SR == pytest.approx([beat * n for n in (2, 3, 4, 5)], abs=1.5)
    assert np.flatnonzero(made.audio[round(4 * beat) - 5 : round(4 * beat), 0]).size == 0
    without = mixdown(replace(plan, overlays=()), ctx, silent, silent, stems)
    added = np.flatnonzero(np.abs(made.audio - without.audio)[:, 0] > 0.1)
    assert added.tolist() == [round(4 * beat)]


@pytest.mark.parametrize("name", ["filter_fade", "drop_on_1", "last_line"])
def test_the_echo_carries_no_old_bass(name):
    """The echo is taken after the filter and high-passed, so no old bass rings on under the new one."""
    a, b = click_song(100, tid=A, tone=60.0), click_song(95, tid=B)
    ctx, _ = context(a, b, name, 4)
    made = mixdown(REGISTRY[name].render(ctx), ctx, a.audio, np.zeros_like(b.audio))
    before = np.abs(made.audio[: SR // 4]).max()
    after = np.abs(made.audio[made.land + 480 : made.land + SR]).max()
    assert after < 0.08 * before


@pytest.mark.parametrize("level", [0, 90])
def test_last_line_plays_the_old_drums_over_a_new_song_that_starts_empty(monkeypatch, level):
    from dj.analysis import stems

    a, b = click_song(100, tid=A), click_song(80, tid=B)
    ctx, _ = context(a, b, "last_line", 1)
    ctx = replace(ctx, out=replace(ctx.out, stems=frozenset(stems.NAMES)), exit_beat=1.5)
    monkeypatch.setattr(
        stems, "stem_levels", lambda tid: {"drums": [90 if tid == A else level] * 5000}
    )
    plan = REGISTRY["last_line"].render(ctx)
    under = [c for c in plan.clips if c.deck == "a" and c.source == "drums" and c.at < plan.land]
    assert under[0].at == 1.5 and under[-1].at + under[-1].beats == plan.land  # no gap under the echo
    over = [c for c in plan.clips if c.deck == "a" and c.source == "drums" and c.at == plan.land]
    assert len(over) == (level == 0)
    if over:
        made = mixdown(replace(plan, clips=tuple(over)), ctx, a.audio, b.audio, lambda tid, name: a.audio)
        clicks = click_times(made.audio[:, 0], 0.02)
        beats = (clicks - made.land / SR) / (60 / ctx.in_bpm)
        assert len(clicks) >= 3 and np.abs(beats - np.round(beats)).max() < 0.02
