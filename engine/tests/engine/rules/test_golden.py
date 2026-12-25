"""The listener's own verdicts are the test: what he approved passes, what he rejected fails.

golden/golden.json holds measurements only. golden/measure.py makes it again from the audio, on the PC that
has it.
"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from dj.engine.transitions.wild import limits
from dj.engine.transitions.wild.rules import Facts, allowance, judge

GOLDEN = json.loads((Path(__file__).parent / "golden/golden.json").read_text(encoding="utf-8"))
GOOD = [row for row in GOLDEN if row["good"]]
BAD = [row for row in GOLDEN if not row["good"]]


def facts(row):
    return Facts(move=row["move"], **row["facts"])


def broken(row, but=()):
    return {fault.rule for fault in judge(facts(row))} - set(but)


def name(row):
    return f"{row['id']}-{row['move']}"


@pytest.mark.parametrize("row", GOOD, ids=name)
def test_approved_moves_pass(row):
    assert broken(row) == set()


@pytest.mark.parametrize("row", BAD, ids=name)
def test_rejected_moves_fail_for_their_own_reason(row):
    reason = {"F1": "nothing carries", "F2": "stretch", "F3": "leaves at once", "F4": "dead gap",
              "F5": "no bass, no voice", "F6": "mid-syllable", "F7": "left hanging"}  # fmt: skip
    assert reason[row["id"]] in broken(row)


def test_the_endings_he_named_in_sample_8_are_caught_themselves():
    """docs/MIX-LOG.md: 0:44, 0:57, 1:06, 1:31, 2:02, 2:16, 2:28, 2:44. Each is the gap after a chopped line,
    so the cut is the last one before the next voice."""
    cuts_ = next(row for row in BAD if row["id"] == "F7")["cuts"]
    for at in (44.38, 56.58, 65.83, 90.46, 121.67, 136.41, 148.37, 163.56):
        stop = max((c for c in cuts_ if c["kind"] == "stop" and c["at_s"] < at), key=lambda c: c["at_s"])
        assert "left hanging" in stop["checks"], at


CLEAN = Facts("tempo_pivot", window_beats=16, groove=0.75, off_key_s=4.0, energy_db=0.0, land_beats_off=0.0)


def test_an_allowance_needs_its_conditions():
    assert judge(CLEAN) == []
    for wrong in (dict(window_beats=30), dict(one_voice=0.9), dict(energy_db=-4.0)):
        assert {f.rule for f in judge(replace(CLEAN, **wrong))} == {"key", "tempo range"}, wrong
    assert {f.rule for f in judge(replace(CLEAN, move="bass_swap"))} == {"key"}  # its tempo is the planner's
    assert {f.rule for f in judge(replace(CLEAN, land_beats_off=1.0))} >= {"landing", "key"}


@pytest.mark.parametrize("wrong, rule", [
    (dict(peak_db=-0.2), "clipping"), (dict(over_db=4.0), "clipping"), (dict(loudest_lufs=-7.0), "loudness"),
    (dict(land_beats_off=0.5), "landing"), (dict(dead_s=0.1), "dead gap"), (dict(stretch=0.2), "stretch"),
    (dict(bridged=False), "tempo jump"), (dict(carry_db=-50.0), "nothing carries"),
    (dict(carry_db=-20.0, leaves_apart=0.0), "leaves at once"), (dict(bare_s=2.0), "no bass, no voice"),
    (dict(mid_word_s=0.9), "mid-word"), (dict(over_gap_db=20.0), "mid-syllable"),
    (dict(off_grid=0.12), "off the grid"), (dict(fragment_s=0.04), "fragment"),
    (dict(fade_s=0.0), "hard edge"),
    (dict(spike_db=6.0), "hard edge"), (dict(hanging_s=1.0), "left hanging"),
    (dict(voices_s=1.0), "two voices"),
])  # fmt: skip
def test_hard_limits_hold_for_every_kind_of_move(wrong, rule):
    for move in limits.HYPE:
        assert rule in {fault.rule for fault in judge(replace(CLEAN, move=move, **wrong))}, move


@pytest.mark.parametrize("move", sorted(limits.HYPE))
def test_every_allowance_is_what_an_approved_move_did(move):
    """No number may be looser than the golden set, or than the soft limit everybody gets."""
    rows = [facts(row) for row in GOOD if row["move"] == move]
    assert rows
    may = limits.HYPE[move]
    assert may.window == max(f.window_beats for f in rows)
    assert may.off_key_s == max(limits.OFF_KEY_S, *(f.off_key_s for f in rows))
    assert may.voices_s == max(f.voices_s for f in rows)
    assert may.basslines_s == max(limits.BASSLINES_S, *(f.basslines_s for f in rows))
    assert may.slower == min(1 - limits.TEMPO, *(f.groove for f in rows))
    assert may.faster == max(1 + limits.TEMPO, *(f.groove for f in rows))
    assert all(allowance(f) for f in rows)


def test_shared_limits_are_the_loosest_approved_value():
    rows = [facts(row) for row in GOOD]
    assert limits.STRETCH == max(f.stretch for f in rows)
    assert limits.DEAD_S == max(f.dead_s for f in rows)
    assert limits.BARE_S == max(f.bare_s for f in rows)
    assert limits.LOUDEST_LUFS == max(f.loudest_lufs for f in rows)
    assert limits.ONE_VOICE == min(f.one_voice for f in rows)
    assert limits.MID_WORD_S == max(f.mid_word_s for f in rows)
    assert limits.OVER_GAP_DB == max(f.over_gap_db for f in rows)
    assert limits.CHOP_OFF_GRID == max(f.off_grid for f in rows)
    assert limits.FRAGMENT_S == min(f.fragment_s for f in rows if f.fragment_s is not None)
    assert limits.FADE_S == min(f.fade_s for f in rows if f.fade_s is not None)
    assert limits.SPIKE_DB == max(f.spike_db for f in rows if f.spike_db is not None)
    assert limits.HANGING_S == max(f.hanging_s for f in rows)
    assert limits.HOLDS_DB == min(f.energy_db for f in rows if f.energy_db is not None)


def test_only_power_into_stronger_may_climb_further():
    """The user's yes of Dec 24 is for one pair in one move."""
    climb = Facts("tempo_pivot", window_beats=16, groove=1.35, energy_db=0.0, land_beats_off=0.0)
    pair = ("c452453d", "eb6b79b4")
    assert "tempo range" in {f.rule for f in judge(climb)}
    assert not judge(replace(climb, pair=pair))
    assert judge(replace(climb, pair=pair, groove=1.36))
    assert judge(replace(climb, pair=pair[::-1]))
    assert judge(replace(climb, pair=pair, move="gear_shift"))
