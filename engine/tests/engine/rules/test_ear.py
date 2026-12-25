"""ear_score puts the transitions the listener judged in his order. golden/agree.py prints the whole
report."""

import sys
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from dj.engine.transitions.wild.rules import SR, Facts
from dj.mixplan.ear import TASTE, ear_score

sys.path.insert(0, str(Path(__file__).parent / "golden"))
import agree  # noqa: E402


def test_the_limits_are_what_the_golden_set_teaches():
    assert asdict(agree.learn(agree.ROWS)) == asdict(TASTE)


def test_every_rejected_move_scores_under_every_approved_one():
    points = {row["id"]: agree.score(row, TASTE) for row in agree.ROWS}
    assert max(points[r["id"]] for r in agree.ROWS if not r["good"]) < 0.5
    assert min(points[r["id"]] for r in agree.ROWS if r["good"]) >= 0.6


def test_the_order_follows_his_praise():
    points = {row["id"]: agree.score(row, TASTE) for row in agree.ROWS}
    right, wrong, _ = agree.pairs(agree.ROWS, points)
    assert (right, right + wrong) == (224, 240)  # change it only with new verdicts or a better score


def tone(seconds, level=0.3):
    t = np.arange(round(seconds * SR)) / SR
    wave = level * (np.sin(2 * np.pi * 110 * t) + np.sin(2 * np.pi * 900 * t)) / 2
    return np.stack([wave, wave], axis=1).astype(np.float32)


def test_audio_alone_is_enough():
    beat, land = 0.5, 8 * SR
    mix = np.concatenate([tone(8), tone(8, 0.35)])
    good, why = ear_score(mix, begin=6 * SR, land=land, beat_s=beat)
    assert 0.6 < good <= 1 and "+1.3 dB" in why and "not measured" in why
    mix[land : land + SR // 5] = 0
    gap, why = ear_score(mix, begin=6 * SR, land=land, beat_s=beat)
    assert gap < 0.5 and "the music stops" in why


def test_what_the_caller_knows_is_kept():
    mix = tone(8)
    assert ear_score(mix, Facts("bridge", energy_db=1.5))[0] == 1.0
    assert ear_score(mix, Facts("bridge", energy_db=1.5, stretch=0.4))[0] < 0.5
    mix[4 * SR : 4 * SR + SR // 3] = 0  # facts that say nothing about a gap don't hide it
    assert ear_score(mix, Facts("bridge", energy_db=1.5))[0] < 0.5
    with pytest.raises(ValueError):
        ear_score()


def test_a_cut_in_the_middle_of_a_line_costs_a_normal_move_points():
    whole, cut = Facts("bass_swap", energy_db=1.5), Facts("bass_swap", energy_db=1.5, mid_line=1)
    assert 0.6 < ear_score(known=cut)[0] < ear_score(known=whole)[0]
    assert ear_score(known=Facts("title_echo", energy_db=1.5, mid_line=1))[0] == 1.0  # a trick may
    assert ear_score(known=Facts("bass_swap", energy_db=1.5, hanging_s=2.0))[0] < 0.5  # awkward
