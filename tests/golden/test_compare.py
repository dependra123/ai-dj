"""The limits, proven on synthetic audio: itself passes, clear damage fails."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

_spec = importlib.util.spec_from_file_location("golden_compare", Path(__file__).with_name("compare.py"))
assert _spec and _spec.loader
golden = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(golden)

SR = 48000
BPM = 100.0
BEAT = round(SR * 60 / BPM)


def noise(seed: int, n: int, level: float, low: float, high: float) -> np.ndarray:
    spectrum = np.fft.rfft(np.random.default_rng(seed).standard_normal(n))
    hz = np.fft.rfftfreq(n, 1 / SR)
    spectrum[(hz < low) | (hz > high)] = 0
    x = np.fft.irfft(spectrum, n)
    return x * level / np.sqrt(np.mean(x**2))


def bed(seed: int = 1, beats: int = 16) -> np.ndarray:
    n = beats * BEAT
    out = noise(seed, n, 0.02, 4000, 12000) + noise(seed + 1, n, 0.02, 300, 3000)
    t = np.arange(BEAT // 3) / SR
    for i in range(beats):
        kick = np.sin(2 * np.pi * (60 + i % 4 * 7) * t) * np.exp(-t * 18) * 0.5
        out[i * BEAT : i * BEAT + len(t)] += kick
    return out


def voice() -> np.ndarray:
    return noise(9, 16 * BEAT, 0.06, 400, 2500)


def cuts(late: int = 0) -> np.ndarray:
    """Beats 10 and 14 are traded for another bed, `late` samples late."""
    out = bed()
    other = bed(seed=30)
    for i in (10, 14):
        start = i * BEAT + late
        out[i * BEAT : (i + 1) * BEAT] = 0
        out[start : start + BEAT] = other[:BEAT]
    return out


def stereo(x: np.ndarray) -> np.ndarray:
    return np.stack((x, x), axis=1)


def run(ref: np.ndarray, new: np.ndarray) -> list[str]:
    lead = bed(seed=50, beats=12)
    tail = bed(seed=60, beats=12)
    return list(golden.compare(stereo(ref), stereo(np.concatenate((lead, new, tail))), BPM)["fails"])


def test_itself_passes_elsewhere_in_a_longer_render() -> None:
    for ref in (cuts(), bed() + voice()):
        assert run(ref, ref) == []


def test_a_little_quieter_passes() -> None:
    assert run(cuts(), 0.85 * cuts()) == []


def test_cut_moved_40_ms_fails() -> None:
    assert run(cuts(), cuts(late=round(0.04 * SR)))


def test_voice_6_db_down_fails() -> None:
    assert any("voice" in f for f in run(bed() + voice(), bed() + 0.5 * voice()))


def test_spin_removed_fails() -> None:
    spun = bed()
    spin = noise(70, 2 * BEAT, 0.1, 200, 5000) * np.linspace(1, 0.3, 2 * BEAT)
    spun[12 * BEAT : 14 * BEAT] += spin
    assert run(spun, spun) == []
    assert run(spun, bed())


def test_another_spot_fails() -> None:
    assert run(cuts(), bed(seed=80) + voice())


def test_folder_is_matched_by_recipe_and_pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ref = stereo(cuts())
    spec = {"name": "one", "recipe": "rewind_pullup", "songs": ["Old Song", "New"], "ids": ["x", "y"]}
    spec |= {"bpm": BPM, "window_s": [0.0, len(ref) / SR]}
    monkeypatch.setattr(golden, "specs", lambda: [spec])
    sf.write(tmp_path / "one.wav", ref, SR, subtype="PCM_24")
    sf.write(tmp_path / "new.wav", np.concatenate((stereo(bed(seed=3)), ref)), SR, subtype="PCM_24")
    entry = {"file": "new.wav", "recipe": "rewind_pullup", "pair": ["Old Song", "New"], "moment_s": 9.6}
    (tmp_path / "list.json").write_text(json.dumps([entry]))
    ((name, result),) = golden.check(tmp_path, tmp_path)
    assert name == "one" and result["fails"] == []
    assert abs(result["after_moment_s"]) < 0.01
    (tmp_path / "list.json").write_text("[]")
    assert golden.check(tmp_path, tmp_path)[0][1]["fails"]


def test_moves_are_checked_alone_by_file_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ref = stereo(cuts())
    spec = {"name": "one", "songs": ["Old Song", "New"], "bpm": BPM, "window_s": [0.0, len(ref) / SR]}
    monkeypatch.setattr(golden, "moves", lambda: [spec])
    sf.write(tmp_path / "one.wav", ref, SR, subtype="PCM_24")
    folder = tmp_path / "renders"
    folder.mkdir()
    sf.write(folder / "1 Old Song into New (move).wav", ref, SR, subtype="PCM_24")
    ((_, result),) = golden.check(folder, tmp_path, engine_moves=True)
    assert result["fails"] == []
    (folder / "list.json").write_text("[]")
    assert golden.check(folder, tmp_path, engine_moves=True)[0][1]["fails"]
