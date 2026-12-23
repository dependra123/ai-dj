"""The effects on their own: exact length, on the grid, repeatable."""

import numpy as np
import pytest

from dj.engine.dsp import SR
from dj.engine.fx import (
    Backspin,
    Brake,
    ChopBeats,
    Groove,
    HeldNote,
    Pump,
    ReverseSwell,
    SnareBuild,
    ToneLead,
)  # fmt: skip
from dj.engine.fx.drums import KICKS
from dj.engine.transitions import FxContext

BPM = 120.0
BEAT = SR / 2


def ctx(beats, seed=1):
    return FxContext(SR, round(beats * BEAT), BEAT, BPM, seed)


def tone(seconds=2.0, hz=440.0):
    t = np.arange(round(seconds * SR)) / SR
    return np.repeat((0.3 * np.sin(2 * np.pi * hz * t)).astype(np.float32)[:, None], 2, axis=1)


def ticks(times, seconds=8.0):
    out = np.zeros((round(seconds * SR), 2), np.float32)
    n = np.arange(600) / SR
    for t in times:
        i = round(t * SR)
        out[i : i + 600] += (0.8 * np.exp(-n * 300) * np.cos(2 * np.pi * 3000 * n))[:, None].astype(
            np.float32
        )
    return out


def starts(audio, level=0.3):
    loud = np.abs(audio[:, 0]) > level * np.abs(audio).max()
    at = np.flatnonzero(loud)
    return at[np.r_[True, np.diff(at) > SR // 20]]


EFFECTS = [
    Backspin(), Brake(), Pump(), Groove("jersey", 58.27), Groove("house", 52.0), Groove("dembow", 61.7),
    SnareBuild(), ReverseSwell(), HeldNote(), ToneLead(((0.0, 0.4, 0), (0.75, 0.4, 3)), 0.375),
]  # fmt: skip


@pytest.mark.parametrize("effect", EFFECTS, ids=lambda e: type(e).__name__)
def test_right_length_no_clicks_and_repeatable(effect):
    source = tone()
    first, second = effect(source.copy(), ctx(4)), effect(source.copy(), ctx(4))
    assert first.shape == (2 * SR, 2) and np.isfinite(first).all()
    assert np.array_equal(first, second)
    assert 0.01 < np.abs(first).max() < 1.6
    assert np.abs(first[-1]).max() < 0.02  # ends faded, so the cut after it can't click


def test_chops_put_every_hit_on_the_new_beat():
    """Up from 100 to 134 BPM, with hits 15 ms ahead of their grid like real ones."""
    old = np.arange(8) * 0.6
    new = np.r_[0, np.cumsum(60 / np.linspace(100, 134, 8))][:8]
    made = ChopBeats(tuple(old), tuple(new))(ticks(old[1:] - 0.015), ctx(new[-1] * 2 + 1))
    assert starts(made) / SR == pytest.approx(new[1:] - 0.015, abs=0.0005)


def test_a_chop_never_plays_the_next_kick_twice():
    old, new = np.arange(6) * 0.45, np.arange(6) * 0.6  # slowing down leaves gaps, not flams
    made = ChopBeats(tuple(old), tuple(new))(ticks(old[1:]), ctx(6.5))
    assert len(starts(made)) == 5


def test_groove_kicks_land_on_their_sixteenths():
    made = Groove("jersey", 55.0, fill=False)(np.zeros((SR, 2), np.float32), ctx(8))
    low = np.abs(made[:, 0])
    for bar in range(2):
        for step in KICKS["jersey"]:
            at = round((bar * 16 + step) * BEAT / 4)
            assert low[at : at + 480].max() > 0.3
            assert low[max(0, at - 240) : max(1, at)].max() < 0.3


def test_double_time_plays_twice_as_many_kicks():
    flat = np.zeros((SR, 2), np.float32)
    energy = [np.square(Groove("house", 55.0, d, fill=False)(flat, ctx(8))).sum() for d in (False, True)]
    assert energy[1] > 1.5 * energy[0]


def test_tone_lead_hits_are_on_time():
    lead = ToneLead(((0.5, 0.3, 0), (1.25, 0.3, 5)), 0.5)
    made = lead(tone(1.0), ctx(4))
    assert np.abs(made[: round(0.49 * SR)]).max() < 0.01
    assert np.abs(made[round(0.5 * SR) : round(0.6 * SR)]).max() > 0.03


def test_reverse_swell_grows_into_the_word():
    made = ReverseSwell()(tone(0.5), ctx(2))
    quarter = len(made) // 4
    assert np.abs(made[-quarter:]).mean() > 4 * np.abs(made[:quarter]).mean()


def test_brake_starts_exactly_where_the_song_is():
    source = tone()
    assert np.allclose(Brake()(source, ctx(2))[:200], source[:200], atol=0.02)
