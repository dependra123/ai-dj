"""Pair-specific timing and recipe tests. No library files needed."""

import json
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from singers import context

from dj.engine.dsp import SR
from dj.engine.fx import Groove, ReverseSwell, SnareBuild
from dj.engine.tempo import TempoMap
from dj.engine.transitions import REGISTRY
from dj.engine.transitions.wild import PORTS, rules
from dj.engine.transitions.wild.hand import Pulse
from dj.engine.transitions.wild.sample16 import (
    ANSWER_LEAD_S,
    Held,
    after_grunt,
    answer,
    answering,
    line_starts,
    no_beat_yet,
    unbroken,
)
from dj.engine.transitions.wild.song import Part, Sung


@pytest.fixture
def arrange(data, monkeypatch):
    # Mark lines deterministically so the plans can be inspected even at a different tempo.
    old, new = data
    monkeypatch.setattr(Part, "known", True)
    monkeypatch.setattr(Part, "lines", [Sung(i, i + 6, i + 5, 1.) for i in range(0, 40, 8)])
    monkeypatch.setattr(Part, "landing", lambda self: (16., 16.))
    monkeypatch.setattr(Part, "voice_in", lambda self, at: at)
    monkeypatch.setattr(Part, "finished", lambda *args: True)
    monkeypatch.setattr(Part, "between_words", lambda *args: True)
    monkeypatch.setattr(Part, "sings", lambda *args: False)
    monkeypatch.setattr(Part, "before_a_hook", lambda *args: False)
    monkeypatch.setattr(Part, "uncovers", lambda *args: False)
    monkeypatch.setattr(Part, "word_starts", lambda self, x, y: [(y - 1, y - .5)])
    monkeypatch.setattr("dj.engine.transitions.wild.sample16.fits_over", lambda *args: True)

    def make(name, left="old", right="new", bpm=100., incoming=100., fold=1.):
        move = REGISTRY[name]
        ctx = context(old, new[95.], move.min_bars)
        ctx = replace(ctx, out=replace(ctx.out, track_id=left, bpm=bpm),
                      in_=replace(ctx.in_, track_id=right, bpm=incoming, fold=fold))
        s = move.settings(ctx)
        assert s["move"] == name
        plan = move.replay(ctx, json.loads(json.dumps(s)))
        assert plan == move.render(ctx)
        assert plan.land == s["land"]
        assert plan.clips[-1].deck == "b" and plan.clips[-1].source == "mix"
        return plan, s

    return make


def test_call(arrange):
    plan, s = arrange("call_and_response", "22ee9fa6", "43a37adf", 93.4, 93.4)
    drums = [c for c in plan.clips if c.source == "drums" and s["begin"] <= c.at < plan.land - 8
             and not isinstance(c.fn, Groove)]  # fmt: skip
    # The roll overlays the alternating cuts in the last eight beats.
    (roll,) = [c for c in drums if isinstance(c.fn, SnareBuild)]
    assert roll.deck == "b" and roll.beats == 8
    assert roll.at == pytest.approx(s["begin"] + 40 + s["feel_ms"] * 93.4 / 60000)
    drums = [c for c in drums if c is not roll]
    assert [c.beats for c in drums] == [8, 8, 4, 4, 4, 4, 2, 2, 2, 2, 2, 2, .5, .5, .5, .5, 2]
    assert "".join(c.deck for c in drums) == "ab" * 8 + "a"
    assert drums[4].src == drums[0].src
    said = [c for c in plan.clips if c.source == "vocals"]
    assert len(said) == 19
    assert said[0].echo is None and said[1].echo is not None  # only the first line lost its echo


@pytest.mark.parametrize("a,b,old,new,fold,count", [
    ("1075a0fd", "f248d0d3", 100, 150, 2., 16),
    ("c452453d", "eb6b79b4", 156, 104, .5, 24),
])
def test_pivot(arrange, a, b, old, new, fold, count):
    plan, s = arrange("tempo_pivot", a, b, old, new, fold)
    clock = TempoMap(list(plan.tempo))
    assert clock.seconds(plan.land) - clock.seconds(s["begin"]) == pytest.approx(count * 60 / old)
    pulse = next(c for c in plan.clips if isinstance(c.fn, Pulse))
    assert pulse.src_beats == count and pulse.at + pulse.beats == plan.land
    chant = [c for c in plan.clips if c.deck == "a" and c.source == "vocals"]
    assert len(chant) == (a == "c452453d")  # POWER's, which the listener asked for
    for c in chant:
        singer = next(c for c in plan.clips if c.deck == "b" and c.source == "vocals")
        assert s["begin"] - .5 <= c.at and c.at + c.beats <= singer.at  # never two voices
        bed = next(c for c in plan.clips if c.deck == "a" and c.source == "bass" and isinstance(c.fn, Pulse))
        # On the same clock as its own beat, and in its own place on it.
        assert c.src_beats / c.beats == pytest.approx(bed.src_beats / bed.beats)
        assert (c.at - bed.at) * 24 / bed.beats == pytest.approx(c.src - bed.src)


def test_replies(arrange):
    plan, s = arrange("argument", "f248d0d3", "c452453d", 150, 150)
    replies = [c for c in plan.clips if c.deck == "a" and c.source == "vocals"]
    assert [c.src for c in replies] == pytest.approx([s["left"][x] for x in ("146", "149.9", "177.85")])
    assert [c.at - s["begin"] for c in replies] == pytest.approx([10, 25.9, 41.85])


def test_juggle(arrange, monkeypatch):
    monkeypatch.setattr(Part, "sings", lambda *args: True)
    plan, s = arrange("beat_juggle")
    start = plan.land - 16
    beds = [c for c in plan.clips if c.source == "bass" and start <= c.at < plan.land]
    assert [c.at - start for c in beds] == [0, 4, 8, 10, 12, 13, 14, 14.5, 15, 15.5]  # b5.py, `pat`
    assert "".join(c.deck for c in beds) == "ab" * 5
    (voice,) = [c for c in plan.clips if c.source == "vocals"]
    assert voice.deck == "b" and voice.at + voice.beats == plan.land  # the new singer goes straight through


def test_bridge(arrange, monkeypatch):
    monkeypatch.setattr(Part, "lines", [Sung(i, i + 10, i + 9, 1.) for i in range(0, 40, 8)])
    plan, s = arrange("voice_bridge", incoming=106.)
    assert plan.tempo == ((plan.land - 16, 100.), (plan.land, 106.))
    voice = next(c for c in plan.clips if c.source == "vocals")
    x, y, _ = s["line"]
    assert voice.deck == "a" and voice.at < plan.land < voice.at + y - x
    assert (voice.at - x) % 4 == pytest.approx(0)
    assert voice.echo is None


def _levels(silent, levels=True):
    """A new song whose stems play in every beat of the climb to a drop at 16 but the `silent` ones."""
    return SimpleNamespace(
        side=SimpleNamespace(fold=1.), levels={"drums": [100]} if levels else {},
        plays=lambda stem, x, y: 0. if int(x) in silent else 1.,
    )  # fmt: skip


def test_bridge_fills_a_break_in_the_new_song_once_its_beat_is_up():
    assert unbroken(_levels(()), 16) == [(0, 16, 0)]
    assert unbroken(_levels((12, 13)), 16) == [(0, 12, 0), (12, 2, 4), (14, 2, 0)]
    assert unbroken(_levels((2, 3)), 16) == [(0, 16, 0)]  # before the beat is up, a rest is the song's own
    assert unbroken(_levels((9, 13)), 16) == [(0, 9, 0), (9, 1, 4), (10, 3, 0), (13, 1, 8), (14, 2, 0)]
    assert unbroken(_levels((12, 13), levels=False), 16) == [(0, 16, 0)]


def test_bridge_loops_the_new_song_over_its_break(arrange, monkeypatch):
    monkeypatch.setattr(Part, "lines", [Sung(i, i + 10, i + 9, 1.) for i in range(0, 40, 8)])
    monkeypatch.setattr("dj.engine.transitions.wild.sample16.unbroken",
                        lambda *args: [(0, 12, 0), (12, 2, 4), (14, 2, 0)])
    plan, s = arrange("voice_bridge", incoming=106.)
    start = plan.land - 16
    for stem in ("drums", "other"):
        parts = [c for c in plan.clips if c.deck == "b" and c.source == stem and c.at < plan.land]
        assert [(c.at - start, c.beats) for c in parts] == [(0, 12), (12, 2), (14, 2)]
        assert [c.src - s["src"] for c in parts] == pytest.approx([-16, -8, -2], abs=.1)


@pytest.mark.parametrize("silent", [False, True])
def test_bridge_climb_rises_when_the_new_song_has_no_beat_yet(arrange, monkeypatch, silent):
    monkeypatch.setattr(Part, "lines", [Sung(i, i + 10, i + 9, 1.) for i in range(0, 40, 8)])
    monkeypatch.setattr("dj.engine.transitions.wild.sample16.no_beat_yet", lambda *args: silent)
    plan, _ = arrange("voice_bridge", incoming=106.)
    start = plan.land - 16
    drums = next(c for c in plan.clips if isinstance(c.fn, Held))
    hats = [c for c in plan.clips if isinstance(c.fn, Groove)]
    assert drums.gain[0] == (start, 1.2 if silent else 1.6)
    assert hats and all(c.gain[0][1] == (.5 if silent else .9) for c in hats if c.at == start)


def test_bridge_knows_when_the_new_song_has_no_beat_yet():
    def song(level):
        side = SimpleNamespace(fold=1.)
        return SimpleNamespace(side=side, levels={"drums": [1]}, plays=lambda *args: level)

    assert no_beat_yet(song(.1), 16)
    assert not no_beat_yet(song(.6), 16)


@pytest.mark.parametrize("level", [.5, 1.5])
def test_held_turns_down_only_what_would_be_heard_over_the_ceiling(level):
    audio = np.zeros((SR, 2), np.float32)
    audio[::SR // 4] = .2
    audio[SR // 2] = level
    held = Held(lambda x, fx: x.copy(), 1., ((0., 1.), (1., 1.)), ((0., 10.), (1., 10.)), .7)
    made = held(audio, SimpleNamespace(sample_rate=SR))
    if level < 1:
        assert np.array_equal(made, audio)
    else:
        assert np.abs(made).max() <= 1.05 and np.abs(made).max() > .9
        assert made[SR // 4, 0] == pytest.approx(.2)  # away from the peak nothing moved


def test_tag(arrange, monkeypatch):
    monkeypatch.setattr(Part, "sings", lambda self, x, y: y - x == 8)
    plan, s = arrange("spoken_tag")
    tag = next(c for c in plan.clips if c.deck == "b" and c.source == "vocals")
    assert tag.src == s["enters"] and tag.at + tag.beats == pytest.approx(plan.land)
    assert tag.at - (plan.land - 8) == pytest.approx(s["enters"] - s["first"])
    # The old beat plays under it, bass and drums to the last beat, and its drums ring on past the change.
    old = {x: [(c.at, c.at + c.beats) for c in plan.clips if c.deck == "a" and c.source == x]
           for x in ("bass", "drums")}  # fmt: skip
    assert old["bass"] == [(plan.land - 8, plan.land)]
    assert old["drums"] == [(plan.land - 8, plan.land - 2), (plan.land - 2, plan.land + 4)]
    melody = next(c for c in plan.clips if c.deck == "b" and c.source == "other")
    assert (melody.at, melody.src) == (plan.land - 4, s["src"] - 4) and melody.gain[0][1] < melody.gain[-1][1]
    assert plan.tempo[0][0] == plan.land - 8 and plan.tempo[1][0] == plan.land


def test_climb(arrange):
    plan, s = arrange("gear_shift", bpm=106., incoming=126.)
    assert plan.tempo == ((plan.land - 16, 106.), (plan.land, 126.))
    chops = [c for c in plan.clips if c.source == "vocals" and c.deck == "a"]
    assert {c.src for c in chops} == {s["word"][0]} and s["chops_words"]
    assert [c.at - plan.land + 16 for c in chops] == [0, 2, 4, 6, 8, 9, 10, 11, 12, 12.5, 13, 13.5]
    assert sum(isinstance(c.fn, Groove) and c.fn.kind == "jersey" for c in plan.clips) == 4
    assert chops[-1].at + chops[-1].beats > plan.land  # its echo rings over the drop
    (tail,) = [c for c in plan.clips if c.deck == "a" and c.at == plan.land]
    assert tail.source == "drums" and tail.gain[-1] == (plan.land + 4, 0.)
    # No bare cut at the end: the drop's swell leads in and the old melody echoes out over it.
    (swell,) = [c for c in plan.clips if isinstance(c.fn, ReverseSwell)]
    assert swell.deck == "b" and swell.at + swell.beats == plan.land
    (echo,) = [c for c in plan.clips if c.source == "other" and c.echo]
    assert echo.echo.send[-1] == (plan.land, 0.) and echo.echo.wet[-1] == (plan.land + 3, 0.)


@pytest.mark.parametrize("move", PORTS)
def test_no_words(data, move):
    old, new = data
    ctx = context(old, new[95.], move.min_bars)
    bare = replace(ctx, out=replace(ctx.out, stems=frozenset()))
    assert "covered cut" in move.render(bare).notes


def test_take_leaves_past_the_fourth_bar(arrange, monkeypatch):
    # A breath in bar 6 is before the next 8-bar cue, so it must not be passed over.
    monkeypatch.setattr(Part, "lines", [Sung(18., 23., 22., 1.)])
    _, s = arrange("argument", "f248d0d3", "c452453d", 150, 154)
    assert s["begin"] == 24


def test_a_pulsed_voice_is_still_a_voice(arrange):
    """The rules must see the chant, or two voices at once would go unnoticed."""
    plan, s = arrange("tempo_pivot", "c452453d", "eb6b79b4", 156, 104, .5)
    chant = next(c for c in plan.clips if c.deck == "a" and c.source == "vocals")
    assert rules._sings(chant)
    side = SimpleNamespace(bpm=100., fold=1.)
    assert rules._passed(chant, side, chant.at + chant.beats, 0.) == pytest.approx(chant.src_beats * .6)


def _singer(words, level=0.0):
    """One song beat a second, cue at 0, saying these (start, end, text) words."""
    said = [SimpleNamespace(start=a, end=b, text=t) for a, b, t in words]
    return SimpleNamespace(
        words=SimpleNamespace(words=said, level=lambda x, y: level), src=lambda t: t, time=lambda x: x,
        side=SimpleNamespace(fold=1.0), carries=lambda x, y: True,
    )  # fmt: skip


def test_tag_skips_a_grunt():
    tag = [(11.5, 11.8, "heh"), (11.9, 12.1, "one"), (12.1, 12.4, "two")]
    assert after_grunt(_singer(tag), 11.48, 15.) == 11.9
    assert after_grunt(_singer(tag, level=1.), 11.48, 15.) == 11.48  # no quiet before the word: leave it
    assert after_grunt(_singer(tag[1:]), 11.48, 15.) == 11.48  # a real first word stays


def test_bridge_answers():
    words = [(160.0, 162.0, "one,"), (163.0, 164.0, "two"), (164.1, 165.0, "three")]
    b = _singer(words)
    starts = line_starts(b)
    assert starts == [163.0]
    voice = answer(b, starts, 160., 26.)  # the old line ends at beat 26, the word is at beat 27
    assert voice == 163.0 - ANSWER_LEAD_S
    assert answer(b, starts, 160., 28.) is None  # the old line is still singing
    assert answer(b, starts, 160., 22.) is None  # too long after it to answer


SETTINGS = [(None, True), ("on", True), ("off", False), (" OFF ", False), ("0", False)]


@pytest.mark.parametrize(("value", "on"), SETTINGS)
def test_answer_setting(arrange, monkeypatch, value, on):
    monkeypatch.delenv("VOICE_BRIDGE_ANSWER", raising=False)
    if value is not None:
        monkeypatch.setenv("VOICE_BRIDGE_ANSWER", value)
    assert answering() is on
    monkeypatch.setattr(Part, "lines", [Sung(i, i + 10, i + 9, 1.) for i in range(0, 40, 8)])
    # A line that could be answered: a new word lands one beat after where the old line would end.
    def answered(b, starts, src, stop):
        return src + stop + 1 - 24 if starts else None

    monkeypatch.setattr("dj.engine.transitions.wild.sample16.line_starts", lambda b: [0.])
    monkeypatch.setattr("dj.engine.transitions.wild.sample16.answer", answered)
    plan, s = arrange("voice_bridge", incoming=106.)
    x, y, _ = s["line"]
    handed_over = s["voice"] == pytest.approx(s["src"] + 8 + s["into"] + y - x + 1 - 24)
    assert handed_over is on
