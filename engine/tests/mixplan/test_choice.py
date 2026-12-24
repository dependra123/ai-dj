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


@pytest.fixture
def book(monkeypatch):
    """Put recipes in the snapshot. candidates() may not touch the disk."""
    real = best.candidates

    def watched(*args, **more):
        with monkeypatch.context() as patch:  # only here: pytest reads files itself to show a failure
            patch.setattr("builtins.open", lambda *_, **__: touched.append("open"))
            patch.setattr("os.stat", lambda *_, **__: touched.append("stat"))
            found = real(*args, **more)
        assert not touched
        return found

    touched = []
    monkeypatch.setattr(best, "candidates", watched)

    def fill(*recipes):
        made = best.Book(None)
        made._pairs[A, B] = tuple(best.Entry.of(r, r.model_dump_json().encode()) for r in recipes)
        monkeypatch.setattr(best, "_book", made)

    return fill


CALM = recipe("echo_out", score=0.4), recipe("filter_fade", score=0.3)
TRICKS = recipe("backspin", "spicy", 0.6), recipe("stutter", "spicy", 0.9), recipe("house_flip", "wild", 0.8)


def test_candidates_are_the_calm_one_and_the_tricks_best_first(book):
    book(*CALM, *TRICKS)
    found = best.candidates(A, B, [])
    assert found.calm == CALM[0]
    assert names(found.tricks) == ["stutter", "house_flip", "backspin"]
    # The move just played goes back a place.
    assert names(best.candidates(A, B, ["stutter"]).tricks) == ["house_flip", "stutter", "backspin"]
    assert best.candidates(B, A, []) == (None, [])


def test_candidates_leave_out_down_failed_early_and_overplayed(book):
    late = [r.model_copy(update={"settings": {"mix": {"leaves_s": 90.0, "entry_s": 0}}}) for r in TRICKS]
    book(*CALM, *late)
    found = best.candidates(A, B, [], failed={"echo_out", "stutter"}, down={"backspin"})
    assert found.calm == CALM[1] and names(found.tricks) == ["house_flip"]
    found = best.candidates(A, B, [], after_s=70)
    assert found.calm is None and len(found.tricks) == 3
    twice = ["stutter", "stutter", "bass_swap"]
    assert "stutter" not in names(best.candidates(A, B, twice).tricks)
    only = {"echo_out", "filter_fade", "backspin", "house_flip"}
    assert names(best.candidates(A, B, twice, failed=only).tricks) == ["stutter"]  # nothing else is left


def test_tricks_come_in_the_order_best_recipe_would_give_them(book):
    book(*CALM, *TRICKS)
    recent, gone, one_by_one = ["house_flip", "x", "stutter", "house_flip"], set(), []
    while (one := best.best_recipe(A, B, 3, recent, down=gone)).tier != "clean":
        one_by_one.append(one)
        gone.add(one.id)
    assert best.candidates(A, B, recent).tricks == one_by_one and len(one_by_one) == 2


def test_candidates_never_raise(book, monkeypatch):
    assert best.candidates(A, B, None) == (None, [])
    book(*CALM)
    assert best.candidates(A, B, None) == (None, [])
    best._book._pairs[A, B] = (best.Entry("x", "echo_out", "clean", 1.0, 60.0, b"not a recipe"),)
    assert best.candidates(A, B, []) == (None, [])


def test_a_disabled_move_is_no_candidate(book):
    from dj.engine.transitions.wild import enable

    book(*CALM, *TRICKS)
    try:
        enable("stutter", False)
        assert names(best.candidates(A, B, []).tricks) == ["house_flip", "backspin"]
    finally:
        enable("stutter")


def test_the_snapshot_holds_few_objects(book):
    """Every one of them is visited by each full garbage collection, with the interpreter held."""
    import gc

    book(*CALM)
    entry = best._book._pairs[A, B][0]
    assert not [x for x in gc.get_referents(entry) if gc.is_tracked(x) and not isinstance(x, type)]
