import json

import numpy as np
import pytest
import soundfile as sf

from dj.config import REPO_DIR
from dj.contracts import Analysis, NowPlayingEvent, TelemetryEvent
from dj.files import track_id

FIXTURES = REPO_DIR / "contracts" / "fixtures"


def test_telemetry():
    lines = (FIXTURES / "telemetry_120bpm.jsonl").read_text(encoding="utf-8").splitlines()
    events = [TelemetryEvent.model_validate_json(line) for line in lines]
    assert len(events) == 3600
    first_of_beat = [e for e in events if e.beat.phase < 0.01]
    assert len(first_of_beat) == 120
    assert all(e.bass > 0.9 and e.onset > 0.9 for e in first_of_beat)
    assert next(e for e in events if e.transition).engine_ms == 30_000


@pytest.mark.parametrize("n", [1, 2, 3])
def test_now_playing(n):
    event = NowPlayingEvent.model_validate_json((FIXTURES / f"now_playing_{n}.json").read_text("utf-8"))
    assert [c.role for c in event.palette.colors] == ["core", "edge", "glow", "accent", "shadow"]
    assert all(c.oklab[0] >= 0.72 for c in event.palette.colors[:3])
    assert (FIXTURES / "covers" / f"{event.track.id}.png").exists()


def test_click_audio_matches_its_analysis():
    data = json.loads((FIXTURES / "analysis_click120.json").read_text("utf-8"))
    analysis = Analysis.model_validate(data)
    wav = REPO_DIR / "test_audio" / "_click120.wav"
    assert track_id(wav) == analysis.track_id
    audio, rate = sf.read(wav)
    for beat in analysis.beats:
        start = round(beat * rate)
        assert np.abs(audio[start - 48 : start]).max() < 0.02
        assert np.abs(audio[start : start + 48]).max() > 0.2
