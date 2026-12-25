"""Each feedback rule has to catch a mix that was broken on purpose, and only that."""

from dataclasses import replace

import numpy as np
import pytest
from singers import context, loader

from dj.engine.fx.drums import Groove
from dj.engine.tempo import TempoMap
from dj.engine.transitions import REGISTRY, Clip, RenderPlan
from dj.engine.transitions.wild.rules import PITCH, _struck, check, facts, layers


def judge(a, b, ctx, plan, name=""):
    heard = layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b))
    return check(plan, ctx, heard, name)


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


def said(problems, deck):
    return [p for p in problems if p.rule == 1 and p.what.startswith(f"{deck} voice cut")]


def test_rule_1_a_cut_inside_a_word(handover):
    a, b, ctx, plan = handover
    i = solo(plan)
    stop = plan.clips[i].at + 4.4  # words last 0.8 of a beat, so this is halfway through one
    broken = swap(plan, i, gain=((stop - 0.04, 1.2), (stop, 0.0)))
    assert said(judge(a, b, ctx, broken), "a")


def test_rule_1_a_late_start_inside_a_word(handover):
    a, b, ctx, plan = handover
    last = max(range(len(plan.clips)), key=lambda i: plan.clips[i].at)
    clip = plan.clips[last]
    broken = swap(plan, last, at=clip.at + 0.4, src=clip.src + 0.4, beats=clip.beats - 0.4)
    assert said(judge(a, b, ctx, broken), "b")


def test_rule_1_a_cut_between_two_words(handover):
    """No word is hit, but the sentence is chopped. Since Dec 24 that is no fault, only a cut in mid-line,
    which costs a normal move points. Sample 8's endings fail because a word is left hanging."""
    a, b, ctx, plan = handover
    i = solo(plan)
    clip = plan.clips[i]
    stop = next(
        x for x in np.arange(clip.at + 2, clip.at + clip.beats, 0.02)
        if a.words.between_words(ctx.out.cue_s + (clip.src + x - clip.at) * 0.6)
        and not a.words.safe(ctx.out.cue_s + (clip.src + x - clip.at) * 0.6, 0.06)
    )  # fmt: skip
    broken = swap(plan, i, gain=((stop - 0.04, 1.2), (stop, 0.0)))
    assert not said(judge(a, b, ctx, broken), "a")
    heard = layers(broken, ctx, a.song.audio, b.song.audio, loader(a, b))
    measured = facts(heard.both, ctx, a.song.audio, b.song.audio, heard.a, "vocal_handover")
    assert measured.mid_line == 1


def test_rule_1_lets_a_hook_word_be_chopped(pair):
    a, b = pair
    ctx = context(a, b, 5)
    plan = REGISTRY["stutter"].render(ctx)
    rolls = [c for c in plan.clips if c.deck == "a" and c.source == "vocals"]
    assert len({round(c.src, 3) for c in rolls}) < len(rolls)  # the same word, again and again
    assert 1 not in rules(judge(a, b, ctx, plan, "stutter"))
    assert 1 in rules(judge(a, b, ctx, plan))  # a move that doesn't declare it may not


@pytest.mark.parametrize(
    ("kind", "gain", "beat", "excused"),
    [("house", 1., 5., True), ("house", 1., 5.5, False), ("house", 1., 5.02, False),
     ("jersey", 1., 6.75, True), ("house", 0., 5., False), ("house", 1., 20., False)],
)  # fmt: skip
def test_only_a_kick_or_clap_on_the_cut_hides_a_click(handover, kind, gain, beat, excused):
    _, _, _, plan = handover
    drums = Clip("a", 4., 8., 4., source="drums", fn=Groove(kind, fill=False), gain=((4., gain),))
    tempo = TempoMap([(0., 120.)])
    assert _struck(replace(plan, clips=(drums,)), tempo, tempo.seconds(beat)) is excused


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


@pytest.mark.parametrize(("name", "limited"), [
    ("vocal_handover", True), ("tempo_jump", True), ("tone_play", True), ("house_flip", True),
    ("beat_repeat", True), ("fake_drop", False), ("reverse_swell", False),
])  # fmt: skip
def test_more_tricks_keep_the_old_level_before_the_drop(data, name, limited):
    from test_moves import play

    from dj.engine.dsp import SR
    from dj.engine.mixdown import mixdown
    from dj.engine.transitions.wild.rules import lost_db, veto

    a, b, ctx, _, plan = play(data, name)
    outgoing = []
    made = mixdown(plan, ctx, a.song.audio, b.song.audio, loader(a, b), outgoing)
    beat = round(60 / made.tempo.bpm(plan.land - 0.5) * SR)
    down = 10 ** ((lost_db(made, a.song.audio) - 6) / 20)
    for part in (made.audio, outgoing[0]):  # 6 dB under the old song: too little to be a hole
        part[made.land - beat : made.land] *= down
    assert lost_db(made, a.song.audio) > 5
    fault = veto(made, ctx, a.song.audio, b.song.audio, outgoing[0], name)
    assert bool(fault and "more than 5 dB" in fault.what) == limited


def test_a_slide_into_a_quiet_opening_is_a_fault(pair):
    """In My Feelings into Mood Swings: no rest anywhere, but 12 beats 10 to 17 dB under the old song."""
    from dj.engine.mixdown import mixdown
    from dj.engine.transitions.wild.rules import holes, veto

    a, b = pair
    ctx = context(a, b, 1)
    plan = REGISTRY["echo_out"].render(ctx)

    def judged(gain):
        new, outgoing = b.song.audio * np.float32(gain), []
        made = mixdown(plan, ctx, a.song.audio, new, loader(a, b), outgoing)
        return holes(made, a.song.audio, new), veto(made, ctx, a.song.audio, new, outgoing[0], "echo_out")

    assert judged(1) == ([], None) and judged(0.5) == ([], None)
    gaps, fault = judged(0.2)
    assert not gaps and "under the old song" in fault.what


@pytest.mark.parametrize(("key", "stems"), [
    ("8A", {"drums", "other"}), ("9A", {"drums", "other"}), ("2A", {"drums"}),
])  # fmt: skip
def test_the_old_melody_is_only_carried_when_the_keys_fit(pair, key, stems):
    a, b = pair
    ctx = replace(context(a, b, 1), carry=2)
    analysis = ctx.in_.analysis
    tuned = analysis.model_copy(update={"key": analysis.key.model_copy(update={"camelot": key})})
    ctx = replace(ctx, in_=replace(ctx.in_, analysis=tuned))
    plan = REGISTRY["drop_on_1"].render(ctx)
    assert {c.source for c in plan.clips if type(c.fn).__name__ == "ChopBeats"} == stems


def filtered(pair, kind, hz, bars):
    """The old song under a filter for some bars before the drop, over nothing else."""
    from dj.engine.mixdown import mixdown
    from dj.engine.transitions import Sweep

    a, b = pair
    ctx = context(a, b, 8)
    land, on = 32.0, 32.0 - 4 * bars
    plan = RenderPlan(
        clips=(Clip("a", 0, land, 0, follow=False, gain=((land - 0.05, 1.0), (land, 0.0)), sweeps=(
            Sweep(kind, ((on, hz),), wet=((on - 0.1, 0.0), (on, 1.0))),) if bars else ()),
            Clip("b", land, 8, 0)),
        tempo=((land, ctx.out.bpm), (land, ctx.in_bpm)), start=0, land=land, peak=land, end=land + 8,
        tail_end=land + 8,
    )  # fmt: skip
    return mixdown(plan, ctx, a.song.audio, b.song.audio, loader(a, b)), a.song.audio, b.song.audio


def test_a_long_fade_without_bass_is_a_fault(pair):
    """14 s of filter with no kick or bass: every single rest was short, so nothing was found."""
    from dj.engine.transitions.wild.rules import losses

    assert losses(*filtered(pair, "hpf", 100, 0)) == []
    assert any("below 150 Hz lost" in p.what for p in losses(*filtered(pair, "hpf", 600, 6)))
    assert losses(*filtered(pair, "hpf", 600, 1)) == []  # a bar of it is a build


def test_a_hole_the_bass_hides_is_a_fault(pair):
    """27 dB gone above 300 Hz for a second while the bass played on."""
    from dj.engine.transitions.wild.rules import losses

    found = losses(*filtered(pair, "lpf", 60, 1))
    assert any("missing from the old song above 300 Hz" in p.what for p in found)


def held_back(pair, stems):
    """The new song without its voice for two bars after the drop: only these stems, then all of it."""
    from dj.engine.mixdown import mixdown

    a, b = pair
    ctx, land = context(a, b, 8), 16.0
    beds = [Clip("b", land, 8, 0, source=stem) for stem in stems]
    plan = RenderPlan(
        clips=(Clip("a", 0, land, 0, follow=False), *beds, Clip("b", land + 8, 8, 8)),
        tempo=((land, ctx.out.bpm), (land, ctx.in_bpm)), start=0, land=land, peak=land, end=land + 8,
        tail_end=land + 16,
    )  # fmt: skip
    return mixdown(plan, ctx, a.song.audio, b.song.audio, loader(a, b)), a.song.audio, b.song.audio


def test_a_voice_held_back_over_a_thin_beat_is_a_fault(pair):
    """The Box came in without its voice, and for 2 s there was next to nothing left, 13 dB down."""
    from dj.engine.transitions.wild.rules import losses

    assert losses(*held_back(pair, ("drums", "bass", "other"))) == []
    found = losses(*held_back(pair, ("bass",)))
    assert any("after the drop" in p.what and "above 300 Hz" in p.what for p in found)


@pytest.mark.parametrize("own_rest", [False, True])
def test_a_muted_voice_may_not_uncover_a_silence(pair, own_rest):
    """Die Hard rests, its next line fills the rest, and that line was muted: 0.5 s of nothing, 5 s before
    the drop, where holes() doesn't look any more."""
    from dj.engine.dsp import SR
    from dj.engine.transitions.wild.rules import holes, silences

    a, b = pair
    ctx = context(a, b, 8)
    plan = RenderPlan(
        clips=(Clip("a", 0, 32, 0), Clip("b", 32, 24, 0)), tempo=((32, ctx.out.bpm), (32, ctx.in_bpm)),
        start=0, land=32, peak=32, end=40, tail_end=56,
    )  # fmt: skip
    made = layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b)).both
    old, new = a.song.audio.copy(), b.song.audio.copy()
    assert silences(made, old, new) == []
    size = round(0.5 * SR)
    early, late = round(made.land * 0.5), made.land + round(8 * SR)
    for at in (early, late):
        made.audio[at : at + size] = 0
        made.audio[at + size // 2 : at + size // 2 + 480] = 0.1  # a single tick is no music
    if own_rest:  # the songs are silent there too, for the whole of it
        old[made.a_from + early : made.a_from + early + size] = 0
        at = made.b_to - len(made.audio) + late
        new[at : at + size] = 0
    found = silences(made, old, new)
    assert holes(made, old, new) == []
    assert (found == []) if own_rest else sorted({round(p.beat) < 32 for p in found}) == [False, True]
    assert all(p.beat > 32 for p in silences(made, old, new, before=False))


def test_a_dip_just_before_the_drop_is_a_fault(pair):
    """Rack City's own breakdown is 10 dB down, and the filter took 9 more."""
    from dj.engine.dsp import SR
    from dj.engine.transitions.wild.rules import sag_db

    a, b = pair
    ctx = context(a, b, 4)
    plan = REGISTRY["echo_out"].render(ctx)
    made = layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b)).both
    assert sag_db(made, a.song.audio) < 4
    beat = round(60 / ctx.out.bpm * SR)
    for beats in (6, 1.5):
        dip = replace(made, audio=made.audio.copy())
        dip.audio[made.land - round(beats * beat) : made.land] *= 0.25
        old = a.song.audio.copy()
        if beats == 6:  # the start of it comes before the mix
            old[made.a_from + made.land - 6 * beat : made.a_from + made.land] *= 0.25
        assert sag_db(dip, old) > 8


def test_a_breakdown_only_fails_if_the_mix_deepens_it(pair):
    from dj.engine.dsp import SR
    from dj.engine.mixdown import mixdown
    from dj.engine.transitions.wild.rules import sag_db, veto

    a, b = pair
    ctx = context(a, b, 1)
    old, new = a.song.audio.copy(), b.song.audio
    outgoing = []
    made = mixdown(REGISTRY["echo_out"].render(ctx), ctx, old, new, loader(a, b), outgoing)
    bar = round(4 * 60 / ctx.out.bpm * SR)
    end = made.a_from + made.land
    old[end - bar : end] *= 0.3
    last = slice(made.land - bar, made.land)
    # Use the original breakdown in the mix, then fade it another 3 dB.
    made.audio[last] = outgoing[0][last] = old[end - bar : end]
    assert sag_db(made, old) > 9
    assert veto(made, ctx, old, new, outgoing[0], "echo_out") is None
    for audio in (made.audio, outgoing[0]):
        audio[last] *= 0.7
    fault = veto(made, ctx, old, new, outgoing[0], "filter_fade")
    assert fault and fault.old and "sinks" in fault.what


def test_a_roll_after_one_quiet_bar(data):
    from test_moves import play

    from dj.engine.dsp import SR
    from dj.engine.transitions.wild.rules import roll_db

    a, b, ctx, settings, plan = play(data, "beat_repeat")
    made = layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b)).both
    begin = settings["land"] - settings["roll"]
    at = round((made.tempo.seconds(begin) - made.tempo.seconds(plan.start)) * SR)
    bar = round(4 * 60 / ctx.out.bpm * SR)
    assert at >= bar
    made.audio[at - bar : at] *= 0.2
    full, bass = roll_db(made, a.song.audio, begin)
    assert full > 6 and bass > 9


def test_a_roll_stays_near_the_music_before_it(data):
    from test_moves import play

    from dj.engine.dsp import SR
    from dj.engine.transitions.wild.rules import ROLL_DB, roll_db

    a, b, ctx, settings, plan = play(data, "beat_repeat")
    made = layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b)).both
    begin = settings["land"] - settings["roll"]
    assert roll_db(made, a.song.audio, begin)[0] < 3
    at = round((made.tempo.seconds(begin) - made.tempo.seconds(plan.start)) * SR)
    made.audio[at : made.land] *= 2.5
    assert min(roll_db(made, a.song.audio, begin)) > ROLL_DB


def test_a_last_beat_that_falls_away_is_a_fault_of_the_old_song(pair):
    """goosebumps lost 10 dB over its last 0.65 s."""
    from dj.engine.dsp import SR
    from dj.engine.mixdown import mixdown
    from dj.engine.transitions.wild.rules import veto

    a, b = pair
    ctx = context(a, b, 1)
    outgoing = []
    made = mixdown(REGISTRY["echo_out"].render(ctx), ctx, a.song.audio, b.song.audio, loader(a, b), outgoing)
    assert veto(made, ctx, a.song.audio, b.song.audio, outgoing[0], "echo_out") is None
    last = slice(made.land - round(60 / ctx.out.bpm * SR), made.land)
    for part in (made.audio, outgoing[0]):
        part[last] *= 0.3
    fault = veto(made, ctx, a.song.audio, b.song.audio, outgoing[0], "echo_out")
    assert fault.old and np.isfinite(fault.weight)


def test_a_short_stop_of_the_song_itself_is_no_hole(pair):
    """Every way out of some songs was refused for a 0.4 s stop that belongs to their beat."""
    assert ducked(pair, 0.7, original=True, early=5) == []
    assert ducked(pair, 0.7, early=5)  # the mix alone made this one
    assert ducked(pair, 0.7, original=True, early=0.3)  # and this one is right on the drop
    assert ducked(pair, 0.7, original=True, early=0.7)  # it ends on the drop, which is no better


def test_a_climb_keeps_its_level_and_its_kick(data):
    """tempo_jump into Yeah! lost 6 dB and its bass over the last 4 s."""
    from test_moves import play

    from dj.engine.dsp import SR
    from dj.engine.mixdown import mixdown
    from dj.engine.transitions.wild.rules import BUILD_DB, build_db, veto

    a, b, ctx, settings, plan = play(data, "tempo_jump")
    outgoing = []
    made = mixdown(plan, ctx, a.song.audio, b.song.audio, loader(a, b), outgoing)
    full, _, last = build_db(made, a.song.audio, settings["climb"])
    assert full < 2 and last < 3
    end = slice(made.land - 4 * SR, made.land)
    for part in (made.audio, outgoing[0]):
        part[end] *= 0.66  # under 4 dB: less than any other rule minds
    full, _, last = build_db(made, a.song.audio, settings["climb"])
    assert full > BUILD_DB
    assert "the build loses" in veto(made, ctx, a.song.audio, b.song.audio, outgoing[0], "tempo_jump").what
