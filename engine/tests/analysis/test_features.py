import numpy as np
import pytest

from dj.analysis import features, structure


def test_camelot_wheel():
    assert features.camelot(0, False) == "8B"  # C major
    assert features.camelot(9, True) == "8A"  # A minor
    assert features.camelot(7, False) == "9B"  # G major
    assert features.camelot(8, True) == "1A"  # G# minor
    assert features.camelot(5, True) == "4A"  # F minor


def test_key_of_a_scale():
    chroma = np.zeros(12)
    chroma[[0, 2, 4, 5, 7, 9, 11]] = 0.4
    chroma[[0, 4, 7]] = 1.0
    code, name, confidence = features.estimate_key(chroma)
    assert (code, name) == ("8B", "C major")
    assert 0 < confidence <= 1
    assert features.estimate_key(np.ones(12))[2] == 0.0


def test_vocal_spans_and_the_gaps_between_them():
    curve = np.zeros(100)
    curve[10:30] = 1  # 1.0 to 3.0 s
    curve[32:50] = 1  # a breath, then more
    curve[80:83] = 1  # a blip
    spans = features.vocal_spans(curve, 10.0, 10.0)
    assert spans == [(1.0, 5.0)]
    assert features.gaps_between(spans, 10.0) == [(0.0, 1.0), (5.0, 10.0)]


def test_phrases_snap_within_one_bar_without_drifting():
    assert structure.phrases(40, 0, []) == [0, 8, 16, 24, 32]
    assert structure.phrases(40, 0, [15, 27]) == [0, 8, 15, 24, 32]
    assert structure.phrases(40, 10, []) == [2, 10, 18, 26, 34]
    assert structure.phrases(40, 3, []) == [3, 11, 19, 27, 35]


def test_boundaries_need_a_real_change():
    flat = np.zeros((32, 4))
    assert structure.boundaries(flat) == []
    changed = flat.copy()
    changed[16:] = 1.0
    assert structure.boundaries(changed) == [16]


def test_repeating_loud_sections_are_hooks():
    features_ = np.zeros((48, 2))
    energy = np.zeros(48)
    for start, end, kind, level in [
        (0, 4, (0, -1), 0.2),
        (4, 16, (1, 0), 0.5),
        (16, 24, (0, 1), 0.9),
        (24, 36, (1, 0), 0.5),
        (36, 44, (0, 1), 0.9),
        (44, 48, (-1, 0), 0.1),
    ]:
        features_[start:end] = kind
        energy[start:end] = level
    labels = structure.label_sections(features_, energy, [0, 4, 16, 24, 36, 44])
    assert labels == ["intro", "verse", "hook", "verse", "hook", "outro"]
    assert structure.label_sections(features_, energy, [0]) == ["unknown"]


def test_energy_is_scaled_per_track():
    frames = features.Frames(
        rms=np.repeat([0.1, 0.5], 100),
        onset=np.repeat([1.0, 3.0], 100),
        chroma=np.zeros((12, 200)),
        mfcc=np.zeros((13, 200)),
        vocal=np.zeros(200),
        rate=10.0,
    )
    energy = structure.energy_per_bar(frames, np.array([0.0, 10.0, 20.0]))
    assert energy == pytest.approx([0.0, 1.0])
