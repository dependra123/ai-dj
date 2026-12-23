"""Each feedback rule has to catch a mix that was broken on purpose, and only that."""

from dataclasses import replace

import numpy as np
import pytest
from singers import context, loader

from dj.engine.transitions import REGISTRY, Clip, RenderPlan
from dj.engine.transitions.wild.rules import PITCH, check, layers


def judge(a, b, ctx, plan):
    heard = layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b))
    return check(plan, ctx, heard)


def rules(problems):
    return {p.rule for p in problems}


@pytest.fixture
def pair(data):
    a, new = data
    return a, new[95.0]


@pytest.fixture
def handover(pair):
    a, b = pair
    move = REGISTRY["vocal_handover"]
    ctx = context(a, b, move.min_bars)
    plan = move.render(ctx)
    assert judge(a, b, ctx, plan) == []
    return a, b, ctx, plan


def solo(plan):
    """Index of the clip where the old voice sings on its own."""
    return next(i for i, c in enumerate(plan.clips) if c.deck == "a" and c.source == "vocals")


def swap(plan, index, **changes):
    clips = list(plan.clips)
    clips[index] = replace(clips[index], **changes)
    return replace(plan, clips=tuple(clips))


def test_rule_1_a_cut_inside_a_word(handover):
    a, b, ctx, plan = handover
    i = solo(plan)
    stop = plan.clips[i].at + 4.4  # words last 0.8 of a beat, so this is halfway through one
    broken = swap(plan, i, gain=((stop - 0.04, 1.2), (stop, 0.0)))
    assert any(p.rule == 1 and "a stops before its sentence ends" in p.what for p in judge(a, b, ctx, broken))


def test_rule_1_a_late_start_inside_a_word(handover):
    a, b, ctx, plan = handover
    last = max(range(len(plan.clips)), key=lambda i: plan.clips[i].at)
    clip = plan.clips[last]
    broken = swap(plan, last, at=clip.at + 0.4, src=clip.src + 0.4, beats=clip.beats - 0.4)
    assert any(p.rule == 1 and "b starts without a breath" in p.what for p in judge(a, b, ctx, broken))


def test_rule_1_a_cut_between_two_words(handover):
    """No word is hit, but the sentence is chopped. That is what sample 8 got wrong nine times."""
    a, b, ctx, plan = handover
    i = solo(plan)
    clip = plan.clips[i]
    stop = next(
        x for x in np.arange(clip.at + 2, clip.at + clip.beats, 0.02)
        if a.words.between_words(ctx.out.cue_s + (clip.src + x - clip.at) * 0.6)
        and not a.words.safe(ctx.out.cue_s + (clip.src + x - clip.at) * 0.6, 0.06)
    )  # fmt: skip
    broken = swap(plan, i, gain=((stop - 0.04, 1.2), (stop, 0.0)))
    assert any(p.rule == 1 and "a stops before its sentence ends" in p.what for p in judge(a, b, ctx, broken))


def test_rule_1_lets_a_hook_word_be_chopped(pair):
    a, b = pair
    ctx = context(a, b, 5)
    plan = REGISTRY["stutter"].render(ctx)
    rolls = [c for c in plan.clips if c.deck == "a" and c.source == "vocals"]
    assert len({round(c.src, 3) for c in rolls}) < len(rolls)  # the same word, again and again
    assert 1 not in rules(judge(a, b, ctx, plan))


def test_natural_pitch_nothing_is_shifted(handover):
    a, b, ctx, plan = handover
    broken = swap(plan, solo(plan), semitones=2.0)
    assert any(p.rule == PITCH and "shifted" in p.what for p in judge(a, b, ctx, broken))


@pytest.mark.parametrize("other", ["key", "tune"])
def test_natural_pitch_a_voice_over_music_it_does_not_fit(data, handover, other):
    a, _, _, plan = handover
    b = data[1][other]
    ctx = context(a, b, REGISTRY["vocal_handover"].min_bars)
    assert any(p.rule == PITCH and "doesn't fit" in p.what for p in judge(a, b, ctx, plan))


def test_rules_2_and_8_a_bare_hard_cut(pair):
    a, b = pair
    ctx = context(a, b, 4)
    plan = RenderPlan(
        clips=(Clip("a", 0, 15, 0), Clip("b", 15, 9, -1)), tempo=((15, ctx.out.bpm), (15, ctx.in_bpm)),
        start=0, land=15, peak=15, end=24, tail_end=24,
    )  # fmt: skip
    assert {2, 8} <= rules(judge(a, b, ctx, plan))


def test_rule_3_two_basslines(pair):
    a, b = pair
    ctx = context(a, b, 8)
    plan = REGISTRY["bass_swap"].render(ctx)
    broken = replace(plan, clips=tuple(replace(c, low_db=None) for c in plan.clips))
    assert 3 in rules(judge(a, b, ctx, broken))


def test_rule_7_two_voices_at_once(handover):
    a, b, ctx, plan = handover
    beds = [
        i for i, c in enumerate(plan.clips) if c.deck == "b" and c.source == "other" and c.at == plan.land
    ]
    broken = swap(plan, beds[0], source="mix")
    assert any(p.rule == 7 and "both voices" in p.what for p in judge(a, b, ctx, broken))


def test_rule_7_no_echo_on_the_last_word(handover):
    a, b, ctx, plan = handover
    broken = swap(plan, solo(plan), echo=None)
    assert any(p.rule == 7 and "no echo" in p.what for p in judge(a, b, ctx, broken))


def test_rule_8_everything_leaves_under_a_quiet_entry(pair):
    """Sample 6 at 1:03: bass and voice stop as the instrument comes in, filtered."""
    a, b = pair
    ctx = context(a, b, 8)
    plan = RenderPlan(
        clips=(
            Clip("a", 0, 6.45, 0), Clip("a", 6.45, 4, 6.45, source="drums", gain=((6, 0.3),)),
            Clip("b", 6, 2, 30, source="other", gain=((6, 0.15),)), Clip("b", 8, 16, 0),
        ),
        tempo=((8, ctx.out.bpm), (8, ctx.in_bpm)), start=0, land=8, peak=8, end=16, tail_end=24,
    )  # fmt: skip
    said = [p.what for p in judge(a, b, ctx, plan) if p.rule == 8]
    assert any("dip" in what for what in said)
    assert any("leave together" in what for what in said)


def test_rule_8_silence(pair):
    a, b = pair
    ctx = context(a, b, 4)
    plan = RenderPlan(
        clips=(Clip("a", 0, 14.4, 0), Clip("b", 16, 8, 0)), tempo=((16, ctx.out.bpm), (16, ctx.in_bpm)),
        start=0, land=16, peak=16, end=24, tail_end=24,
    )  # fmt: skip
    assert any(p.rule == 8 and "music stops" in p.what for p in judge(a, b, ctx, plan))


def test_rule_9_a_voice_that_is_not_there(handover):
    a, b, ctx, plan = handover
    pause = next(
        x.end + 0.1 for x, y in zip(a.words.lines, a.words.lines[1:], strict=False)
        if x.start > ctx.out.cue_s and y.start - x.end > 1.5
    )  # fmt: skip
    src = (pause - ctx.out.cue_s) * ctx.out.bpm / 60
    extra = Clip("a", plan.land + 2, 1.5, src, source="vocals")
    assert 9 in rules(judge(a, b, ctx, replace(plan, clips=(*plan.clips, extra))))


def test_an_untouched_song_is_clean(pair):
    a, b = pair
    ctx = context(a, b, 4)
    heard = layers(REGISTRY["title_echo"].render(ctx), ctx, a.song.audio, b.song.audio, loader(a, b))
    assert np.isfinite(heard.both.audio).all()


@pytest.mark.parametrize("unread", ["a", "b"])
def test_a_song_without_lyrics_is_not_a_pass(handover, monkeypatch, unread):
    from dj.analysis import lyrics

    a, b, ctx, plan = handover
    missing = (a if unread == "a" else b).song.id
    read = lyrics.load
    monkeypatch.setattr(lyrics, "load", lambda tid: None if tid == missing else read(tid))
    found = [p.what for p in judge(a, b, ctx, plan)]
    assert any("can't check" in what and missing in what for what in found)


def ducked(pair, beats, high_only=False, original=False, early=1.5):
    """A steady mix with a gap from `early` beats before the change. Returns the holes found in it."""
    from scipy.signal import butter, sosfiltfilt

    from dj.engine.dsp import SR
    from dj.engine.transitions.wild.rules import holes

    a, b = pair
    ctx = context(a, b, 4)
    plan = RenderPlan(
        clips=(Clip("a", 0, 16, 0), Clip("b", 16, 8, 0)), tempo=((16, ctx.out.bpm), (16, ctx.in_bpm)),
        start=0, land=16, peak=16, end=24, tail_end=24,
    )  # fmt: skip
    made = layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b)).both
    old, new = a.song.audio.copy(), b.song.audio
    beat = 60 / ctx.out.bpm
    first = made.land - round(early * beat * SR)
    gap = slice(first, first + round(beats * beat * SR))
    low = sosfiltfilt(butter(4, 200, fs=SR, output="sos"), made.audio, axis=0)
    made.audio[gap] = low[gap] if high_only else 0
    if original:
        old[made.a_from + gap.start : made.a_from + gap.stop] = 0
    return [p.what for p in holes(made, old, new)]


def test_nothing_drops_out_for_more_than_half_a_beat(pair):
    assert any("full hole" in what for what in ducked(pair, 0.7))
    assert ducked(pair, 0.4) == []
    assert ducked(pair, 0) == []


def test_a_gap_only_a_phone_would_show_counts_too(pair):
    found = ducked(pair, 0.7, high_only=True)
    assert found and all("above 300 Hz" in what for what in found)


def test_a_rest_the_song_has_itself_is_a_hole_beside_a_change(pair):
    """DIE TRYING stops for 2 s by itself, and a fade rode right through it into the drop."""
    assert any("full hole" in what for what in ducked(pair, 3.3, original=True))


def test_a_rest_as_long_as_the_whole_look_back_is_still_a_hole(pair):
    assert any("full hole" in what for what in ducked(pair, 9, original=True, early=9))


def test_a_trick_may_not_take_the_old_song_away(pair):
    from dj.engine.mixdown import mixdown
    from dj.engine.transitions.wild.rules import lost_db

    a, b = pair
    ctx = context(a, b, 8)
    plan = REGISTRY["vinyl_brake"].render(ctx)
    early = [c for c in plan.clips if c.deck == "a" and c.at < plan.land - 1 - 1e-6 and c.source != "vocals"]
    cut = replace(plan, clips=(
        *(replace(c, beats=min(c.beats, plan.land - 1 - c.at)) for c in early),
        *(c for c in plan.clips if c.deck == "b" and c.at >= plan.land),
    ))  # fmt: skip
    made = [mixdown(p, ctx, a.song.audio, b.song.audio, loader(a, b)) for p in (plan, cut)]
    lost = [lost_db(one, a.song.audio) for one in made]
    assert lost[0] < 5 < lost[1]
