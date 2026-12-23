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


def with_double_time(true, *runs):
    """The beats as detected when the model counts double between the given beat numbers."""
    extra = [(true[a:b] + true[a + 1 : b + 1]) / 2 for a, b in runs]
    return np.sort(np.concatenate([true, *extra]))


@pytest.mark.parametrize("first_beat", [0.31, 0.77])
def test_double_time_runs_do_not_change_the_beat(first_beat):
    """Busy hi-hats: No Idea and Rack City came out with a third of their gaps halved."""
    rng = np.random.default_rng(2)
    true = first_beat + np.arange(320) * 60 / 130.4
    raw = with_double_time(true, (18, 50), (90, 110), (200, 250))
    raw = np.round((raw + rng.normal(0, 0.005, len(raw))) * 50) / 50
    raw = np.sort(np.append(np.delete(raw, [5, 6, 7]), [raw[150] + 0.11, raw[170] + 0.35]))
    built = grid.build_grid(raw, true[0], true[-1])
    assert built.constant
    assert built.bpm == pytest.approx(130.4, abs=0.02)
    assert np.abs(built.beats - true).max() < 0.008


def test_a_start_heard_on_the_off_beat_follows_the_rest():
    """goosebumps: 30 s in, the detector jumps from the off-beat to the beat."""
    true = 0.2 + np.arange(260) * 60 / 65.0
    raw = np.concatenate([true[:40] + 60 / 65.0 / 4, true[40:]])
    built = grid.build_grid(raw, true[0], true[-1])
    assert built.constant
    assert np.abs(built.beats - true).max() < 0.005


@pytest.mark.parametrize("bpm", [70, 90, 120, 140, 160, 180])
@pytest.mark.parametrize("share", [0.2, 0.3])
def test_a_song_that_changes_tempo_is_not_flattened(bpm, share):
    """Beat switches: the last part runs at another speed."""
    rng = np.random.default_rng(bpm)
    beat, first = 60 / bpm, int(400 * (1 - share))
    for ratio in np.linspace(0.7, 1.4, 22):
        if abs(ratio - 1) < 0.02:
            continue
        rest = first * beat + np.arange(400 - first) * beat * ratio
        raw = np.concatenate([np.arange(first) * beat, rest]) + rng.normal(0, 0.005, 400)
        raw = np.round(np.sort(raw) * 50) / 50
        assert grid._fit_mixed(raw) is None, ratio


def test_a_part_moved_by_half_a_beat_lowers_the_confidence():
    true = np.arange(300) * 0.6
    built = grid.build_grid(np.concatenate([true[:210], true[210:] + 0.3]), 0, 180)
    assert built.constant and built.confidence < 0.5


def test_a_song_that_swaps_to_the_off_beat_is_left_alone():
    """Half the song on one side and half on the other: which is the beat can't be told."""
    true = np.arange(200) * 0.5
    raw = np.concatenate([true[:100], true[100:] + 0.25])
    built = grid.build_grid(raw, raw[0], raw[-1])
    assert not built.constant
    assert built.confidence <= 0.4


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
