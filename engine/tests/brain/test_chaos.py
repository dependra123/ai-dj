import random

import pytest

from dj.brain import ChaosDial, Library, wild_candidates
from dj.contracts import ChaosContext

MOVES = [{"move": m, "fit": f} for m, f in (("a", 0.9), ("b", 0.8), ("c", 0.7), ("d", 0.6))]


def ctx(**over):
    values = dict(
        level=3, transitions_since_wild=4, both_analysed=True, stems_ready=True, bars_to_phrase=8,
        cuts_vocal=False, energy_trend="flat", candidates=MOVES, last_move=None, go_crazy=False,
        hype_request=False, seed=0,
    )
    return ChaosContext(**(values | over))


def rate(n=4000, **over):
    dial = ChaosDial()
    return sum(dial.decide(ctx(seed=s, **over)).go for s in range(n)) / n


@pytest.mark.parametrize("level, odds", [(0, 0), (1, 0.08), (2, 0.15), (3, 1)])
def test_dice(level, odds):
    assert rate(level=level) == pytest.approx(odds, abs=0.02)


def test_every_second_mix_is_a_trick_at_three():
    dial = ChaosDial()

    def night(seed, misses=0.0):
        """The moves of 2000 mixes in a row. `misses`: how often no trick fits the pair."""
        luck, played, since, last = random.Random(seed), [], 0, None
        for n in range(2000):
            candidates = [] if luck.random() < misses else MOVES
            context = ctx(transitions_since_wild=since, last_move=last, candidates=candidates, seed=n)
            decision = dial.decide(context)
            since, last = (0, decision.move) if decision.go else (since + 1, last)
            played.append(decision.move)
        return played

    played = night(1)
    assert sum(m is not None for m in played) / len(played) == pytest.approx(0.55, abs=0.03)
    assert not any(all(m is None for m in played[i : i + 3]) for i in range(len(played)))
    assert sum(m is not None for m in night(2, misses=0.25)) / 2000 == pytest.approx(0.46, abs=0.03)
    tricks = [m for m in played if m]
    assert all(a != b for a, b in zip(tricks, tricks[1:], strict=False))


def test_only_the_last_trick_fits_so_the_mix_is_clean():
    for forced in (False, True):
        decision = ChaosDial().decide(ctx(candidates=MOVES[:1], last_move="a", go_crazy=forced))
        assert not decision.go and "no wild move fits" in decision.reason


def test_hype_raises_the_odds_but_not_from_zero():
    assert rate(level=1, hype_request=True) == pytest.approx(0.16, abs=0.02)
    assert rate(level=0, hype_request=True, n=200) == 0


GATES = [
    (dict(transitions_since_wild=3, level=2), "3 of 4", False),
    (dict(both_analysed=False), "not analysed", True),
    (dict(stems_ready=False), "stems", True),
    (dict(bars_to_phrase=9), "9 bars", True),
    (dict(cuts_vocal=True), "vocal", True),
    (dict(energy_trend="falling", level=2), "falling", False),
]


@pytest.mark.parametrize("broken, words, holds_for_go_crazy", GATES)
def test_every_gate(broken, words, holds_for_go_crazy):
    for seed in range(100):
        decision = ChaosDial().decide(ctx(seed=seed, **broken))
        assert not decision.go and decision.move is None and words in decision.reason
    forced = ChaosDial().decide(ctx(go_crazy=True, **broken))
    assert forced.go is not holds_for_go_crazy


def test_rising_energy_is_fine():
    assert rate(energy_trend="rising", level=2, n=1000) > 0.1
    assert rate(energy_trend="falling", n=100) == 1  # at 3 a dip is no reason to stay calm


def test_go_crazy_forces_it_even_at_zero():
    for seed in range(100):
        decision = ChaosDial().decide(ctx(go_crazy=True, level=0, transitions_since_wild=0, seed=seed))
        assert decision.go and "Go crazy" in decision.reason


def test_picks_from_the_top_three():
    picks = {ChaosDial().decide(ctx(go_crazy=True, seed=s)).move for s in range(200)}
    assert picks == {"a", "b", "c"}


def test_never_the_same_trick_twice():
    picks = {ChaosDial().decide(ctx(go_crazy=True, last_move="a", seed=s)).move for s in range(200)}
    assert picks == {"b", "c", "d"}


def test_nothing_fits():
    for candidates in ([], [{"move": "a", "fit": 0}], [{"move": "x", "fit": 1}]):
        decision = ChaosDial().decide(ctx(go_crazy=True, candidates=candidates, last_move="x"))
        assert not decision.go and "no wild move fits" in decision.reason


def test_every_decision_is_logged(tmp_path, caplog):
    library = Library(tmp_path / "dj.db")
    dial = ChaosDial(library)
    with caplog.at_level("INFO"):
        yes = dial.decide(ctx(go_crazy=True))
        no = dial.decide(ctx(level=0))
    assert yes.reason in caplog.text and no.reason in caplog.text
    newest, oldest = library.decisions()
    assert (oldest["tier"], oldest["transition"]) == ("wild", yes.move)
    assert newest["reason_json"]["reason"] == no.reason


def test_wild_fit(crate):
    slow, same, fast = (
        crate.make_analysis("0" * 16, bpm=90),
        crate.make_analysis("1" * 16, bpm=91),
        crate.make_analysis("2" * 16, bpm=120),
    )
    close = {c.move for c in wild_candidates(slow, same)}
    far = {c.move for c in wild_candidates(slow, fast)}
    assert {"acapella_over_beat", "double_drop", "intro_loop"} <= close and "tempo_jump" not in close
    assert "tempo_jump" in far and not far & {"acapella_over_beat", "double_drop", "intro_loop"}
    assert "same_song_switch" in {c.move for c in wild_candidates(slow, same, same_song=True)}
