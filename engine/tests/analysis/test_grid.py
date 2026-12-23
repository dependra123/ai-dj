import numpy as np
import pytest

from dj.analysis import grid


def test_constant_tempo_is_recovered_from_jittery_beats():
    rng = np.random.default_rng(1)
    true = 1.234 + np.arange(200) * 60 / 97.0
    seen = np.round((true + rng.normal(0, 0.006, 200)) * 50) / 50
    seen = np.delete(seen, [40, 41, 42, 120])  # a breakdown the model sat out
    built = grid.build_grid(seen, true[0], true[-1])
    assert built.constant
    assert built.bpm == pytest.approx(97.0, abs=0.01)
    assert len(built.beats) == 200
    assert np.abs(built.beats - true).max() < 0.005


def test_changing_tempo_keeps_the_detected_beats():
    raw = np.concatenate([np.arange(0, 30, 0.5), np.arange(30, 60, 0.7)])
    built = grid.build_grid(raw, 0, 60)
    assert not built.constant
    assert built.confidence <= 0.6
    assert np.allclose(built.beats[:60], raw[:60])


@pytest.mark.parametrize(
    ("bpm", "folded"),
    [(60.0, 120.0), (200.0, 100.0), (69.6, 139.2), (180.4, 90.2),
     (69.996, 70.0), (180.001, 180.0), (90.0, 90.0)],
)
def test_tempo_folding(bpm, folded):
    beats = np.arange(64) * 60 / bpm
    out = grid.fold_tempo(grid.Grid(beats, bpm, 1.0, True), np.ones(64))
    assert out.bpm == pytest.approx(folded)
    assert np.median(np.diff(out.beats)) == pytest.approx(60 / folded, abs=0.0001)


def test_halving_keeps_the_downbeats():
    strength = np.zeros(64)
    strength[1::8] = 1.0  # downbeats sit on odd beats
    beats = np.arange(64) * 0.3
    out = grid.fold_tempo(grid.Grid(beats, 200.0, 1.0, True), strength)
    assert out.beats[0] == pytest.approx(0.3)


def test_bar_position_is_voted_over_the_whole_track():
    strength = np.zeros(80)
    strength[2::4] = 0.9
    strength[[0, 4]] = 1.0  # wrong near the start
    strength[[2, 6]] = 0.0
    phase, margin = grid.vote_bar_phase(strength)
    assert phase == 2
    assert margin > 0.8


def test_onset_offset_moves_the_grid_onto_the_attacks():
    rate = 22_050
    audio = np.zeros(rate * 10, dtype=np.float32)
    for at in np.arange(0.5, 9.5, 0.5):
        audio[round(at * rate) : round(at * rate) + 200] = 0.5
    assert grid.onset_offset(audio, rate, np.arange(0.5, 9.5, 0.5) + 0.02) == pytest.approx(-0.02, abs=0.002)
