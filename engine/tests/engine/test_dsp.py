import numpy as np
import pytest

from dj.engine import dsp
from dj.engine.dsp import CONTROL, SR, Limiter
from dj.engine.stretch import stretch_span
from dj.engine.tempo import TempoMap

RNG = np.random.default_rng(1)


def tone(hz: float, seconds: float = 1.0) -> np.ndarray:
    wave = np.sin(2 * np.pi * hz * np.arange(round(seconds * SR)) / SR)
    return np.repeat(wave[:, None], 2, axis=1).astype(np.float32) * 0.5


def level_db(before: np.ndarray, after: np.ndarray) -> float:
    half = len(before) // 2
    return float(20 * np.log10(np.sqrt((after[half:] ** 2).mean()) / np.sqrt((before[half:] ** 2).mean())))


@pytest.mark.parametrize("band", [0, 1, 2])
def test_flat_eq_changes_nothing(band):
    x = RNG.normal(0, 0.2, (SR, 2)).astype(np.float32)
    y = x.copy()
    dsp.eq_band(y, np.zeros(SR // CONTROL + 1), band)
    assert np.abs(y - x).max() < 1e-6


def test_low_kill_removes_bass_and_leaves_the_rest():
    cut = np.full(SR // CONTROL + 1, -36.0)
    for hz, low, high in ((50, -40, -28), (2000, -0.5, 0.5)):
        y = tone(hz)
        dsp.eq_band(y, cut, 0)
        assert low < level_db(tone(hz), y) < high


def test_high_pass_sweep():
    hz, wet = np.full(SR // CONTROL + 1, 1000.0), np.ones(SR // CONTROL + 1)
    low, high = tone(100), tone(8000)
    dsp.sweep(low, hz, wet, True, 1.2)
    dsp.sweep(high, hz, wet, True, 1.2)
    assert level_db(tone(100), low) < -50
    assert abs(level_db(tone(8000), high)) < 1


def test_echo_lands_on_the_exact_frame():
    send = np.zeros((SR, 2), np.float32)
    send[100] = 1
    wet = dsp.echo(send, 12_000, np.full(SR // CONTROL + 1, 0.5), 0.0)
    assert np.flatnonzero(wet[:, 0]).tolist() == [12_100, 24_100, 36_100]
    assert wet[12_100, 0] == 1 and wet[24_100, 0] == 0.5


def test_limiter_is_transparent_until_needed_and_never_exceeds_its_ceiling():
    quiet = RNG.uniform(-0.8, 0.8, (SR, 2)).astype(np.float32)
    assert np.array_equal(Limiter().run(quiet), quiet)
    loud = quiet * np.linspace(0.5, 3, SR, dtype=np.float32)[:, None]
    limiter = Limiter()
    assert np.abs(limiter.run(loud)).max() <= limiter.ceiling + 1e-6


def test_limiter_does_not_care_about_block_size():
    loud = RNG.uniform(-1.8, 1.8, (20_000, 2)).astype(np.float32)
    whole, parts = np.empty_like(loud), np.empty_like(loud)
    Limiter().process(loud, whole)
    limiter = Limiter()
    for at in range(0, len(loud), 512):
        limiter.process(loud[at : at + 512], parts[at : at + 512])
    assert np.array_equal(whole, parts)


def test_tempo_map_round_trips_through_a_ramp():
    tempo = TempoMap([(0, 100), (64, 100), (96, 90)])
    assert tempo.seconds(0) == 0
    assert tempo.seconds(64) == pytest.approx(38.4)
    assert tempo.bpm(80) == pytest.approx(95)
    for beat in (-3.0, 10.5, 64.0, 77.7, 96.0, 120.0):
        assert tempo.beat(tempo.seconds(beat)) == pytest.approx(beat)
    step = TempoMap([(4, 140), (4, 90)])
    assert (step.bpm_before(4), step.bpm_after(4)) == (140, 90)
    assert (step.bpm_before(1), step.bpm_after(9), tempo.bpm_after(80)) == (140, 90, pytest.approx(95))
    assert step.seconds(4) - step.seconds(3) == pytest.approx(60 / 140)
    assert step.seconds(5) - step.seconds(4) == pytest.approx(60 / 90)


@pytest.mark.parametrize("ratio", [0.93, pytest.param(1.07, marks=pytest.mark.slow)])
def test_stretch_keeps_clicks_within_a_millisecond(ratio):
    from click_songs import click_song, click_times

    song = click_song(100, 35)
    frames = round(25 / ratio * SR)
    where = 5 * SR + np.arange(0, frames + 1024, 1024) * ratio
    out = stretch_span(song.audio, where, 1024, frames)
    assert len(out) == frames
    expected = (np.array(song.analysis.beats) - 5) / ratio
    found = click_times(out[:, 0])
    error = found - expected[np.abs(found[:, None] - expected).argmin(axis=1)]
    assert len(found) >= 35
    assert np.abs(error).max() < 0.001


@pytest.mark.parametrize("ratio", [0.94, 1.06])
def test_stretch_keeps_pitch(ratio):
    """The cheaper Rubber Band engine turns 60 Hz into 64 Hz plus noise. This one must not."""
    x = tone(60, 12)
    frames = round(8 * SR / ratio)
    out = stretch_span(x, 2 * SR + np.arange(0, frames + 1024, 1024) * ratio, 1024, frames)[:, 0]
    power = np.abs(np.fft.rfft(out * np.hanning(frames))) ** 2
    hz = np.fft.rfftfreq(frames, 1 / SR)
    assert hz[power.argmax()] == pytest.approx(60, abs=0.2)
    assert power[np.abs(hz - 60) > 3].sum() / power.sum() < 1e-4
