"""Every check has to catch a mix that was broken on purpose, and let the whole one through."""

from dataclasses import replace

import numpy as np
import pytest
from singers import context, loader

from dj.engine.dsp import SR
from dj.engine.mixdown import mixdown
from dj.engine.transitions import REGISTRY, Clip, RenderPlan
from dj.engine.transitions.wild import rules
from dj.mixplan import checks
from dj.mixplan.checks import NAMES, judge
from dj.mixplan.recipe import Replayed


def verdict(a, b, ctx, plan, name="vocal_handover"):
    outgoing = []
    made = mixdown(plan, ctx, a.song.audio, b.song.audio, loader(a, b), outgoing)
    found = judge(name, Replayed(ctx, made, outgoing[0]), a.song, b.song)
    assert tuple(check.name for check in found.checks) == NAMES
    return found


def failed(*args, **more):
    return {check.name for check in verdict(*args, **more).checks if not check.ok}


@pytest.fixture(scope="module")
def whole(_world):
    a, b = _world.old, _world.new
    move = REGISTRY["vocal_handover"]
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DJ_DATA_DIR", str(_world.data))
        ctx = context(a, b, move.min_bars)
        plan = move.render(ctx)
        assert verdict(a, b, ctx, plan).failed == ""
    return a, b, ctx, plan


def solo(plan):
    return next(i for i, c in enumerate(plan.clips) if c.deck == "a" and c.source == "vocals")


def swap(plan, index, **changes):
    clips = list(plan.clips)
    clips[index] = replace(clips[index], **changes)
    return replace(plan, clips=tuple(clips))


def later(plan, beats):
    """The new song played from another place in its file, everything else the same."""
    return replace(plan, clips=tuple(
        replace(c, src=c.src + beats) if c.deck == "b" and c.fn is None else c for c in plan.clips
    ))  # fmt: skip


def test_cut_word(whole):
    a, b, ctx, plan = whole
    i = solo(plan)
    stop = plan.clips[i].at + 4.4  # halfway through a word
    assert "cut_word" in failed(a, b, ctx, swap(plan, i, gain=((stop - 0.04, 1.2), (stop, 0.0))))


def test_silent_voice(whole):
    a, b, ctx, plan = whole
    lines = a.words.lines
    pause = next(
        x.end + 0.1 for x, y in zip(lines, lines[1:], strict=False)
        if x.start > ctx.out.cue_s and y.start - x.end > 1.5
    )  # fmt: skip
    src = (pause - ctx.out.cue_s) * ctx.out.bpm / 60
    extra = Clip("a", plan.land + 2, 1.5, src, source="vocals")
    assert "silent_voice" in failed(a, b, ctx, replace(plan, clips=(*plan.clips, extra)))


def test_hole(world):
    a, b = world.old, world.new
    ctx = context(a, b, 4)
    plan = RenderPlan(
        clips=(Clip("a", 0, 14.4, 0), Clip("b", 16, 8, 0)), tempo=((16, ctx.out.bpm), (16, ctx.in_bpm)),
        start=0, land=16, peak=16, end=24, tail_end=24,
    )  # fmt: skip
    found = verdict(a, b, ctx, plan)
    hole = next(check for check in found.checks if check.name == "hole")
    assert not hole.ok and hole.value > 0.3


def test_hole_counts_a_level_jump(whole):
    a, b, ctx, plan = whole
    quiet = replace(plan, clips=tuple(
        replace(c, gain=tuple((at, 0.2 * level) for at, level in c.gain)) if c.deck == "b" else c
        for c in plan.clips
    ))  # fmt: skip
    note = next(c.note for c in verdict(a, b, ctx, quiet).checks if c.name == "hole")
    assert "step" in note


def test_two_bars_of_late_drums_fail_even_when_the_song_recovers(whole):
    a, b, ctx, plan = whole
    clips = tuple(
        replace(c, src=c.src - 0.04 * ctx.in_.bpm / 60) if c.deck == "b" and c.source == "drums" else c
        for c in plan.clips
    )
    result = verdict(a, b, ctx, replace(plan, clips=clips))
    assert "deck b is +40 ms off its own beat" in result.failed


def test_off_grid_lands_on_the_wrong_beat_of_the_bar(whole):
    a, b, ctx, plan = whole
    note = next(c.note for c in verdict(a, b, ctx, later(plan, 1.0)).checks if c.name == "off_grid")
    assert "bar line" in note


def test_off_grid_slows_down_and_starts_again(fade, world):
    ctx, heard = fade
    plan = heard.both.plan
    dip = ((0.0, ctx.out.bpm), (plan.land - 4, 0.8 * ctx.out.bpm), (plan.land, ctx.in_bpm))
    made = replace(heard.both, plan=replace(plan, tempo=dip))
    _, notes = checks._off_grid(heard, Replayed(ctx, made, heard.a), world.old.song, world.new.song)
    assert any("comes back" in note for note in notes)


def test_key_clash(whole, world):
    a, _, _, plan = whole
    ctx = context(a, world.clash, REGISTRY["vocal_handover"].min_bars)
    assert "key_clash" in failed(a, world.clash, ctx, plan)


def test_key_clash_counts_a_shifted_song(whole):
    a, b, ctx, plan = whole
    assert "key_clash" in failed(a, b, ctx, swap(plan, solo(plan), semitones=2.0))


def test_two_voices(whole):
    a, b, ctx, plan = whole
    bed = next(
        i for i, c in enumerate(plan.clips) if c.deck == "b" and c.source == "other" and c.at == plan.land
    )
    assert "two_voices" in failed(a, b, ctx, swap(plan, bed, source="mix"))


def test_clipping(fade):
    _, heard = fade
    over, notes = checks._clipping(replace(heard, both=replace(heard.both, audio=heard.both.audio * 5)))
    assert notes and over > 3


def test_nothing_measurable_is_no_pass(whole, monkeypatch):
    from dj.analysis import lyrics

    a, b, ctx, plan = whole
    monkeypatch.setattr(lyrics, "load", lambda tid: None)
    checks = {check.name: check for check in verdict(a, b, ctx, plan).checks}
    for name in ("cut_word", "silent_voice", "two_voices"):
        assert not checks[name].ok and checks[name].value is None and "can't" in checks[name].note


def test_no_drums_after_the_landing_is_no_pass(fade, world):
    ctx, heard = fade
    flat = replace(world.new.song, audio=np.zeros_like(world.new.song.audio))
    played = Replayed(ctx, heard.both, heard.a)
    offset, notes = checks._off_grid(replace(heard, b=np.zeros_like(heard.b)), played, world.old.song, flat)
    assert offset is None and any("can't be measured" in note for note in notes)


@pytest.fixture(scope="module")
def fade(_world):
    a, b = _world.old, _world.new
    ctx = context(a, b, 2)
    plan = REGISTRY["filter_fade"].render(ctx)
    heard = rules.layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b))
    return ctx, heard


def test_only_source_sample_zero_can_start_inside_the_first_word(world, monkeypatch):
    from dj.analysis import lyrics

    a, b = world.old, world.new
    ctx = context(a, b, 2)
    # Put the first voice observation strictly inside the first 10 ms frame.
    ctx = replace(ctx, out=replace(ctx.out, bpm=100.01))
    voice = lyrics.Lyrics.model_validate({**b.words.model_dump(),
        "voice": [100] * 60 + b.words.voice[60:],
        "words": [b.words.words[0].model_copy(update={"start": 0.0}), *b.words.words[1:]],
    })
    monkeypatch.setattr(lyrics, "load", lambda tid: voice if tid == b.song.id else a.words)
    for cue, src in ((0, 0), (0.04, 0), (0, 1 / SR)):
        trial = replace(ctx, in_=replace(ctx.in_, cue_s=cue))
        plan = REGISTRY["filter_fade"].render(trial)
        first = next(i for i, c in enumerate(plan.clips) if c.deck == "b" and not c.fn)
        plan = swap(plan, first, src=src * trial.in_.bpm / 60)
        sung = rules._look(plan, trial.in_, "b", voice)
        edge = rules._edges(sung, voice, plan, "b", 60 / trial.in_.bpm)[0]
        made = mixdown(plan, trial, a.song.audio, b.song.audio, loader(a, b))
        played = Replayed(trial, made, made.audio)
        assert checks._starts_with_the_file(edge, played) == (cue == src == 0)
        renamed = replace(edge, what="changed wording")
        assert checks._starts_with_the_file(renamed, played) == (cue == src == 0)


def test_last_line_rejects_either_cue_one_bar_off_phrase(world):
    a, b = world.old, world.new
    ctx = context(a, b, 1)
    plan = REGISTRY["last_line"].render(ctx)
    heard = rules.layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b))
    for key, side in (("out", ctx.out), ("in_", ctx.in_)):
        wrong = replace(side, cue_s=side.analysis.downbeats[9])
        played = Replayed(replace(ctx, **{key: wrong}), heard.both, heard.a)
        _, notes = checks._off_grid(heard, played, a.song, b.song)
        assert any("phrase start" in note for note in notes)


def test_unmeasurable_outgoing_drums_fail(fade, world):
    ctx, heard = fade
    old = replace(world.old.song, audio=np.zeros_like(world.old.song.audio))
    played = Replayed(ctx, heard.both, heard.a)
    offset, notes = checks._off_grid(heard, played, old, world.new.song)
    assert offset is None and any("can't be measured" in note for note in notes)


def test_a_late_bar_in_the_song_itself_is_its_own_rhythm(fade, world):
    ctx, heard = fade
    made, new = heard.both, world.new.song
    audio = new.audio.copy()
    end = made.b_to + round(32 * SR * 60 / ctx.in_bpm)
    start = end - round(4 * SR * 60 / ctx.in_bpm) - SR // 100
    audio[start:end] = np.roll(audio[start:end], round(0.04 * SR), axis=0)
    _, notes = checks._off_grid(
        heard, Replayed(ctx, made, heard.a), world.old.song, replace(new, audio=audio)
    )
    assert not notes


# --- each song against itself ---


def rough(one, seed, late_ms=30.0, swing=0.12):
    """The same song with a drummer: late snares, swung hats, rushed fills and a hissing voice on top."""
    dice, song = np.random.default_rng(seed), one.song
    beat, size = 60 / song.analysis.bpm, len(song.audio)
    drums = np.zeros(size + SR, np.float32)

    def hit(at, level, seconds):
        n = np.arange(round(0.12 * SR))
        burst = level * dice.normal(0, 1, len(n)) * np.exp(-n / (seconds * SR))
        i = max(0, round(at * SR))
        drums[i : i + len(n)] += burst.astype(np.float32)

    for i, at in enumerate(song.analysis.beats[:-1]):
        snare = i % 2 == 1
        hit(at + (late_ms / 1000 if snare else 0), 0.25 if snare else 0.3, 0.02)
        hit(at + (0.5 + swing) * beat, dice.uniform(0.05, 0.12), 0.008)
        if i % 16 == 15:
            for k in range(1, 4):
                hit(at + k * beat / 4 - 0.025, dice.uniform(0.15, 0.3), 0.012)
    voice = one.stems["vocals"].sum(axis=1)
    hiss = 0.06 * dice.normal(0, 1, size) * (np.abs(voice) > 0.01)  # consonants, in the drums' own band
    both = np.repeat(drums[:size, None], 2, axis=1)
    stems = {
        **one.stems, "drums": both,
        "vocals": one.stems["vocals"] + hiss.astype(np.float32)[:, None],
    }  # fmt: skip
    return replace(one, song=replace(song, audio=sum(stems.values()).astype(np.float32)), stems=stems)


@pytest.fixture(scope="module")
def drummers(_world):
    """A long blend at a moving tempo: the old song loops its last bar, the new one comes in stretched."""
    a, b = rough(_world.old, 1), rough(_world.new, 2, late_ms=-25.0, swing=0.08)
    ctx = context(a, b, 8)
    bpm = ctx.out.bpm, ctx.in_.bpm
    plan = RenderPlan(
        clips=(
            Clip("a", 0, 20, 0),
            *(Clip("a", at, 4, 16, "drums") for at in (20, 24, 28)),
            Clip("b", 16, 16, -16, "drums"), Clip("b", 32, 16, 0),
        ),
        tempo=((0, bpm[0]), (12, bpm[0]), (28, bpm[1])), start=0, land=32, peak=32, end=48, tail_end=48,
    )  # fmt: skip
    outgoing = []
    made = mixdown(plan, ctx, a.song.audio, b.song.audio, loader(a, b), outgoing)
    size = len(made.audio)
    from dj.engine.stretch import slice_padded

    heard = rules.Layers(
        made, outgoing[0], made.audio - outgoing[0], slice_padded(a.song.audio, made.a_from, size),
        slice_padded(b.song.audio, made.b_to - size, size), (a.song.audio, b.song.audio),
    )  # fmt: skip
    return a, b, ctx, heard


def off_grid(drummers, heard):
    a, b, ctx, _ = drummers
    return checks._off_grid(heard, Replayed(ctx, heard.both, heard.a), a.song, b.song)[1]


def moved(heard, deck, first, last, ms):
    """One deck of the finished mix, late by this much between two beats."""
    made = heard.both
    zero = made.tempo.seconds(made.plan.start)
    i, j = (round((made.tempo.seconds(x) - zero) * SR) for x in (first, last))
    by = round(ms / 1000 * SR)
    audio = getattr(heard, deck).copy()
    pad = np.pad(audio, ((SR, SR), (0, 0)))
    audio[i:j] = pad[SR + i - by : SR + j - by]
    return replace(heard, **{deck: audio})


def test_swing_fills_loops_and_a_changing_tempo_pass(drummers):
    _, _, ctx, heard = drummers
    assert off_grid(drummers, heard) == []
    # Not because nothing was measured: both decks have bars before the landing, the loops and the ramp too.
    a, b, *_ = drummers
    for deck, side, song, least in (("a", ctx.out, a.song, 12), ("b", ctx.in_, b.song, 12)):
        lags = checks._lags(heard.both, getattr(heard, deck), checks._reference(
            heard.both, deck, side, song.audio))  # fmt: skip
        assert len(lags) >= least and max(map(abs, lags.values())) <= 5


@pytest.mark.parametrize("ms", [25, 40, 60, 80, -25, -40, -60, -80])
def test_shifted_drums_fail_wherever_they_are(drummers, ms):
    *_, heard = drummers
    # The old song's loop, the new one while it is stretched, and the new one after the landing.
    for deck, first, last in (("a", 20, 28), ("b", 18, 26), ("b", 32, 40)):
        notes = off_grid(drummers, moved(heard, deck, first, last, ms))
        assert any(f"deck {deck} hits move" in note for note in notes), (deck, first, notes)


@pytest.mark.parametrize("ms", [25, 40, 60, 80, -25, -40, -60, -80])
def test_a_clip_planned_off_its_own_beat_fails(drummers, ms):
    _, _, ctx, heard = drummers
    plan = heard.both.plan
    for index, side in ((1, ctx.out), (4, ctx.in_), (5, ctx.in_)):
        by = ms / 60_000 * side.bpm
        clip = plan.clips[index]
        late = replace(heard.both, plan=swap(plan, index, src=clip.src - by))
        misses = checks._displaced(late, clip.deck, side)
        assert [beat for beat, _ in misses] == [clip.at] and misses[0][1] == pytest.approx(-ms, abs=6)
    assert checks._displaced(heard.both, "a", ctx.out) == checks._displaced(heard.both, "b", ctx.in_) == []


def test_two_songs_apart_fail_though_each_is_nearly_right(drummers):
    *_, heard = drummers
    both = moved(moved(heard, "a", 20, 28, 15), "b", 20, 28, -15)
    assert off_grid(drummers, both) == ["both songs' drums are out of time within a bar"]


def test_beats_that_do_not_meet_at_the_landing_fail(drummers):
    """The new song 40 ms late as a whole. It agrees with itself, so only the old one can tell."""
    a, b, ctx, heard = drummers
    late = replace(heard, b=np.roll(heard.b, round(0.04 * SR), axis=0))
    song = replace(b.song, audio=np.roll(b.song.audio, round(0.04 * SR), axis=0))
    _, notes = checks._off_grid(late, Replayed(ctx, heard.both, heard.a), a.song, song)
    assert len(notes) == 1 and "over the landing" in notes[0]


@pytest.mark.parametrize("ms", [25, 40, 60, 80, -25, -40, -60, -80])
def test_a_song_cued_off_its_beat_fails(drummers, ms):
    """Everything of the new song moves together, and only the exact place of the cue is wrong."""
    a, b, ctx, heard = drummers
    plan = later(heard.both.plan, -ms / 60_000 * ctx.in_.bpm)
    layers = rules.layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b))
    notes = off_grid(drummers, layers)
    assert len(notes) == 1 and "over the landing" in notes[0]


def test_a_stretch_with_only_late_snares_is_not_a_late_song(drummers):
    """The old song drops its kick for the last six bars. Its beat hasn't moved."""
    a, b, ctx, heard = drummers
    beat = 60 / ctx.out.bpm
    cue, audio = 60 * beat, np.zeros((round(61 * beat * SR), 2), np.float32)
    n = np.arange(2400)
    click = (np.sin(2 * np.pi * 3000 * n / SR) * np.exp(-n / 400)).astype(np.float32)[:, None]
    for i in range(1, 60):
        snare = i >= 36
        if not snare or i % 2:
            at = round((i * beat + (0.03 if snare else 0)) * SR)
            audio[at : at + len(click)] += click
    late = replace(ctx, out=replace(ctx.out, cue_s=cue))
    offsets = checks._own_offsets(Replayed(late, heard.both, heard.a), replace(a.song, audio=audio))
    assert offsets == pytest.approx([30, 0], abs=3)


def test_an_echo_of_drums_that_left_is_not_a_shift(drummers):
    """What a listener approved and the check threw out: the old song is down to its echo over the new one."""
    _, _, ctx, heard = drummers
    plan = heard.both.plan
    left = tuple(replace(c, gain=((0, 0.05),)) if c.deck == "a" and c.at >= 20 else c for c in plan.clips)
    echo = moved(heard, "a", 20, 32, 60)
    assert any("deck a" in note for note in off_grid(drummers, echo))
    assert off_grid(drummers, replace(echo, both=replace(heard.both, plan=replace(plan, clips=left)))) == []


@pytest.mark.parametrize(("source", "ok"), [("vocals", True), ("drums", False)])
def test_a_played_note_is_not_a_drum(drummers, source, ok):
    """tone_play's riff may sit off the beat over the landing. Drums made by a function may not."""
    a, b, ctx, heard = drummers

    def riff(audio, fx):
        made = np.zeros((fx.frames_out, 2), np.float32)
        n = np.arange(2400)
        note = (3 * np.sin(2 * np.pi * 3000 * n / SR) * np.exp(-n / 600)).astype(np.float32)
        for at in np.arange(0.04 * SR, fx.frames_out - 2400, fx.beat_frames):
            made[round(at) : round(at) + 2400] += note[:, None]
        return made

    clip = Clip("b", 32, 16, 0, source, fn=riff, src_beats=16)
    plan = replace(heard.both.plan, clips=(*heard.both.plan.clips, clip))
    layers = rules.layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b))
    notes = off_grid(drummers, layers)
    assert ("over the landing" not in " ".join(notes)) == ok, notes


# --- losses ---


def test_bass_out_on_purpose_counts_only_above_300_hz(fade):
    _, heard = fade
    made = heard.both
    # The new fade keeps the bass. Simulate a deeper original and a deliberate bass cut.
    deep = 1.2 * np.sin(2 * np.pi * 70 * np.arange(len(made.audio)) / SR)[:, None].astype(np.float32)
    heard = replace(heard, plain_a=heard.plain_a + deep)
    assert any(n.startswith("full") for n in checks._losses(heard, "filter_fade"))
    clips = tuple(replace(c, low_db=((0, -18.0),)) if c.deck == "a" else c for c in made.plan.clips)
    made = replace(made, plan=replace(made.plan, clips=clips))
    heard = replace(heard, both=made)
    assert not checks._losses(heard, "filter_fade")
    audio = made.audio.copy()
    audio[made.land // 2 : made.land] *= 0.2
    quiet = replace(heard, both=replace(made, audio=audio))
    assert any(n.startswith("above 300 Hz") for n in checks._losses(quiet, "filter_fade"))


def test_judge_uses_the_loss_check(whole):
    """Three bars 6.5 dB down with everything still there, too shallow for H's rules."""
    a, b, ctx, plan = whole
    outgoing = []
    made = mixdown(plan, ctx, a.song.audio, b.song.audio, loader(a, b), outgoing)
    dip = np.ones(len(made.audio), np.float32)
    at = made.land + SR
    dip[at : at + round(12 * 60 / ctx.in_bpm * SR)] = 10 ** (-6.5 / 20)
    quiet = replace(made, audio=made.audio * dip[:, None])
    assert not rules.losses(quiet, a.song.audio, b.song.audio, before=False)
    assert not rules.silences(quiet, a.song.audio, b.song.audio, before=False)
    found = judge("vocal_handover", Replayed(ctx, quiet, outgoing[0] * dip[:, None]), a.song, b.song)
    assert "loss over 6 dB for two bars" in found.failed


def test_short_loss_below_veto_threshold(fade):
    _, heard = fade
    made = heard.both
    audio = made.audio.copy()
    audio[SR : 2 * SR] *= 10 ** (-13.5 / 20)
    quiet = replace(made, audio=audio)
    assert not rules.losses(quiet, *heard.originals)
    assert not rules.silences(quiet, *heard.originals)
    assert any("hole at" in n for n in checks._losses(replace(heard, both=quiet), "filter_fade"))


def test_early_bass_only_hole_and_gradual_loss(fade, world):
    _, heard = fade
    made = heard.both
    assert not checks._losses(heard, "filter_fade")
    x = made.audio.copy()
    x[2 * SR:3 * SR] = 0.25 * np.sin(2 * np.pi * 60 * np.arange(SR) / SR)[:, None]
    hole = replace(heard, both=replace(made, audio=x))
    assert any("above 300 Hz" in n for n in checks._losses(hole, "filter_fade"))
    # A long line leaves room for a slow ramp before the two-bar filter.
    a, b = world.old, world.new
    ctx = replace(context(a, b, 2), exit_beat=29)
    plan = REGISTRY["filter_fade"].render(ctx)
    heard = rules.layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b))
    made = heard.both
    assert not checks._losses(heard, "filter_fade")
    for depth in (7, 12):
        sag = made.audio.copy()
        dip = -depth * np.sin(np.linspace(0, np.pi, made.land)) ** 2
        sag[:made.land] *= 10 ** (dip[:, None] / 20)
        loss = replace(heard, both=replace(made, audio=sag))
        assert any("two bars" in n for n in checks._losses(loss, "filter_fade"))


def test_only_the_intended_solo_bar_is_exempt(fade):
    _, heard = fade
    made = heard.both
    audio = made.audio.copy()
    audio[made.land - 2 * SR:made.land - SR] *= 0.1
    solo = replace(heard, both=replace(made, audio=audio))
    assert checks._losses(solo, "filter_fade")
    for move in ("fake_drop", "reverse_swell"):
        assert not checks._losses(solo, move)


def test_flattened_peaks_below_excess_peak_limit(fade):
    _, heard = fade
    clipped = np.clip(heard.both.audio * 2.5, -1, 1)
    over, notes = checks._clipping(replace(heard, both=replace(heard.both, audio=clipped)))
    assert over <= 0 and "flattened peaks" in notes
