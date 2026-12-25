import json
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from dj.engine.dsp import SR
from dj.engine.grid import Grid
from dj.engine.mixdown import mixdown
from dj.engine.transitions import REGISTRY as MOVES
from dj.engine.transitions import Clip
from dj.mixplan.recipe import context_of
from recipes import REGISTRY, NotPossible, engine_plan, preview, render
from recipes.cache import Impossible, load
from recipes.choose import engine_render
from recipes.layers import _ahead, at, old, one_voice, together, whole_frame
from recipes.lines import BREATH_S, WAIT_S, handovers
from recipes.offline import bar_steps_db, switch_db
from recipes.pairings import verified
from recipes.planner import after_line, own_tempos, pulse, said, up_close

A, B, C = "a" * 16, "b" * 16, "c" * 16
WINDOW = {
    "quick_cut_double_drop": 48, "rewind_pullup": 48, "acapella_over_beat": 48, "teaser": 64,
    "wordplay_blend": 47.6, "theme_callback": 47.6,
}  # fmt: skip


def change(path, **kwargs):
    data = json.loads(path.read_bytes())
    data.update(kwargs)
    path.write_text(json.dumps(data))


def window(ctx, name):
    t = WINDOW[name]
    return replace(ctx, earliest_s=t - 0.05, latest_s=t + 0.05)


def make(name, ctx, choices=None, decks=None):
    plan = REGISTRY[name](A, B, window(ctx, name), choices, decks)
    assert isinstance(plan, dict), plan
    return plan


def reject(name, ctx, reason, choices=None):
    result = REGISTRY[name](A, B, ctx, choices)
    assert isinstance(result, NotPossible), result
    assert reason.lower() in result.reason.lower()


@pytest.fixture(scope="module")
def made(bank, decks):
    """Every recipe once, from its stored JSON."""
    from recipes import Context

    ctx = Context(120, 48, 48, bank, (C,), bank / "pairs.json")
    done = {}
    for name in REGISTRY:
        plan = json.loads(json.dumps(make(name, ctx, decks=decks), allow_nan=False))
        done[name] = plan, preview(plan, decks=decks)
    return done


@pytest.mark.parametrize("name", REGISTRY)
class TestEveryRecipe:
    def test_sits_on_the_engines_move(self, name, made, decks):
        plan, shown = made[name]
        assert "Floop" not in json.dumps(plan)
        for i, (leg, played) in enumerate(zip(plan["legs"], shown.legs, strict=True)):
            assert leg["move"] in MOVES
            with decks.reading(A, B, C):
                ctx = context_of(leg["settings"], played.old, played.new)
            native = engine_render(leg["move"], ctx, leg["settings"]["move"])
            _, layered = engine_plan(plan, i, decks=decks)
            # The engine's cue, landing, tempo ramp and tail are untouched.
            assert layered.land == native.land and layered.tail_end == native.tail_end
            assert np.allclose(layered.tempo, native.tempo)
            assert ctx.out.cue_s % 16 == pytest.approx(0) and ctx.in_.cue_s % 16 == pytest.approx(0)
            assert played.made.plan == layered

    def test_both_songs_sound_together(self, name, made):
        _, shown = made[name]
        for played in shown.legs:
            plan = played.made.plan
            after = [c for c in plan.clips if c.deck == "a" and c.at + c.beats > plan.land + 1]
            assert after, "the old song stops dead at the landing"
            assert together(plan) >= 1.5

    def test_the_old_song_fades_and_never_stops(self, name, made):
        for played in made[name][1].legs:
            plan = played.made.plan
            tails = [c for c in plan.clips if c.deck == "a" and c.at + c.beats > plan.land + 1]
            end = max(c.at + c.beats for c in tails)
            for c in tails:
                if c.at + c.beats == end:
                    assert at(c.gain, end) < 0.25 or c.echo is not None

    def test_no_jump_at_the_switch(self, name, made):
        for played in made[name][1].legs:
            assert abs(switch_db(played)) < 6
            assert max(map(abs, bar_steps_db(played))) < 9

    def test_preview_has_both_songs_as_they_are(self, name, made):
        _, shown = made[name]
        first, last = shown.legs[0], shown.legs[-1]
        assert shown.moment_s >= 19.99
        assert len(shown.audio) / SR - shown.done_s[-1] >= 19.99
        assert shown.moment_s <= shown.land_s[0] < shown.done_s[0]
        join = round(shown.done_s[-1] * SR)
        head, tail = shown.audio[SR : 2 * SR], shown.audio[join + SR : join + 2 * SR]
        begin = first.made.a_from - (round(shown.moment_s * SR) - _moment(made[name][0], first))
        assert np.allclose(head, first.old.audio[begin + SR : begin + 2 * SR], atol=0.02)
        assert np.allclose(tail, last.new.audio[last.made.b_to + SR :][:SR], atol=0.02)

    def test_replays_identically(self, name, made, decks):
        plan, shown = made[name]
        again = render(json.loads(json.dumps(plan)), decks=decks)
        for one, two in zip(shown.legs, again, strict=True):
            assert np.array_equal(one.made.audio, two.made.audio)


def _moment(plan, leg):
    tempo = leg.made.tempo
    return round((tempo.seconds(plan["legs"][0]["moment"]) - tempo.seconds(leg.made.plan.start)) * SR)


def onset(audio, land):
    """Frames from the landing to the click that sounds nearest to it."""
    t = np.arange(SR // 50)
    click = np.exp(-t / (SR / 200)) * np.sin(t * 0.4)
    x = audio[land - SR // 20 : land + SR // 10].mean(axis=1)
    return int(np.argmax(np.abs(np.correlate(x, click, "valid")))) - SR // 20


@pytest.mark.parametrize("name", ["quick_cut_double_drop", "rewind_pullup", "acapella_over_beat"])
def test_new_song_lands_on_the_downbeat(name, made):
    """Click fixture: a click sounds right on the landing, within 3 ms."""
    leg = made[name][1].legs[0]
    assert abs(onset(leg.made.audio, leg.made.land)) <= 0.003 * SR


def test_quick_cuts_trade_beats_on_the_grid(made):
    plan, shown = made["quick_cut_double_drop"]
    native = shown.legs[0].made.plan
    cuts = [c for c in native.clips if c.deck == "b" and c.at < native.land - 0.1]
    assert {c.source for c in cuts} == {"drums", "bass", "other"}
    assert {round(native.land - c.at, 1) for c in cuts} == {6.0, 2.0}
    assert plan["legs"][0]["moment"] == native.land - 6
    ones = [c for c in native.clips if c.deck == "a" and c.beats == 1 and c.src == 0]
    assert {native.land - c.at for c in ones} == {5, 1}


def test_quick_cut_brings_the_new_voice_in_on_a_phrase(made):
    plan, shown = made["quick_cut_double_drop"]
    leg, played = plan["legs"][0], shown.legs[0]
    voices = [c for c in played.made.plan.clips if c.deck == "b" and c.source in ("mix", "vocals")]
    begins = min(c.at for c in voices)
    side = played.ctx.in_
    source = side.cue_s + min((c for c in voices), key=lambda c: c.at).src * 60 / side.bpm
    assert begins >= played.made.plan.land + 4
    assert min(abs(source - p) for p in range(0, 192, 16)) < 1  # in the breath at a phrase start
    # The old voice ends its line with an echo, before the new one sings.
    (voice,) = [c for c in played.made.plan.clips if c.deck == "a" and c.source == "vocals"]
    assert voice.echo is not None and played.made.plan.land < leg["layer"]["voice"]["stop"] <= begins


def sounds_from(clip):
    """The first beat of a clip that is not shut."""
    if clip.gain[0][1] > 0:
        return clip.at
    opens = next(beat for (beat, _), (_, level) in zip(clip.gain, clip.gain[1:], strict=False) if level > 0)
    return max(clip.at, opens)


def test_no_two_voices(made):
    for plan, shown in made.values():
        for leg, played in zip(plan["legs"], shown.legs, strict=True):
            if leg["layer"] and leg["layer"].get("voice") and leg["layer"]["kind"] != "tease":
                stop = leg["layer"]["voice"]["stop"]
                sung = [sounds_from(c) for c in played.made.plan.clips
                        if c.deck == "b" and c.source in ("mix", "vocals") and c.fn is None]  # fmt: skip
                assert min(sung) >= stop - 0.05


def test_acapella_is_one_clip_over_the_swap(made):
    native = made["acapella_over_beat"][1].legs[0].made.plan
    (voice,) = [c for c in native.clips if c.deck == "b" and c.source == "vocals"]
    assert voice.at < 2 and voice.at + voice.beats >= native.land + 16
    stop = made["acapella_over_beat"][0]["legs"][0]["layer"]["voice"]["stop"]
    dry = [c for c in native.clips if c.deck == "a" and c.source in ("mix", "vocals") and c.echo is None]
    # The old voice is there up to the end of its line, and after that only its echo.
    assert not [c for c in dry if c.at < native.land and c.at + c.beats > stop + 0.05]


@pytest.mark.parametrize("late", [0.0, 1.5])
def test_the_new_line_follows_the_old_one_after_a_breath(bank, late):
    a, b = load(bank, A), load(bank, B)
    found = handovers(a, b, lambda t: (t - 32) * 2, lambda t: (t - 16) * 2 + late, 32, 0.5, lambda t: 1.0)
    assert found
    for turn in found:
        # Both ends are ends of lines, and no word of either is cut.
        assert min(abs(turn.out.stop - (t + 3.6)) for t in range(0, 192, 4)) < 0.5
        assert min(abs(turn.into.start - (t + 0.4)) for t in range(0, 192, 4)) < 0.25
        on = (turn.into.start - 16) * 2 + late - turn.ahead
        assert turn.gap_s == pytest.approx((on - (turn.out.stop - 32) * 2) * 0.5)
        assert BREATH_S <= turn.gap_s <= WAIT_S
    best = found[0]
    if late:
        # In its own place the line would come too late: it is sung whole beats earlier, up to the next one.
        assert best.ahead >= 1 and best.then is not None and best.then.start > best.into.start + 3
    else:
        assert best.ahead == 0 and best.then is None


def test_melody_spins_only_where_it_can_be_heard(edit, made):
    spec = made["rewind_pullup"][0]["legs"][0]["layer"]
    assert spec["spin"] == ["other"] and spec["beats"] == 2
    assert spec["spin_db"] >= -20
    stem = edit.data_dir / "cache" / A / "stems" / "other.flac"
    x, rate = sf.read(stem)
    sf.write(stem, x * 0.001, rate)
    loud = make("rewind_pullup", edit)["legs"][0]["layer"]
    assert loud["spin"] == ["drums", "bass", "other"] and loud["drums"] == 0
    assert loud["spin_db"] >= 0  # at least as loud as the beat before it


def test_rewind_without_a_voice_spins_the_whole_record(edit):
    path = edit.data_dir / "cache" / A / "lyrics.json"
    data = json.loads(path.read_bytes())
    data["voice"][int(45.9 * 50) : 49 * 50] = [0] * (49 * 50 - int(45.9 * 50))
    change(path, voice=data["voice"], words=[w for w in data["words"] if not 45.9 < w["end"] < 49])
    spec = make("rewind_pullup", edit)["legs"][0]["layer"]
    assert spec["spin"] == ["mix"] and spec["beats"] == 4


def test_teaser_comes_before_and_makes_room(made):
    plan, shown = made["teaser"]
    layer, native = plan["legs"][0]["layer"], shown.legs[0].made.plan
    assert 16 <= layer["beats"] <= 32 and layer["at"] + layer["beats"] <= -16
    (hook,) = [c for c in native.clips if c.deck == "b" and c.at < -8]
    assert {s.kind for s in hook.sweeps} == {"lpf", "hpf"} and hook.echo is not None
    # The old voice is out from before the hook until after it.
    voices = [c for c in native.clips if c.deck == "a" and c.source in ("mix", "vocals") and c.echo is None]
    assert not [c for c in voices if c.at < layer["stop"] - 0.05 and c.at + c.beats > layer["enters"] + 0.05]


def voices(played, stems):
    """The outgoing and the incoming voice of a transition on their own, in dB every 5 ms."""
    plan, size = played.made.plan, SR // 200
    loud = []
    for deck in "ab":
        clips = tuple(
            replace(c, source="vocals", echo=None) for c in plan.clips
            if c.deck == deck and c.source in ("mix", "vocals") and c.fn is None and c.at < plan.land - 0.01
        )  # fmt: skip
        alone = mixdown(replace(plan, clips=clips), played.ctx, played.old.audio, played.new.audio, stems)
        x = alone.audio[: len(alone.audio) // size * size].mean(axis=1).reshape(-1, size)
        loud.append(10 * np.log10(np.square(x).mean(axis=1) + 1e-9))
    return loud


@pytest.mark.parametrize("name", ["wordplay_blend", "theme_callback"])
def test_reply_follows_at_once_on_the_beat(name, made, decks):
    plan, shown = made[name]
    leg, played = plan["legs"][0], shown.legs[0]
    layer, tempo = leg["layer"], played.made.tempo
    assert layer["voice"]["stop"] <= layer["enters"]
    # Its stressed words keep their places in the bar, whichever beat that starts on. The bar is at 16 s.
    bar = layer["enters"] - (layer["src_s"] - 16) * 2
    assert abs(bar - round(bar)) < 0.02
    assert layer["src_s"] == pytest.approx(16.4, abs=0.07)
    # In the sound itself: silence between the two for less than a beat, and never both at once.
    with decks.reading(A, B, C):
        asks, says = voices(played, decks.stems)
    enters = tempo.seconds(layer["enters"]) - tempo.seconds(played.made.plan.start)
    near = round((enters + 0.2) * 200)
    ends = np.flatnonzero(asks[:near] > asks[:near].max() - 20)[-1]
    starts = np.flatnonzero(says > says.max() - 20)[0]
    assert 0 <= (starts - ends) / 200 < 0.5


def test_new_song_goes_on_from_its_reply(made):
    """One voice from the reply through the landing, and the beat that lands under it is that voice's own."""
    plan, shown = made["wordplay_blend"]
    leg, played = plan["legs"][0], shown.legs[0]
    native, side = played.made.plan, played.ctx.in_
    assert leg["layer"]["on"] and native.land >= leg["layer"]["stop"] + 3
    sung = [c for c in native.clips if c.deck == "b" and c.source == "vocals" and c.at < native.land + 1]
    (voice,) = sung
    assert voice.at < native.land - 4 and voice.at + voice.beats > native.land + 16

    def heard(clip, beat):
        return side.cue_s + (clip.src + beat - clip.at) * 60 / side.bpm

    drums = [c for c in native.clips if c.deck == "b" and c.source == "drums" and c.at <= native.land + 0.1]
    for clip in drums:
        assert heard(clip, native.land) == pytest.approx(heard(voice, native.land), abs=0.012)
    landing = heard(voice, native.land)
    assert abs(landing - 4 * round(landing / 4)) < 0.012  # on a bar line of its own, two bars or more apart


def test_reply_waits_for_nothing_when_the_old_record_rests(edit):
    """The question moves up to the reply by half beats where there is no beat to keep to."""
    song, other = (load(edit.data_dir, t) for t in (A, B))
    (pair,) = verified(edit.pairings_path, (A,), B)
    first = said(song, other, pair)[0]
    assert up_close(song, first) == first
    levels = [100] * (192 * 20)
    levels[47 * 20 : 53 * 20] = [0] * 120
    (edit.data_dir / "cache" / A / "stems" / "levels.json").write_text(
        json.dumps({"drums": levels, "bass": levels, "other": levels})
    )
    song = load(edit.data_dir, A)
    moved = up_close(song, replace(first, enters=first.over + 1.3))
    assert moved.late == 1.0 and moved.over + 0.2 < moved.enters


def test_carrying_on_is_left_only_with_a_reason(edit):
    """No full beat after the reply: it says so, and lands on another phrase instead."""
    levels = [100] * (192 * 20)
    levels[17 * 20 : 36 * 20] = [0] * (19 * 20)
    (edit.data_dir / "cache" / B / "stems" / "levels.json").write_text(
        json.dumps({"drums": levels, "bass": levels, "other": levels})
    )
    leg = make("wordplay_blend", edit)["legs"][0]
    assert not leg["layer"].get("on") and "go on from the reply" in leg["why"]


def test_songs_too_far_apart_are_refused(edit):
    path = edit.data_dir / "cache" / B / "analysis.json"
    change(path, bpm=84)
    reject("wordplay_blend", window(edit, "wordplay_blend"), "84 against 120 BPM")


def test_pulse_reads_the_beat_behind_a_rounded_grid(edit):
    """95.0 BPM written in steps of 20 ms, by an analysis that calls it 96.8."""
    song = load(edit.data_dir, A)
    size = 60 / 95
    hits = 0.03 + np.arange(280) * size
    beats = [round(t / 0.02) * 0.02 for t in hits]
    analysis = song.analysis.model_copy(update={"beats": beats, "downbeats": beats[::4], "bpm": 96.8})
    song = replace(song, analysis=analysis, grid=Grid(beats, beats[::4], 96.8))
    song.levels["hits"] = hits * 1000
    first, beat = pulse(song, beats[32])
    assert first == pytest.approx(hits[32], abs=0.001) and beat == pytest.approx(size, abs=1e-4)
    other = load(edit.data_dir, B)
    measured, new = own_tempos(song, other, beats[32])
    assert measured == pytest.approx(95, abs=0.1) and new == 120  # not 120 * 95 / 96.8
    song.levels["hits"] = np.sort(np.random.default_rng(1).uniform(0, 180, 280)) * 1000
    assert pulse(song, beats[32]) is None


def test_nothing_of_the_next_word_is_sent_to_the_echo(made):
    for plan, shown in made.values():
        for leg, played in zip(plan["legs"], shown.legs, strict=True):
            if leg["layer"] and leg["layer"].get("voice"):
                stop = leg["layer"]["voice"]["stop"]
                for c in played.made.plan.clips:
                    if c.deck == "a" and c.source == "vocals" and c.echo is not None and c.follow is False:
                        assert at(c.gain, stop) == 0 and at(c.echo.send, stop) == 0


def test_callback_is_a_chain_of_two_transitions(made):
    plan, shown = made["theme_callback"]
    assert [(leg["from"], leg["to"]) for leg in plan["legs"]] == [(A, C), (C, B)]
    one, two = shown.legs
    assert two.made.a_from - one.made.b_to >= 4 * SR  # the answering song plays on by itself
    assert plan["legs"][1]["layer"] is None or set(plan["legs"][1]["layer"]) == {"ease"}


def test_a_much_louder_song_is_eased_in(edit):
    for name in ("drums", "bass", "other"):
        path = edit.data_dir / "cache" / B / "stems" / f"{name}.flac"
        x, rate = sf.read(path)
        sf.write(path, np.clip(x * 2.5, -1, 1), rate)
    plan = make("rewind_pullup", edit)
    assert plan["legs"][0]["layer"]["ease"]["db"] < 0


def test_record_that_stops_under_the_reply_gets_its_beat_back(edit):
    levels = [100] * (192 * 20)
    levels[48 * 20 : 53 * 20] = [0] * 100
    stems = edit.data_dir / "cache" / A / "stems"
    (stems / "levels.json").write_text(json.dumps({"drums": levels, "bass": levels, "other": levels}))
    bed = make("wordplay_blend", edit)["legs"][0]["layer"]["bed"]
    assert bed and bed["more"] != 0


@pytest.mark.parametrize("update", [{"verified": False}, {"verified": 1}, {"echo": "none"}, {"from": B}])
def test_wordplay_needs_a_verified_pair(edit, update):
    pair = json.loads(edit.pairings_path.read_bytes())["pairs"][0]
    change(edit.pairings_path, pairs=[pair | update])
    reject("wordplay_blend", window(edit, "wordplay_blend"), "no verified")
    reject("wordplay_blend", replace(edit, pairings_path=edit.data_dir / "missing"), "no verified")


def test_history(ctx):
    ctx = window(ctx, "theme_callback")
    reject("theme_callback", replace(ctx, played=(A, B)), "no earlier")
    reject("theme_callback", replace(ctx, played=("d" * 16,)), "no verified connection")


def test_keys(edit):
    change(edit.data_dir / "cache" / B / "analysis.json", key=dict(camelot="1A", name="", confidence=1))
    reject("acapella_over_beat", edit, "incompatible keys")
    reject("teaser", window(edit, "teaser"), "clash")


@pytest.mark.parametrize("name", REGISTRY)
def test_bad_args(name, ctx):
    ctx = window(ctx, name)
    for value in (-1, 2.5, True, "1", None, [], {}):
        reject(name, ctx, "invalid choices", {"entry": value})
    reject(name, ctx, "invalid choices", {"unsupported": 1})
    reject(name, replace(ctx, tempo=None), "invalid context")
    reject(name, replace(ctx, earliest_s=99), "ordered switch window")
    invalid = REGISTRY[name]("../elsewhere", B, ctx)
    assert isinstance(invalid, NotPossible) and "track id" in invalid.reason


@pytest.mark.parametrize("filename", ["analysis.json", "lyrics.json", "stems/bass.flac"])
def test_missing_inputs(edit, filename):
    (edit.data_dir / "cache" / A / filename).unlink()
    for name in REGISTRY:
        assert isinstance(REGISTRY[name](A, B, window(edit, name)), NotPossible)


def test_stale_plan(edit):
    plan = make("rewind_pullup", edit)
    sf.write(edit.data_dir / "cache" / B / "stems" / "vocals.flac", np.zeros(192 * 24000), 24000)
    with pytest.raises(ValueError, match="changed"):
        render(plan)


def test_whole_frames():
    assert int(whole_frame(97.3535)) == 97.3535 * SR
    assert abs(whole_frame(11.6) - 11.6 * SR) < 0.02


def test_old_clips_play_at_their_own_speed():
    clips = old(4, 8, ("drums", "bass"), shift=2)
    assert all(not c.follow and c.src == 6 and c.beats == 4 for c in clips)
    assert old(4, 4, ("drums",)) == []


def test_edge_vetoes(edit):
    from recipes.edges import Voice, clean, validate

    song = load(edit.data_dir, A)
    song.words.words[0].end = 3.5
    song.words.words = song.words.words[:1]
    assert not clean(song, 1.6, True)
    song = load(edit.data_dir, B)
    with pytest.raises(Impossible, match="overlap"):
        validate([Voice(song, 0, 4, 0), Voice(song, 4, 8, 3)], 7)


def test_a_line_sung_early_keeps_its_place_in_the_song():
    clip = Clip("b", 0, 64, 100, "vocals")
    ctx = SimpleNamespace(out=SimpleNamespace(bpm=120), in_=SimpleNamespace(fold=1))
    line = {"from": 3.0, "last": 8.0, "stop": 8.5, "to": 11.0, "by": 2.0}
    early_line = _ahead(clip, ctx, line, 0.8)
    assert early_line.at == pytest.approx(1.0, abs=0.05) and early_line.src == 103
    # All of it up to the next line is there, two beats early, and shut where that stretch ends.
    assert early_line.gain[-1] == (pytest.approx(9.0, abs=0.05), 0)
    assert early_line.echo is not None and early_line.at + early_line.beats >= 9.0


@pytest.mark.parametrize(
    ("ends", "drop", "spin"),
    [(24.2, 32, 2.0), (30.0, 32, 2.0), (31.86, 36, 4.0), (15.77, 20, 4.0), (30.5, 36, 4.0)],
)
def test_the_drop_waits_for_the_end_of_a_line(ends, drop, spin):
    assert after_line(ends, 16 if ends < 16 else 32, 2.0) == (drop, spin)


def test_a_spin_that_stops_the_drums_starts_after_the_old_line(edit):
    stem = edit.data_dir / "cache" / A / "stems" / "other.flac"
    x, rate = sf.read(stem)
    sf.write(stem, x * 0.001, rate)  # no melody to hear going back, so the whole record spins
    plan = make("rewind_pullup", edit)
    layer = plan["legs"][0]["layer"]
    assert layer["drums"] == 0
    native = engine_plan(plan)[1]
    (spin, *_) = [c for c in native.clips if c.fn is not None]
    assert spin.at >= layer["voice"]["stop"] - 0.1 and spin.at + spin.beats == pytest.approx(native.land)



def test_a_blend_has_one_voice_at_a_time():
    ctx = SimpleNamespace(out=SimpleNamespace(fold=1), in_=SimpleNamespace(fold=1))
    made = one_voice([Clip("a", 0, 64, 0), Clip("b", 0, 96, 0)], ctx, 29.5, 30.0)
    sung = {deck: [c for c in made if c.deck == deck and c.source == "mix"] for deck in "ab"}
    assert [(c.at, c.at + c.beats, c.src) for c in sung["a"]] == [(0, 29.5, 0)]
    assert [(c.at, c.at + c.beats, c.src) for c in sung["b"]] == [(30.0, 96.0, 30.0)]
    # Both beats go on as the engine has them.
    beds = {(c.deck, c.at, c.at + c.beats) for c in made if c.source == "drums"}
    assert beds == {("a", 29.5, 64.0), ("b", 0, 30.0)}
