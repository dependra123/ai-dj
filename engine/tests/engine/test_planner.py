import random

import pytest
from click_songs import click_song

from dj.contracts import PlannedTransition
from dj.engine import planner
from dj.engine.transitions import REGISTRY, TransitionContext

NO_STEMS = (frozenset(), frozenset())


def choose(old, new, **changes):
    settings = {
        "entered_s": 0.0, "free_from_s": 0.0, "now_s": 0.0, "plan": None, "skip": False, "last_chance": False,
        "recent": [], "stems": NO_STEMS, "sync_prep_s": 10.0, "wild": lambda ctx, look: None, "seed": 1,
    }  # fmt: skip
    return planner.plan_transition(old, new, **(settings | changes))


def test_moves_rotate_and_never_repeat():
    songs = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    recent = []
    for _ in range(8):
        recent.append(choose(*songs, recent=recent).name)
    assert set(recent) == {"bass_swap", "echo_out", "filter_fade"}
    assert all(a != b for a, b in zip(recent, recent[1:], strict=False))


def test_pickup_gets_the_drop_on_4():
    old = click_song(100, 200, tid="b" * 16)
    pickup = click_song(130, 200, first=15.3, vocals=[(15.05, 18.0)])
    assert choose(old, pickup).name == "drop_on_4"


def test_locked_rides_to_the_last_phrase():
    songs = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    free, locked = choose(*songs), choose(*songs, last_chance=True)
    assert locked.ctx.out.cue_s > free.ctx.out.cue_s and "locked" in locked.reason
    assert locked.ctx.out.cue_s > 200 - (16 + 8 + 1) * 2.4


def test_wild_move_from_the_dial_is_used(monkeypatch):
    from dj.engine.transitions.clean import DropOnOne

    class Wild(DropOnOne):
        name, tier = "test_wild", "wild"

    monkeypatch.setitem(REGISTRY, "test_wild", Wild())
    seen = []

    def dial(ctx: TransitionContext, look):
        assert look()["test_wild"].ctx.out.cue_s > 0
        seen.append(planner.energy_trend(ctx))
        return "test_wild", "the dice said so"

    choice = choose(click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16), wild=dial)
    assert choice.name == "test_wild" and "the dice said so" in choice.reason and seen == ["flat"]


def test_no_room_gives_a_reason_instead_of_a_choice():
    answer = choose(click_song(100, 30, tid="a" * 16), click_song(98, 200, tid="b" * 16), now_s=25.0)
    assert isinstance(answer, str) and "no phrase start" in answer


def test_own_pick_avoids_what_was_just_played(tmp_path, monkeypatch):
    songs = {f"{i}" * 16: click_song(90 + i, 60, tid=f"{i}" * 16) for i in range(6)}
    monkeypatch.setattr(planner, "cached_analysis", lambda config, tid: songs[tid].analysis)

    class Shelf:
        def tracks(self):
            return [song.track for song in songs.values()]

    played = ["0" * 16, "1" * 16, "2" * 16]
    track, why = planner.pick_song(Shelf(), None, songs["2" * 16], played, {"3" * 16}, random.Random(1))
    assert track.id in ("4" * 16, "5" * 16) and "tempo" in why


def test_lock_beats_a_plans_exit_but_keeps_the_rest_of_it():
    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    plan = PlannedTransition(
        from_id=old.id, to_id=new.id, transition="filter_fade", out_at_s=57, in_at_s=20, bars=4,
        stretch_ratio=1, tier="clean", reason="brain",
    )  # fmt: skip
    free, locked = choose(old, new, plan=plan), choose(old, new, plan=plan, last_chance=True)
    assert abs(free.ctx.out.cue_s - 57) < 10 and locked.ctx.out.cue_s > 170
    assert (locked.name, locked.ctx.bars, locked.ctx.in_.cue_s) == ("filter_fade", 4, free.ctx.in_.cue_s)


@pytest.mark.parametrize("move", ["bass_swap", "filter_fade"])
@pytest.mark.parametrize("line", [(62.0, 66.0), (70.0, 90.0), (56.0, 60.0)])
def test_trusted_lines_never_run_under_a_blend_or_fade(move, line):
    """The planned phrase is 58.1 to 77.3 s. The line starts inside it, runs out of it, or runs into it."""
    new = click_song(98, 200, tid="b" * 16)
    plan = PlannedTransition(
        from_id="a" * 16, to_id=new.id, transition=move, out_at_s=58.1, in_at_s=0.5, bars=8,
        stretch_ratio=1, tier="clean", reason="brain",
    )  # fmt: skip
    for confidence in (1.0, 0.3):
        old = click_song(100, 200, tid="a" * 16, vocals=[line], confidence=confidence)
        choice = choose(old, new, plan=plan)
        made = REGISTRY[choice.name].render(choice.ctx)
        start = choice.ctx.out.cue_s
        end = start + made.clips[0].gain[-1][0] * 0.6  # dry voice stops before the echo
        assert choice.name == move
        assert line[1] <= start or line[0] >= end - 0.01


def test_singing_all_the_way_gets_a_cut_in_a_gap_instead_of_a_fade():
    gaps = [(0.5 + 19.2 * i + 0.3, 0.5 + 19.2 * (i + 1) - 0.3) for i in range(10)]
    old = click_song(100, 200, tid="a" * 16, vocals=gaps)
    names = {
        choose(old, click_song(98, 200, tid="b" * 16), recent=recent).name
        for recent in ([], ["echo_out"], ["echo_out", "drop_on_1"], ["drop_on_1", "echo_out"])
    }
    assert names <= {"echo_out", "drop_on_1", "last_line"}


def test_a_broken_move_is_left_out_for_that_pair_only():
    a, b, c = (click_song(100 - i, 200, tid=t * 16) for i, t in enumerate("abc"))
    broken = {("bass_swap", a.id, b.id)}
    assert choose(a, b, broken=broken).name != "bass_swap"
    assert choose(a, c, broken=broken).name == "bass_swap"


def test_each_move_is_tried_once():
    old = click_song(100, 30, tid="a" * 16)
    answer = choose(old, click_song(98, 200, tid="b" * 16), now_s=25.0)
    assert answer.count("no bass_swap") == 1


@pytest.mark.parametrize("skip", [True, False])
def test_drop_on_one_is_last_even_if_planned(skip):
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    plan = PlannedTransition(
        from_id=a.id, to_id=b.id, transition="drop_on_1", out_at_s=58, in_at_s=0.5,
        bars=1, stretch_ratio=1, tier="clean", reason="brain",
    )
    args = dict(plan=plan, skip=skip, recent=["echo_out"])
    if not skip:  # a skip takes whatever leaves soonest
        assert choose(a, b, **args).name in {"echo_out", "filter_fade"}
        assert choose(a, b, broken={("echo_out", a.id, b.id)}, **args).name == "filter_fade"
    broken = {(n, a.id, b.id) for n in REGISTRY if n != "drop_on_1"}
    assert choose(a, b, broken=broken, **args).name == "drop_on_1"


def test_only_the_context_that_fits_can_win(monkeypatch):
    from dj.engine.transitions.clean import DropOnOne

    class Wild(DropOnOne):
        tier, min_bars = "wild", 4

        def fit(self, ctx):
            return float(ctx.bars == 4 and ctx.out.cue_s > 90)

    monkeypatch.setitem(REGISTRY, "trial", Wild())
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    choice = choose(a, b, wild=lambda *_: ("trial", "asked"))
    assert choice.name == "trial" and planner.fit(choice.name, choice.ctx) == 1
    monkeypatch.setattr(Wild, "fit", lambda self, ctx: 0)
    assert choose(a, b, wild=lambda *_: ("trial", "asked")).name == "echo_out"


def test_unsynced_wild_has_time_to_render(monkeypatch):
    from dj.engine.transitions.clean import DropOnOne

    class Wild(DropOnOne):
        tier = "wild"

    monkeypatch.setitem(REGISTRY, "trial", Wild())
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    choice = choose(a, b, now_s=68, wild=lambda *_: ("trial", "asked"))
    assert choice.name == "trial" and choice.ctx.out.cue_s >= 88


def test_echo_waits_for_a_measured_breath(monkeypatch):
    from dj.analysis.lyrics import RATE, Lyrics

    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    voice = [100] * (200 * RATE)
    voice[79 * RATE : 80 * RATE] = [0] * RATE
    words = Lyrics.model_construct(voice=voice, words=[])
    monkeypatch.setattr(planner.lyrics, "load", lambda tid: words if tid == a.id else None)
    choice = choose(a, b)
    assert choice.name == "echo_out" and not words.safe(choice.ctx.out.cue_s)
    plan = REGISTRY[choice.name].render(choice.ctx)
    stop = plan.clips[0].gain[-1][0]
    assert words.safe(choice.ctx.out.cue_s + stop * 0.6)
    assert stop < plan.land and plan.land % 4 == 0


@pytest.mark.parametrize("duration", [40, 158])
def test_late_safe_phrase_leaves_room(duration):
    a, b = click_song(100, 150), click_song(130, duration, tid="b" * 16)
    plan = PlannedTransition(
        from_id=a.id, to_id=b.id, transition="echo_out", out_at_s=70, in_at_s=duration - 0.05,
        bars=1, stretch_ratio=1, tier="clean", reason="late",
    )
    entry = choose(a, b, plan=plan).ctx.in_.cue_s
    assert duration - entry >= min(60, duration * 0.75)


def test_missing_words_use_stems_then_padded_spans_then_zero(monkeypatch):
    from dj.analysis import stems

    b = click_song(98, 150, tid="b" * 16, confidence=0)
    levels = [0] * 3000
    levels[8:2500] = [100] * 2492
    monkeypatch.setattr(stems, "stem_levels", lambda tid: {"vocals": levels} if tid == b.id else {})
    a = click_song(100, 150, vocals=[(3, 15)])
    assert choose(a, b).ctx.in_.cue_s == 0
    monkeypatch.setattr(stems, "stem_levels", lambda tid: {})
    assert choose(a, b).ctx.in_.cue_s == 0
    b = click_song(98, 150, tid=b.id, confidence=0.3, vocals=[(0.58, 130)])
    assert choose(a, b).ctx.in_.cue_s == 0


def test_no_double_voice_without_incoming_lyrics(monkeypatch):
    from dj.analysis import stems
    from dj.analysis.lyrics import Lyrics

    a, b = click_song(100, 150), click_song(98, 150, tid="b" * 16)
    voice = [100] * 7500
    for phrase in a.analysis.downbeats[::8]:
        at = round((phrase + 19.2) * 50)
        voice[at-10:at+10] = [0] * 20
    words = Lyrics.model_construct(voice=voice, words=[])
    monkeypatch.setattr(planner.lyrics, "load", lambda tid: words if tid == a.id else None)
    monkeypatch.setattr(stems, "stem_levels", lambda _: {"vocals": [0] * 20 + [100] * 2980})
    assert choose(a, b).name != "bass_swap"


def test_last_resort_takes_any_bar_and_waits_for_a_breath(monkeypatch):
    from dj.analysis.lyrics import Lyrics

    a, b = click_song(100, 150), click_song(130, 150, tid="b" * 16)
    voice = [100] * 7500
    voice[3000:3020] = [0] * 20  # the only breath, 60 s in and nowhere near a phrase
    words = Lyrics.model_construct(voice=voice, words=[])
    monkeypatch.setattr(planner.lyrics, "load", lambda tid: words if tid == a.id else None)
    broken = {(name, a.id, b.id) for name in REGISTRY if name != "last_line"}
    choice = choose(a, b, broken=broken)
    assert choice.name == "last_line"
    assert choice.ctx.out.cue_s + choice.ctx.exit_beat * 0.6 == pytest.approx(60, abs=0.05)
    spot = "last_line", round(choice.ctx.out.cue_s, 2), round(choice.ctx.in_.cue_s, 2)
    again = choose(a, b, broken=broken, spent={spot})
    assert (again.ctx.out.cue_s, again.ctx.in_.cue_s) != (choice.ctx.out.cue_s, choice.ctx.in_.cue_s)
    assert again.ctx.out.cue_s + again.ctx.exit_beat * 0.6 == pytest.approx(60, abs=0.05)


@pytest.mark.parametrize(("bars", "fits"), [(8, True), (48, False)])
def test_a_long_move_may_not_run_past_the_new_song(monkeypatch, bars, fits):
    """A move can play the new song for many bars before it lets go. The whole of it has to be there."""
    from dataclasses import replace

    from dj.engine.transitions.clean import DropOnOne

    class Long(DropOnOne):
        name, tier = "trial", "wild"

        def settings(self, ctx):
            return {}

        def render(self, ctx):
            plan = super().render(ctx)
            last = replace(plan.clips[-1], beats=bars * 4.0)
            end = last.at + last.beats
            return replace(plan, clips=(*plan.clips[:-1], last), end=end, tail_end=end)

    monkeypatch.setitem(REGISTRY, "trial", Long())
    a, b = click_song(100, 200), click_song(130, 100, tid="b" * 16)
    assert (choose(a, b, wild=lambda *_: ("trial", "asked")).name == "trial") == fits


def test_a_skip_takes_the_soonest_change_of_all_moves():
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    soon = choose(a, b, skip=True, now_s=23.0)
    assert soon.name == "last_line" and planner.lands_at(soon) < 33  # the next phrase is at 38.9 s
    alone = [
        choose(a, b, skip=True, now_s=23.0, broken={(n, a.id, b.id) for n in REGISTRY if n != name})
        for name in ("echo_out", "filter_fade", "drop_on_1", "last_line")
    ]
    assert planner.lands_at(soon) == min(planner.lands_at(choice) for choice in alone)


def test_tricks_are_offered_when_only_the_last_resort_is_left(monkeypatch):
    from dj.engine.transitions.clean import DropOnOne

    class Wild(DropOnOne):
        name, tier = "trial", "wild"

    monkeypatch.setitem(REGISTRY, "trial", Wild())
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    broken = {(n, a.id, b.id) for n in REGISTRY if n not in ("trial", "last_line")}
    assert choose(a, b, broken=broken).name == "last_line"
    assert choose(a, b, broken=broken, wild=lambda *_: ("trial", "asked")).name == "trial"
