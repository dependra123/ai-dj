import numpy as np
from click_songs import click_song

from dj.engine.dsp import SR
from dj.engine.mixer import Solo
from dj.engine.telemetry import SIZE, Analyser


def test_levels_stay_in_range_and_follow_the_sound():
    analyser = Analyser()
    quiet = analyser.run(np.zeros((SIZE, 2), np.float32))
    assert quiet["rms"] == 0 and quiet["onset"] == 0 and not any(quiet["bands"])
    t = np.arange(SIZE) / SR
    low = np.repeat(np.sin(2 * np.pi * 60 * t)[:, None], 2, 1).astype(np.float32)
    levels = analyser.run(low)
    assert levels["bass"] > 0.8 and levels["high"] < 0.3 and levels["onset"] > 0.5
    assert int(np.argmax(levels["bands"])) in (1, 2)
    loud = analyser.run(np.random.default_rng(0).uniform(-1, 1, (SIZE, 2)).astype(np.float32))
    assert all(0 <= v <= 1 for v in [*loud["bands"], loud["bass"], loud["mid"], loud["high"], loud["onset"]])


def test_onset_peaks_on_the_click_and_the_grid_agrees():
    """60 Hz over 30 s of clicks: the strongest frame of each beat is within one frame of the beat."""
    song = click_song(120, 32)
    solo, analyser = Solo(song, "a", 0, 0), Analyser()
    frames = np.arange(SR // 60 * 20, 30 * SR, SR // 60)
    onsets = np.array([analyser.run(solo.audio(int(f) - SIZE // 2, SIZE))["onset"] for f in frames])
    for beat in np.arange(2.0, 29.0, 0.5):
        near = np.abs(frames / SR - beat) < 0.2
        peak = frames[near][np.argmax(onsets[near])] / SR
        assert abs(peak - beat) < 0.025
    view = solo.view(round(10.5 * SR))
    assert song.grid.beat_at(view.decks["a"].position_s) == 20
