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
        "recent": [], "stems": NO_STEMS, "sync_prep_s": 10.0, "wild": lambda ctx, at_s: None, "seed": 1,
    }  # fmt: skip
    return planner.plan_transition(old, new, **(settings | changes))


def test_moves_rotate_and_never_repeat():
    songs = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    recent = []
    for _ in range(8):
        recent.append(choose(*songs, recent=recent).name)
    assert set(recent) == {"bass_swap", "echo_out", "filter_fade", "drop_on_1"}
    assert all(a != b for a, b in zip(recent, recent[1:], strict=False))


def test_pickup_gets_the_drop_on_4():
    old = click_song(100, 200, tid="b" * 16)
    pickup = click_song(130, 200, first=15.3, vocals=[(14.95, 18.0)])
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

    def dial(ctx: TransitionContext, at_s: float):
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
        end = start + (made.clips[0].at + made.clips[0].beats) * 0.6
        assert choice.name == move
        if confidence == 1.0:
            assert line[1] <= start or line[0] >= end - 0.01
        else:
            assert start == pytest.approx(58.1)  # a guess doesn't count


def test_singing_all_the_way_gets_a_cut_in_a_gap_instead_of_a_fade():
    gaps = [(0.5 + 19.2 * i + 0.3, 0.5 + 19.2 * (i + 1) - 0.3) for i in range(10)]
    old = click_song(100, 200, tid="a" * 16, vocals=gaps)
    names = {
        choose(old, click_song(98, 200, tid="b" * 16), recent=recent).name
        for recent in ([], ["echo_out"], ["echo_out", "drop_on_1"], ["drop_on_1", "echo_out"])
    }
    assert names <= {"echo_out", "drop_on_1"}


def test_a_broken_move_is_left_out_for_that_pair_only():
    a, b, c = (click_song(100 - i, 200, tid=t * 16) for i, t in enumerate("abc"))
    broken = {("bass_swap", a.id, b.id)}
    assert choose(a, b, broken=broken).name != "bass_swap"
    assert choose(a, c, broken=broken).name == "bass_swap"


def test_each_move_is_tried_once():
    old = click_song(100, 30, tid="a" * 16)
    answer = choose(old, click_song(98, 200, tid="b" * 16), now_s=25.0)
    assert answer.count("no bass_swap") == 1
