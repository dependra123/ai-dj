"""Which mixes are kept, and which one is played. No audio."""

import pytest

from dj.contracts import MixRecipe
from dj.mixplan import best, cli
from dj.mixplan.score import Rating, keep, liking
from dj.mixplan.store import PairPlan

A, B = "0" * 16, "1" * 16


def recipe(move, tier="clean", score=0.5, key=None, leaves=60.0, versions=None):
    return MixRecipe(
        id=key or move, from_id=A, to_id=B, transition=move, tier=tier, out_at_s=60, in_at_s=0, lands_at_s=0,
        bars=4, stretch_ratio=1, seed=1, settings={"mix": {"leaves_s": leaves, "entry_s": 0}}, clips=[],
        versions=versions or {}, checks=[], score=score, reason="measured", audio_hash="x", created_at="now",
    )  # fmt: skip


def names(recipes):
    return [r.transition for r in recipes]


def test_keeps_three_with_a_calm_one_and_a_trick():
    tricks = [recipe(f"trick{i}", "wild", 0.9 - i / 100) for i in range(4)]
    kept, dropped = keep([*tricks, recipe("echo_out", score=0.3), recipe("filter_fade", score=0.4)])
    assert names(kept) == ["trick0", "filter_fade", "echo_out"]
    assert set(dropped) == {"trick1", "trick2", "trick3"}
    assert all(r.reason.startswith("Kept: ") for r in kept)
    assert all(why.startswith("Dropped: behind ") for why in dropped.values())


def test_two_moves_when_two_pass_even_if_one_is_far_better():
    same = [recipe("echo_out", score=0.9 - i / 100, key=f"e{i}") for i in range(4)]
    kept, _ = keep([*same, recipe("last_line", score=0.1)])
    assert len(kept) == 3 and len(set(names(kept))) == 2
    assert len(keep(same)[0]) == 3  # alone, one move may fill the places
    assert keep([]) == ([], {})


def test_thumbs_down_is_never_kept_and_one_tap_does_not_ban_the_move():
    mixes = [recipe("echo_out", score=0.6, key="bad"), recipe("echo_out", score=0.5, key="good")]
    kept, dropped = keep(mixes, [Rating("bad", "echo_out", up=False)])
    assert [r.id for r in kept] == ["good"]
    assert kept[0].score == pytest.approx(0.45)
    assert "thumbs down" in dropped["bad"]
    assert mixes[1].score == 0.5  # what was measured stays as it was


def test_the_last_thumb_on_a_recipe_counts():
    assert liking([Rating("x", "echo_out", False), Rating("x", "echo_out", True)]) == {"echo_out": 0.05}
    assert liking([Rating(str(i), "echo_out", True) for i in range(50)])["echo_out"] == 0.2


def test_chaos_zero_is_calm_and_above_it_a_trick_comes_first():
    mixes = [recipe("echo_out", score=0.9), recipe("fake_drop", "spicy", 0.4)]
    assert best.choose(mixes, 0, []).transition == "echo_out"
    assert best.choose(mixes, 2, []).transition == "fake_drop"
    assert best.choose(mixes[1:], 0, []) is None
    assert best.choose(mixes[:1], 3, []).transition == "echo_out"


def test_no_move_three_times_in_ten_changes_while_another_fits():
    mixes = [recipe("echo_out", score=0.9), recipe("filter_fade", score=0.2)]
    played = []
    for _ in range(40):
        played.append(best.choose(mixes, 0, played).transition)
    # With only two moves both run out, so one comes back. Neither may take over.
    assert max(played[-10:].count(m) for m in set(played)) <= 6
    assert best.choose(mixes, 0, ["echo_out", "x", "echo_out", "y"]).transition == "filter_fade"
    assert best.choose(mixes, 0, ["echo_out", "echo_out", *"abcdefghi"]).transition == "echo_out"
    assert best.choose(mixes[:1], 0, ["echo_out"] * 9).transition == "echo_out"


def test_simulate_follows_the_dial_even_if_another_trick_scores_higher(monkeypatch):
    from dj.brain.chaos import ChaosDial
    from dj.contracts import WildDecision
    from dj.mixplan import pairs

    mixes = [recipe("fake_drop", "spicy", 0.9), recipe("reverse_swell", "spicy", 0.4)]
    pair = PairPlan(from_id=A, to_id=B, seconds=1, kept=mixes, dropped={}, tried=[])
    monkeypatch.setattr(pairs, "likely", lambda _: [(A, B)])
    decision = WildDecision(go=True, move="reverse_swell", reason="test")
    monkeypatch.setattr(ChaosDial, "decide", lambda *_: decision)
    assert cli.simulate([pair], {}, 2, 3, 1) == [mixes[1]]
