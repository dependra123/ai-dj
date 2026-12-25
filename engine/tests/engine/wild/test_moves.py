"""Every wild move on synthetic songs: timing to the sample, the feedback rules, and replay from settings."""

import json
from dataclasses import replace
from functools import cache

import numpy as np
import pytest
from click_songs import click_times
from singers import context, loader, save, singer

from dj.engine.dsp import SR
from dj.engine.mixdown import mixdown
from dj.engine.transitions import REGISTRY
from dj.engine.transitions.wild import MOVES, PORTS, enable
from dj.engine.transitions.wild.rules import PITCH, check, layers

# The port fixtures need specific recordings and tempos. See test_ports.py.
NAMES = [move.name for move in MOVES if move not in PORTS]
TEMPO = {"jersey_flip": 134.0, "house_flip": 124.0, "tempo_jump": 124.0, "same_song_switch": 97.0}


@cache
def rendered(name):
    """The move's plan and each song on its own, made once: rendering is the slow part."""
    a, b, ctx, settings, plan = play(STORE[0], name)
    return a, b, ctx, settings, plan, layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b))


STORE = []


@pytest.fixture(autouse=True)
def keep(data):
    STORE[:] = [data]


def play(data, name, seed=1, phrase=1):
    a, new = data
    b = new[TEMPO.get(name, 95.0)]
    move = REGISTRY[name]
    ctx = context(a, b, move.min_bars, seed, phrase)
    settings = move.settings(ctx)
    return a, b, ctx, settings, move.replay(ctx, settings)


@pytest.mark.parametrize("name", NAMES)
def test_move_finds_a_spot(data, name):
    _, _, _, settings, _ = play(data, name)
    assert settings["move"] == name


@pytest.mark.parametrize("name", NAMES)
def test_joins_both_songs_to_the_sample(name):
    """It opens on the old song untouched and ends on the new one untouched, frame for frame."""
    a, b, ctx, _, plan, heard = rendered(name)
    made = heard.both
    beat = round(60 / ctx.in_.bpm * SR)
    assert np.allclose(made.audio[-beat:, 1], b.song.audio[made.b_to - beat : made.b_to, 1], atol=2e-3)
    assert made.a_from == pytest.approx(ctx.out.cue_s * SR, abs=1)
    size = 4800
    assert np.allclose(made.audio[:size, 0], a.song.audio[made.a_from : made.a_from + size, 0], atol=0.01)


@pytest.mark.parametrize("name", NAMES)
def test_new_song_lands_on_the_beat(name):
    """Its clicks sit on plan beats from the drop on, and the drop is on a bar line of the old song."""
    a, b, ctx, _, plan, heard = rendered(name)
    made = heard.both
    if name != "same_song_switch":  # that one follows the words
        assert plan.land % 4 == 0
    clicks = click_times(made.audio[:, 1], 0.25)
    flip = plan.land + (14 if name.endswith("flip") else 99)  # a flip's own drums aren't the song's clicks
    # The drop itself is checked frame for frame above. A snare build may still ring into its first click.
    clicks = clicks[(clicks > made.land / SR + 0.1) & (clicks < made.tempo.seconds(flip))]
    zero = made.tempo.seconds(plan.start)
    beats = np.array([made.tempo.seconds(x / 4) - zero for x in range(round(plan.tail_end * 4) + 1)])
    error = np.abs(clicks[:, None] - beats).min(axis=1)
    assert len(clicks) >= 7
    assert error.max() < (0.012 if name == "same_song_switch" else 0.001)


@pytest.mark.parametrize("name", NAMES)
def test_obeys_the_feedback_rules(name):
    _, _, ctx, _, plan, heard = rendered(name)
    # Only a move that says it chops words up is named here, so no other gets its kind's allowances.
    assert check(plan, ctx, heard, name if REGISTRY[name].chops_words else "") == []


@pytest.mark.parametrize("name", NAMES)
def test_replays_from_plain_settings(name):
    a, b, ctx, settings, plan, heard = rendered(name)
    stored = json.loads(json.dumps(settings))
    again = REGISTRY[name].replay(ctx, stored)
    assert again == plan
    twice = mixdown(again, ctx, a.song.audio, b.song.audio, loader(a, b))
    assert np.allclose(heard.both.audio, twice.audio, atol=1e-6)
    assert REGISTRY[name].settings(ctx) == settings


@pytest.mark.parametrize("name", NAMES)
def test_fx_events_are_inside_the_plan(name):
    plan = rendered(name)[4]
    assert plan.cues
    assert all(plan.start <= c.at and c.beats > 0 and c.at <= plan.tail_end for c in plan.cues)


@pytest.mark.parametrize("name", NAMES)
def test_falls_back_when_words_are_unknown(name):
    """No stems or words: fit 0, and render still gives a covered cut instead of raising."""
    a, b, ctx, *_ = rendered(name)
    bare = replace(
        ctx, out=replace(ctx.out, track_id="0" * 16, stems=frozenset()),
        in_=replace(ctx.in_, track_id="1" * 16, stems=frozenset()),
    )  # fmt: skip
    move = REGISTRY[name]
    assert move.fit(bare) == 0
    plan = move.render(bare)
    assert "covered cut" in plan.notes
    made = mixdown(plan, bare, a.song.audio, b.song.audio, None)
    assert np.abs(made.audio).max() > 0.1


def test_a_move_can_be_switched_off(data):
    a, new = data
    ctx = context(a, new[95.0], REGISTRY["line_trade"].min_bars)
    assert REGISTRY["line_trade"].fit(ctx) > 0
    enable("line_trade", False)
    try:
        assert REGISTRY["line_trade"].fit(ctx) == 0
    finally:
        enable("line_trade")


def test_rejected_ideas_stay_out():
    assert "slowed_outro" not in REGISTRY
    from dj.engine.fx.pieces import sound

    with pytest.raises(ValueError, match="horn"):
        sound(None, "tag", 0.0, "air_horn_1.wav")


LAYERED = ("acapella_over_beat", "vocal_handover", "line_trade", "double_drop", "melody_join")


@pytest.mark.parametrize("other", ["key", "tune"])
@pytest.mark.parametrize("name", NAMES)
def test_no_voice_goes_over_music_it_does_not_fit(data, name, other):
    """At its own pitch or not at all: layering moves step aside, the others leave the layer out."""
    a, b = data[0], data[1][other]
    move = REGISTRY[name]
    ctx = context(a, b, move.min_bars)
    if name in LAYERED and (name, other) != ("double_drop", "tune"):  # there b sings over a, which does fit
        assert move.fit(ctx) == 0
    plan = move.render(ctx)
    assert all(clip.semitones == 0 for clip in plan.clips)
    heard = layers(plan, ctx, a.song.audio, b.song.audio, loader(a, b))
    assert [p for p in check(plan, ctx, heard) if p.rule == PITCH] == []


@pytest.mark.parametrize("early_ms", [10, 12, 15])
def test_a_drop_on_beat_4_with_early_drums(data, early_ms):
    """The snare build then starts before the move does. Its head is cut off and the rest stays on time."""
    a = singer(f"{early_ms:016x}", 100.0, 0, early_s=early_ms / 1000)
    b = singer(f"{early_ms + 100:016x}", 95.0, 1, first=0.731, prefix="n", early_s=early_ms / 1000)
    save(a)
    save(b)
    move = REGISTRY["title_echo"]
    ctx = context(a, b, move.min_bars)
    settings = move.settings(ctx)
    assert settings["feel_ms"] == pytest.approx(-early_ms, abs=2)
    settings |= {"land": 4.0, "solo": 2.0, "voice_end": 3.8, "last": 3.0, "tease": False}
    plan = move.replay(ctx, settings)
    build = next(c for c in plan.clips if c.fn and c.source == "drums")
    assert build.at == 0
    stems = loader(a, b)
    made = mixdown(plan, ctx, a.song.audio, b.song.audio, stems)
    assert np.isfinite(made.audio).all()

    # The same build with a bar of room in front of it has to hit at the very same times before the drop.
    alone = replace(plan, clips=(build,), overlays=(), cues=())
    later = move.replay(ctx, settings | {"land": 8.0, "solo": 6.0, "voice_end": 7.8, "last": 7.0})
    roomy = next(c for c in later.clips if c.fn and c.source == "drums")
    whole = mixdown(replace(later, clips=(roomy,), cues=()), ctx, a.song.audio, b.song.audio, stems)
    short = mixdown(alone, ctx, a.song.audio, b.song.audio, stems)
    size = round(3 * 0.6 * SR)
    assert np.allclose(
        short.audio[short.land - size : short.land - 2000],
        whole.audio[whole.land - size : whole.land - 2000], atol=0.02,
    )  # fmt: skip
    assert np.abs(short.audio).max() > 0.1


@pytest.mark.parametrize("name", NAMES)
def test_replay_does_not_need_the_lyrics(name, monkeypatch):
    a, b, ctx, settings, plan, _ = rendered(name)
    stored = json.loads(json.dumps(settings))
    first = None
    if settings["mute_from"] is not None:
        first = mixdown(plan, ctx, a.song.audio, b.song.audio, loader(a, b))
    monkeypatch.setattr("dj.analysis.lyrics.load", lambda tid: None)
    again = REGISTRY[name].replay(ctx, stored)
    assert again == plan
    if first is not None:
        twice = mixdown(again, ctx, a.song.audio, b.song.audio, loader(a, b))
        assert np.array_equal(first.audio, twice.audio)


@pytest.mark.parametrize("name", ["vinyl_brake", "backspin"])
def test_a_spin_is_short_and_the_old_drums_play_on_under_it(name):
    """Drums and bass at normal speed right up to the drop. Only the melody spins, a beat at most, no sub."""
    *_, plan, _ = rendered(name)
    spun = [c for c in plan.clips if c.deck == "a" and c.fn is not None and c.at < plan.land]
    assert len(spun) == 1 and spun[0].source == "other" and spun[0].beats <= 1
    assert spun[0].sweeps[0].kind == "hpf" and min(hz for _, hz in spun[0].sweeps[0].hz) >= 300
    begin = spun[0].at
    for stem in ("drums", "bass"):
        old = [c for c in plan.clips if c.deck == "a" and c.source == stem]
        under = [c for c in old if c.fn is None and c.at <= begin]
        assert any(c.at + c.beats >= plan.land - 1e-6 and c.src == pytest.approx(c.at) for c in under)


@pytest.mark.parametrize("name", ["vinyl_brake", "backspin"])
def test_old_drums_carry_a_thin_first_bar(data, name):
    a, b, ctx, settings, _ = play(data, name)
    for thin in (True, False):
        plan = REGISTRY[name].replay(ctx, {**settings, "thin": thin})
        carry = [c for c in plan.clips if c.deck == "a" and c.source == "drums" and c.at == plan.land]
        assert len(carry) == thin
        if thin:
            assert carry[0].beats == 2 and carry[0].gain[-1][1] == 0 and carry[0].sweeps[0].kind == "hpf"


def test_title_echo_keeps_the_old_beat_under_it():
    *_, plan, _ = rendered("title_echo")
    solo = next(c for c in plan.clips if c.deck == "a" and c.source == "vocals")
    for stem in ("drums", "bass"):
        assert any(
            c.deck == "a" and c.source == stem and c.at <= solo.at and c.at + c.beats >= plan.land - 1e-6
            and min(g for _, g in c.gain) >= 0.7 for c in plan.clips
        )  # fmt: skip


def test_beat_repeat_carries_the_change():
    """The roll is on the old song, gets denser, and its last hit is the new song's first beat."""
    from dj.engine.transitions.wild.tricks import ROLLS

    assert all(sum(sizes) == roll and sizes[-1] == 0.125 for roll, sizes in ROLLS.items())
    *_, settings, plan, heard = rendered("beat_repeat")
    land, begin = plan.land, plan.land - settings["roll"]
    assert settings["roll"] in (4, 8)
    hits = [c for c in plan.clips if c.deck == "a" and c.source == "other" and c.src == settings["hit"]]
    roll, last = [c for c in hits if c.at < land - 1e-6], hits[-1]
    assert roll[0].at == begin and last.at == land and last.gain[-1][1] == 0
    for one, two in zip(roll, hits[1:], strict=True):
        assert one.at + one.beats == two.at  # no silence between two of them
    sizes = [c.beats for c in roll]
    assert sizes == sorted(sizes, reverse=True) and sizes[0] == 1 and sizes[-1] == 0.125
    for stem in ("bass", "drums"):  # kick and bass run until the drop
        under = [c for c in plan.clips if c.deck == "a" and c.source == stem and c.src == settings["groove"]
                 and c.beats == 4]  # fmt: skip
        assert [c.at for c in under] == [begin + 4 * i for i in range(settings["roll"] // 4)]
        assert all(min(g for _, g in c.gain) == 1 for c in under)
    assert not [c for c in plan.clips if c.deck == "b" and c.at < land - 1 and c.source != "drums"]

    made = heard.both
    first = round((made.tempo.seconds(begin) - made.tempo.seconds(plan.start)) * SR)

    def level(x):
        return 10 * np.log10(np.mean(np.square(x)))

    assert abs(level(made.audio[first : made.land]) - level(made.audio[first - 48000 : first])) < 4


def test_the_roll_waits_for_the_end_of_the_line():
    a, _, ctx, settings, *_ = rendered("beat_repeat")
    assert a.words.finished(ctx.out.cue_s + settings["voice_end"] * 60 / ctx.out.bpm)
    assert settings["voice_end"] <= settings["land"] - settings["roll"] + 4


def test_a_voice_comes_in_only_where_a_line_begins(data):
    """Backspin into Hello: its first line was already running, so the voice came in halfway through it."""
    from dj.engine.transitions.wild.song import Part

    b = data[1][95.0]
    ctx = context(data[0], b, 8)
    part = Part(ctx.in_)
    line, after = part.src(b.words.words[0].start), None
    for step in range(1, 200):
        src = line + step / 10
        voice = part.voice_in(src)
        assert voice is not None and voice - src <= 32
        assert b.words.finished(part.time(voice), 0.07)
        after = after or voice
    assert after > line + 1


def test_a_trick_only_holds_the_voice_back_over_a_full_beat(data, monkeypatch):
    from dj.analysis import stems
    from dj.engine.transitions.wild.song import Part

    b = data[1][95.0]
    part = Part(context(data[0], b, 8).in_)
    inside = part.src(b.words.words[1].start)
    assert part.voice_in(inside) is not None
    full = stems.stem_levels(b.song.id)
    thin = {**full, "drums": [20] * len(full["drums"])}
    monkeypatch.setattr(stems, "stem_levels", lambda _: thin)
    assert part.voice_in(inside) is None


def test_a_trick_does_not_leave_just_before_the_hook(data):
    from dj.engine.transitions.wild.song import Part

    a, b = data[0], data[1][95.0]
    ctx = context(a, b, 8)
    part = Part(replace(ctx.out, marks=(ctx.out.cue_s + 6,)))
    beat = 60 / ctx.out.bpm
    assert part.before_a_hook(5 / beat) and part.before_a_hook(6 / beat)
    assert not part.before_a_hook(7 / beat) and not Part(ctx.out).before_a_hook(5 / beat)
    free = REGISTRY["title_echo"].settings(ctx)
    end = ctx.out.cue_s + free["land"] * beat
    moved = REGISTRY["title_echo"].settings(replace(ctx, out=replace(ctx.out, marks=(end,))))
    assert moved["land"] != free["land"]


def test_stutter_borrows_a_beat_when_its_own_bar_is_empty(data, monkeypatch):
    """KEHLANI into Hello rolled over nothing."""
    from dj.engine.transitions.wild.song import Part

    a, b, ctx, settings, plan = play(data, "stutter")
    start, steady = settings["land"] - 4, Part.steady
    assert settings["drum_bar"] == start
    out = ctx.out.track_id

    def empty(self, stem, first, last):
        rests = stem == "drums" and self.side.track_id == out and first >= start - 4
        return 0.0 if rests else steady(self, stem, first, last)

    monkeypatch.setattr(Part, "steady", empty)
    fuller = REGISTRY["stutter"].settings(ctx)
    assert fuller["move"] != "stutter" or fuller["drum_bar"] < fuller["land"] - 4
    monkeypatch.setattr(Part, "steady", lambda self, stem, *_: 0.0)
    assert REGISTRY["stutter"].fit(ctx) == 0


def test_handover_pulls_the_old_bass_out_over_a_few_beats():
    *_, settings, plan, _ = rendered("vocal_handover")
    whole = next(c for c in plan.clips if c.deck == "a" and c.source == "mix" and c.low_db)
    assert whole.low_db[0] == (settings["land"] - 4, 0.0) and whole.low_db[-1] == (settings["land"], -24.0)


def test_old_drums_fill_a_rest_after_any_trick(data):
    a, b, ctx, settings, plan = play(data, "title_echo")
    more = REGISTRY["title_echo"].replay(replace(ctx, carry=2), settings)
    added = [c for c in more.clips if c not in plan.clips and c.deck == "a"]
    assert {c.source for c in added} == {"drums", "other"}
    assert max(c.at + c.beats for c in added) == plan.land + 8 <= more.tail_end
    made = mixdown(more, ctx, a.song.audio, b.song.audio, loader(a, b))
    assert np.allclose(made.audio[-480:, 1], b.song.audio[made.b_to - 480 : made.b_to, 1], atol=2e-3)


@pytest.mark.parametrize("name", ["beat_repeat", "stutter"])
def test_a_roll_may_not_be_louder_than_the_drop_it_leads_to(name, monkeypatch):
    from dj.engine.transitions.wild import rules

    a, b, ctx, _, plan, heard = rendered(name)
    songs = a.song.audio, b.song.audio, heard.a
    assert rules.jump_db(heard.both) >= -5
    before = rules.veto(heard.both, ctx, *songs, name)
    monkeypatch.setattr(rules, "jump_db", lambda *_: -6.0)
    after = rules.veto(heard.both, ctx, *songs, name)
    assert before is None and after is not None and "weaker than the roll" in after.what


def rest(levels, at_s, long_s=0.5, voice=100):
    """These stem levels with a rest of every instrument, where the voice sings on."""
    from dj.analysis.stems import LEVEL_RATE

    made = {name: list(row) for name, row in levels.items()}
    for i in range(round(at_s * LEVEL_RATE), round((at_s + long_s) * LEVEL_RATE)):
        for name in ("drums", "bass", "other"):
            made[name][i] = 0
        made["vocals"][i] = voice
    return made


def test_beat_repeat_does_not_mute_the_voice_across_a_rest(data, monkeypatch):
    """Die Hard: the beat rests just before the roll, and the voice that fills the rest was muted."""
    from dj.analysis import stems

    a, _, ctx, settings, _ = play(data, "beat_repeat")
    begin = settings["land"] - settings["roll"]
    assert begin - settings["voice_end"] > 1
    levels = stems.stem_levels(a.song.id)
    at = ctx.out.cue_s + (begin - 1) * 60 / ctx.out.bpm
    real = stems.stem_levels
    monkeypatch.setattr(stems, "stem_levels", lambda tid: rest(levels, at) if tid == a.song.id else real(tid))
    move = REGISTRY["beat_repeat"]
    moved = move.settings(ctx)
    assert moved["move"] == "beat_repeat", "it still finds a spot"
    muted = moved["voice_end"], moved["land"] - moved["roll"]
    assert not muted[0] < begin - 1 < muted[1]


def test_a_new_voice_is_not_held_back_over_a_rest(data, monkeypatch):
    """For The Night, title_echo: held back over the song's own rest, 0.33 s of nothing after the drop."""
    from dj.analysis import stems
    from dj.engine.transitions.wild.song import Part

    b = data[1][95.0]
    part = Part(context(data[0], b, 8).in_)
    inside = part.src(b.words.words[1].start)
    waits = part.voice_in(inside)
    assert waits is not None
    levels = stems.stem_levels(b.song.id)
    for voice, fine in ((100, False), (0, True)):  # a rest without a voice is the song's own
        made = rest(levels, part.time(waits) - 0.7, 0.3, voice)
        monkeypatch.setattr(stems, "stem_levels", lambda _, made=made: made)
        assert (part.voice_in(inside) is not None) == fine


@pytest.mark.parametrize("beats", [8, 4])
def test_a_roll_from_a_fuller_bar_comes_down_to_the_music_before_it(data, monkeypatch, beats):
    """Rack City: a breakdown, and then a roll 12 dB over it with the bass 18 dB up."""
    from dj.analysis import stems
    from dj.engine.transitions.wild.song import Part

    a, _, ctx, settings, _ = play(data, "beat_repeat")
    assert settings["bed"] == 1
    begin = settings["land"] - settings["roll"]
    levels = {k: list(v) for k, v in stems.stem_levels(a.song.id).items()}
    first = round((ctx.out.cue_s + (begin - beats) * 60 / ctx.out.bpm) * stems.LEVEL_RATE)
    last = round((ctx.out.cue_s + begin * 60 / ctx.out.bpm) * stems.LEVEL_RATE)
    for name in ("drums", "bass", "other"):
        levels[name][first:last] = [v * 0.4 for v in levels[name][first:last]]
    real = stems.stem_levels
    monkeypatch.setattr("dj.engine.transitions.wild.song.stem_levels",
                        lambda tid: levels if tid == a.song.id else real(tid))
    lower = REGISTRY["beat_repeat"].settings(ctx)
    assert lower["bed"] < settings["bed"]
    part, begin = Part(ctx.out), lower["land"] - lower["roll"]
    for stem in ("drums", "bass"):
        roll = part.plays(stem, lower["groove"], lower["groove"] + 4) * lower["bed"]
        assert roll < 1.5 * part.plays(stem, begin - beats, begin)
