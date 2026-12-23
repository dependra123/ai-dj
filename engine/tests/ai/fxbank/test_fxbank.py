"""The effects bank on synthetic audio: no model, no weights, no library."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from dj.ai.fxbank import FxBank, default_plan, detect, small_plan, store
from dj.ai.fxbank import build as build_module
from dj.ai.fxbank.build import build, clip_id
from dj.ai.fxbank.pick import choose, fit, prune_renders, semitones_to
from dj.ai.fxbank.plan import BANK_VERSION
from dj.contracts import Analysis, FxBankPlan, FxBankPlanItem, FxClip, MusicalKey

RATE = 44100
BPMS = (85, 100, 140)
TOLERANCE_S = 0.010
rng = np.random.default_rng(7)


def stereo(mono):
    return np.stack([mono, mono]).astype(np.float32)


def silence(seconds):
    return np.zeros(round(seconds * RATE))


def noise(seconds, level=1.0):
    return rng.uniform(-1, 1, round(seconds * RATE)) * level


def riser(seconds=8.0, tail=0.5):
    n = round(seconds * RATE)
    return stereo(np.concatenate([noise(seconds, 0.5) * np.linspace(0.05, 1, n), silence(tail)]))


def impact(lead=0.3, seconds=4.0):
    n = round((seconds - lead) * RATE)
    boom = np.sin(2 * np.pi * 55 * np.arange(n) / RATE + np.pi / 2) * np.exp(-np.arange(n) / (0.7 * RATE))
    return stereo(np.concatenate([silence(lead), boom * 0.7]))


def downlifter(lead=0.2, seconds=5.0):
    n = round((seconds - lead) * RATE)
    return stereo(np.concatenate([silence(lead), noise(seconds - lead, 0.6)[:n] * np.linspace(1, 0.02, n)]))


def swell(seconds=6.0, top=0.6):
    t = np.arange(round(seconds * RATE)) / RATE
    shape = np.exp(-(((t - top * seconds) / (seconds / 8)) ** 2))
    return stereo(noise(seconds, 0.5) * shape)


def drums(bpm, bars=6, lead=0.25):
    """A click on every beat, louder on the downbeat."""
    beat = 60 / bpm
    audio = silence(lead + bars * 4 * beat + 0.2)
    click = noise(0.02) * np.exp(-np.arange(round(0.02 * RATE)) / (0.004 * RATE))
    for i in range(bars * 4):
        at = round((lead + i * beat) * RATE)
        audio[at : at + len(click)] += click * (0.7 if i % 4 == 0 else 0.3)
    return stereo(audio)


def first_loud(audio, share=0.3):
    level = np.abs(audio).max(axis=0)
    return int(np.flatnonzero(level >= share * level.max())[0]) / RATE


def last_loud(audio, share=0.25):
    level = np.abs(audio).max(axis=0)
    return int(np.flatnonzero(level >= share * level.max())[-1]) / RATE


def item(kind, seconds, model="sa3-small-sfx", prompt=None):
    return FxBankPlanItem(kind=kind, model=model, prompt=prompt or f"test {kind}", seconds=seconds, seeds=[1],
                    bpm_hint=None)


def fake_generator(sounds, calls=None):
    """Writes the synthetic sound whose prompt each job asks for."""
    def run(jobs, work_dir):
        for job in jobs:
            store.write_wav(Path(job.out), sounds[job.prompt], RATE)
        if calls is not None:
            calls.extend(jobs)
        return 0

    return run


def fake_analyzer(bpm, lead=0.25, confidence=0.95):
    def run(path):
        beats = [lead + i * 60 / bpm for i in range(24)]
        return Analysis(
            track_id="0" * 16, version=2, bpm=bpm, bpm_confidence=confidence, beats=beats,
            downbeats=beats[::4], phrases=[0], sections=[], energy_per_bar=[0.5], vocal_spans=[],
            vocal_free=[],
            vocal_confidence=0.3, key=MusicalKey(camelot="8A", name="A minor", confidence=0.1),
            loudness_lufs=-20, gain_db_to_target=6,
        )

    return run


def make_bank(folder, sounds, analyzer=None):
    """sounds is {kind: audio}."""
    items = [item(k, a.shape[1] / RATE, "sa3-small-music" if k == "drum_bridge" else "sa3-small-sfx")
             for k, a in sounds.items()]
    report = build(folder, FxBankPlan(items=items), analyzer=analyzer, log=lambda _: None,
                   generator=fake_generator({f"test {k}": a for k, a in sounds.items()}))
    assert report.rejected == {}
    return FxBank(folder)


@pytest.fixture(scope="module")
def bank(tmp_path_factory):
    sounds = {"riser": riser(), "impact": impact(), "downlifter": downlifter(), "sweep": swell(),
              "drum_bridge": drums(100)}
    return make_bank(tmp_path_factory.mktemp("bank"), sounds, fake_analyzer(100.0))


def rendered(bank, kind, bars, bpm):
    result = bank.pick(kind, bars, bpm, None, seed=1)
    audio, rate = store.read_wav(Path(result.audio_path))
    assert rate == RATE and result.start_offset_s == 0
    return result, audio


@pytest.mark.parametrize("bpm", BPMS)
@pytest.mark.parametrize("bars", [2, 4])
def test_riser_hit_lands_on_the_downbeat(bank, bpm, bars):
    result, audio = rendered(bank, "riser", bars, bpm)
    # The riser stops dead at its hit, so the last loud sample is where it really landed.
    assert abs(last_loud(audio) - result.hit_at_s) <= TOLERANCE_S
    # and it fills the bars: the build before the hit is as long as asked, within the stretch limit.
    target = bars * 240 / bpm
    assert result.hit_at_s <= target + TOLERANCE_S
    if 8.0 >= 0.75 * target:
        assert result.hit_at_s == pytest.approx(target, abs=TOLERANCE_S)


@pytest.mark.parametrize("bpm", BPMS)
def test_impact_hit_lands_on_the_downbeat(bank, bpm):
    result, audio = rendered(bank, "impact", 1, bpm)
    assert abs(first_loud(audio) - result.hit_at_s) <= TOLERANCE_S
    assert audio.shape[1] / RATE <= 240 / bpm + 0.03
    assert result.stretch_ratio == 1


@pytest.mark.parametrize("bpm", BPMS)
def test_downlifter_hit_lands_on_the_downbeat(bank, bpm):
    result, audio = rendered(bank, "downlifter", 2, bpm)
    # Silence sits before the hit; stretched noise peaks higher than the original, so use a low bar.
    assert abs(first_loud(audio, 0.15) - result.hit_at_s) <= TOLERANCE_S


@pytest.mark.parametrize("bpm", BPMS)
def test_sweep_top_lands_on_the_downbeat(bank, bpm):
    result, audio = rendered(bank, "sweep", 2, bpm)
    # A swell has no edge: check that its top, smoothed over 150 ms, is within 100 ms.
    env = detect._smooth(detect.envelope(audio, RATE // 500), 150)
    assert abs(np.argmax(env) * 0.002 - result.hit_at_s) <= 0.1


@pytest.mark.parametrize("bpm", [90, 100, 112])
def test_drum_bridge_downbeat_and_bars(bank, bpm):
    result, audio = rendered(bank, "drum_bridge", 4, bpm)
    assert abs(first_loud(audio) - result.hit_at_s) <= TOLERANCE_S
    assert audio.shape[1] / RATE - result.hit_at_s == pytest.approx(4 * 240 / bpm, abs=0.001)
    assert result.stretch_ratio == pytest.approx(bpm / 100, abs=0.001)
    # The third bar's downbeat stayed on the grid after stretching.
    at = round((result.hit_at_s + 2 * 240 / bpm) * RATE)
    window = audio[:, at - RATE // 20 : at + RATE // 20]
    assert abs(first_loud(window) - 0.05) <= TOLERANCE_S


def test_drum_bridge_outside_the_stretch_limit_is_not_used(bank):
    with pytest.raises(LookupError, match="drum_bridge"):
        bank.pick("drum_bridge", 4, 140, None, seed=1)


def test_detected_hits_are_where_the_sound_was_built(bank):
    hits = {c.kind: c.hit_at_s for c in store.load_index(bank.cache_dir)}
    assert hits["riser"] == pytest.approx(8.0, abs=TOLERANCE_S)
    assert hits["impact"] == pytest.approx(0.3, abs=TOLERANCE_S)
    assert hits["downlifter"] == pytest.approx(0.2, abs=TOLERANCE_S)
    assert hits["sweep"] == pytest.approx(3.6, abs=0.15)


def clipped():
    return np.clip(stereo(np.concatenate([silence(0.2), noise(2.0, 2.5)])), -1, 1)


def clipped_then_turned_down():
    """What the generator does to a clipped clip: flat tops at -1 dBFS."""
    t = np.arange(3 * RATE) / RATE
    return stereo(np.clip(np.sin(2 * np.pi * 110 * t) * 1.6, -1, 1) * 10 ** (-1 / 20))


BAD = {
    "silent": ("impact", stereo(silence(3)), "silent"),
    "almost silent": ("impact", stereo(noise(3, 0.002)), "silent"),
    "clipped": ("impact", clipped(), "clipped"),
    "flat tops": ("impact", clipped_then_turned_down(), "clipped: flat"),
    "hiss impact": ("impact", stereo(noise(4, 0.2)), "no clear hit"),
    "hiss riser": ("riser", stereo(noise(8, 0.2)), "no clear hit"),
    "hiss sweep": ("sweep", stereo(noise(4, 0.2)), "no clear hit"),
    "hiss downlifter": ("downlifter", stereo(noise(4, 0.2)), "no clear hit"),
    "hiss rewind": ("rewind", stereo(noise(3, 0.2)), "no clear hit"),
}


@pytest.mark.parametrize("name", BAD)
def test_bad_clips_are_rejected(tmp_path, name):
    kind, audio, why = BAD[name]
    report = build(tmp_path, FxBankPlan(items=[item(kind, audio.shape[1] / RATE)]), log=lambda _: None,
                   generator=fake_generator({f"test {kind}": audio}))
    assert report.kept == 0
    (reason,) = report.rejected.values()
    assert reason.startswith(why)
    assert store.load_index(tmp_path) == []
    assert not list((tmp_path / kind).glob("*.wav"))


def test_the_beat_grid_is_fitted_to_the_drum_attacks(tmp_path):
    # The beat tracker is 20 ms late and 0.4 BPM fast, as it was on real generated clips.
    make_bank(tmp_path, {"drum_bridge": drums(100)}, fake_analyzer(100.4, lead=0.27))
    (found,) = store.load_index(tmp_path)
    assert found.bpm == pytest.approx(100, abs=0.05)
    assert found.hit_at_s == pytest.approx(0.25, abs=0.003)


def test_a_drum_clip_without_a_steady_beat_is_rejected(tmp_path):
    plan = FxBankPlan(items=[item("drum_bridge", 8, "sa3-small-music")])
    report = build(tmp_path, plan, analyzer=fake_analyzer(100, confidence=0.3), log=lambda _: None,
                   generator=fake_generator({"test drum_bridge": drums(100, 3)}))
    assert "unsteady beat" in next(iter(report.rejected.values()))


def test_clean_sine_is_not_called_clipped():
    t = np.arange(2 * RATE) / RATE
    detect.check_clean(stereo(np.sin(2 * np.pi * 40 * t) * 10 ** (-1 / 20)), RATE)


def test_noise_is_unpitched_and_a_note_is_pitched():
    t = np.arange(2 * RATE) / RATE
    assert not detect.tonality(stereo(noise(2, 0.3)), RATE)[0]
    pitched, chroma = detect.tonality(stereo(0.5 * np.sin(2 * np.pi * 220 * t)), RATE)
    assert pitched and int(np.argmax(chroma)) == 9  # A


def test_clips_are_normalised_and_indexed(bank):
    for clip in store.load_index(bank.cache_dir):
        audio, rate = store.read_wav(Path(clip.path))
        peak_db = float(detect.db(np.abs(audio).max()))
        assert peak_db <= -0.99
        assert clip.lufs == pytest.approx(-14, abs=0.3) or peak_db >= -1.1  # peaks can hold it back
        saved = json.loads(Path(clip.path).with_suffix(".json").read_text())
        assert FxClip.model_validate(saved) == clip


def test_renders_are_quieter_than_the_bank(bank):
    clip = next(c for c in store.load_index(bank.cache_dir) if c.kind == "impact")
    full, _ = store.read_wav(Path(clip.path))
    _, out = rendered(bank, "impact", 2, 100)
    assert float(detect.db(np.abs(out).max() / np.abs(full).max())) == pytest.approx(-8, abs=0.2)


def test_build_resumes_without_redoing_anything(tmp_path):
    calls = []
    run = fake_generator({"test riser": riser(), "test impact": stereo(silence(4))}, calls)
    plan = FxBankPlan(items=[item("riser", 8.5), item("impact", 4)])
    first = build(tmp_path, plan, generator=run, log=lambda _: None)
    assert (first.kept, len(first.rejected), len(calls)) == (1, 1, 2)
    second = build(tmp_path, plan, generator=run, log=lambda _: None)
    assert (second.skipped, second.made, len(calls)) == (2, 0, 2)
    assert len(store.load_index(tmp_path)) == 1
    assert len((tmp_path / "build.log").read_text().splitlines()) == 2


def test_an_interrupted_build_processes_what_was_already_generated(tmp_path):
    planned = item("riser", 8.5)
    store.write_wav(tmp_path / "raw" / f"{clip_id(planned, 1)}.wav", riser(), RATE)
    calls = []
    report = build(tmp_path, FxBankPlan(items=[planned]), log=lambda _: None,
                   generator=fake_generator({}, calls))
    assert report.kept == 1 and calls == []


def test_a_second_build_of_the_same_bank_is_refused(tmp_path):
    with store.build_lock(tmp_path), pytest.raises(RuntimeError, match="already running"):
        build(tmp_path, FxBankPlan(items=[]), log=lambda _: None)


def clip(name, kind="riser", pitched=False, camelot=None, hit=8.0):
    return FxClip(version=BANK_VERSION, id=name, kind=kind, model="sa3-small-sfx", prompt="p", seed=1,
                duration_s=hit + 0.5, sample_rate=RATE, hit_at_s=hit, pitched=pitched, camelot=camelot,
                bpm=None, lufs=-14, path=f"{name}.wav")


def test_semitones_between_camelot_keys():
    assert semitones_to("8A", "8B") == 0
    assert semitones_to("8A", "9A") == 0  # neighbours already mix
    assert semitones_to("7B", "8A") == 0
    assert semitones_to("8A", "3A") == 1  # up to B flat minor
    assert semitones_to("8A", "1A") == -1
    for a in range(1, 13):
        assert all(abs(semitones_to(f"{a}A", f"{b}B")) <= 3 for b in range(1, 13))


def test_a_pitched_clip_is_shifted_into_key():
    tonal = clip("tonal", pitched=True, camelot="1A")
    assert choose([tonal], "riser", 4, 100, "8A", 1) == (tonal, 1)
    assert choose([tonal], "riser", 4, 100, None, 1) == (tonal, 0)


def test_a_short_one_shot_is_not_slowed_for_nothing(bank):
    result, _ = rendered(bank, "riser", 8, 85)  # 22.6 s asked of an 8 s riser
    assert result.stretch_ratio == 1
    assert result.hit_at_s == pytest.approx(8.0, abs=TOLERANCE_S)


@pytest.mark.parametrize("kind", ["riser", "downlifter", "drum_bridge"])
def test_pitch_shifting_keeps_the_hit(bank, kind):
    found = next(c for c in store.load_index(bank.cache_dir) if c.kind == kind)
    audio, rate = store.read_wav(Path(found.path))
    out, hit, _ = fit(audio, rate, found, 2, 100, 3)
    measured = last_loud(out) if kind == "riser" else first_loud(out, 0.15)
    assert abs(measured - hit / rate) <= TOLERANCE_S


def test_choice_prefers_unpitched_and_repeats_with_the_seed():
    clips = [clip("a"), clip("b"), clip("c"), clip("tonal", pitched=True, camelot="8A")]
    picks = [choose(clips, "riser", 4, 100, "8A", seed)[0].id for seed in range(30)]
    assert picks == [choose(clips[::-1], "riser", 4, 100, "8A", seed)[0].id for seed in range(30)]
    assert set(picks) == {"a", "b", "c"}


def test_a_long_enough_riser_is_preferred():
    short, long = clip("short", hit=8), clip("long", hit=16)
    assert choose([short, long], "riser", 8, 85, None, 1)[0] == long  # 8 bars at 85 BPM is 22.6 s


def test_plans_have_no_air_horns():
    full = default_plan()
    assert sum(len(i.seeds) for i in full.items) == 204
    assert sum(len(i.seeds) for i in small_plan().items) <= 30
    kinds = {i.kind for i in full.items}
    assert {"rewind", "glitch", "drum_bridge"} <= kinds and "horn" not in kinds
    assert not any("horn" in i.prompt.lower() for i in full.items)
    ids = [clip_id(i, s) for i in full.items for s in i.seeds]
    assert len(set(ids)) == len(ids)


# --- bass notes, drum timing, half time, several users, moved or damaged banks

NOTES = {"E1": (41.20, 4), "G1": (49.00, 7), "A#1": (58.27, 10), "B0": (30.87, 11)}


@pytest.mark.parametrize("name", NOTES)
@pytest.mark.parametrize("decay_s", [0.3, 0.7])
def test_a_decaying_bass_note_gets_its_own_key(name, decay_s):
    hz, pitch_class = NOTES[name]
    t = np.arange(4 * RATE) / RATE
    boom = np.concatenate([np.zeros(RATE // 3), np.sin(2 * np.pi * hz * t) * np.exp(-t / decay_s) * 0.7])
    pitched, chroma = detect.tonality(stereo(boom), RATE)
    assert pitched and int(np.argmax(chroma)) == pitch_class


@pytest.mark.parametrize(("top", "bottom", "seconds"), [(80, 30, 4), (100, 30, 3), (200, 30, 2)])
@pytest.mark.parametrize("decay_s", [0.5, 1.5])
def test_a_sub_sweep_is_unpitched(top, bottom, seconds, decay_s):
    t = np.arange(seconds * RATE) / RATE
    hz = top * (bottom / top) ** (t / seconds)
    sweep = np.sin(2 * np.pi * np.cumsum(hz) / RATE) * np.exp(-t / decay_s)
    assert not detect.tonality(stereo(sweep * 0.7), RATE)[0]


@pytest.mark.parametrize("band", [(25, 60), (30, 100), (25, 2000)])
def test_a_rumble_is_unpitched(band):
    from scipy.signal import butter, sosfilt

    hiss = np.random.default_rng(3).uniform(-1, 1, 4 * RATE)
    rumble = sosfilt(butter(4, band, "bandpass", fs=RATE, output="sos"), hiss)
    rumble *= np.exp(-np.arange(4 * RATE) / RATE)
    assert not detect.tonality(stereo(rumble), RATE)[0]


def dense_drums(bpm, bars=10, lead=0.25):
    """Noise hits on every 16th and a kick on every half beat bar."""
    rng = np.random.default_rng(3)
    beat = 60 / bpm
    audio = np.zeros(round((lead + bars * 4 * beat + 0.3) * RATE))
    t = np.arange(round(0.03 * RATE)) / RATE
    low = np.arange(round(0.25 * RATE)) / RATE
    kick = np.sin(2 * np.pi * 55 * low) * np.exp(-low / 0.08) * 0.6
    for i in range(bars * 16):
        at = round((lead + i * beat / 4) * RATE)
        audio[at : at + len(t)] += rng.uniform(-1, 1, len(t)) * np.exp(-t / 0.004) * (0.15 if i % 4 else 0.4)
        if i % 8 == 0:
            audio[at : at + len(kick)] += kick
    return stereo(audio)


def hit_errors_ms(out, at, period_s, count):
    """How far each 16th's attack is from the grid starting at sample `at`."""
    diff = np.diff(out[0], prepend=0)
    level = np.sqrt(np.convolve(diff**2, np.ones(44) / 44, "same"))
    rise = level[44:] - level[:-44]
    reach = round(0.04 * RATE)
    errors = []
    for k in range(count):
        expected = round(at + k * period_s / 4 * RATE)
        low = max(0, expected - reach)
        errors.append((low + int(np.argmax(rise[low : expected + reach])) + 22 - expected) / RATE * 1000)
    return np.array(errors)


def drum_clip(bpm, seconds, hit=0.25, name="drums"):
    return FxClip(version=BANK_VERSION, id=name, kind="drum_bridge", model="sa3-small-music", prompt="p",
                seed=1, duration_s=seconds, sample_rate=RATE, hit_at_s=hit, pitched=False, camelot=None,
                bpm=bpm, lufs=-14, path=f"{name}.wav")


@pytest.mark.parametrize("semitones", [0, 2])
@pytest.mark.parametrize("ratio", [0.85, 1.17])
def test_stretched_drums_stay_on_the_grid_in_every_bar(ratio, semitones):
    audio = dense_drums(100)
    bpm = 100 * ratio
    out, at, used = fit(audio, RATE, drum_clip(100, audio.shape[1] / RATE), 8, bpm, semitones)
    assert used == pytest.approx(ratio)
    assert out.shape[1] == at + round(8 * 240 / bpm * RATE)
    errors = hit_errors_ms(out, at, 60 / bpm, 8 * 16 - 1).tolist()
    for bar in range(8):
        in_bar = np.abs(errors[bar * 16 : (bar + 1) * 16])
        # Re-pitched drums are stretched further, which smears the odd quiet hit; the grid still holds.
        worst = np.percentile(in_bar, 85) if semitones else in_bar.max()
        assert np.median(in_bar) < 2 and worst < 5, (bar, worst)
    # No gap left at the end by taking the delay off.
    assert np.abs(out[:, -RATE // 5 : -RATE // 50]).max() > 0.05


@pytest.mark.parametrize(("bpm", "clip_bpm", "factor"), [(75, 140, 2), (75, 150, 2), (180, 90, 0.5)])
def test_drums_run_at_half_or_double_time(bpm, clip_bpm, factor):
    audio = dense_drums(clip_bpm)
    clip = drum_clip(clip_bpm, audio.shape[1] / RATE)
    assert choose([clip], "drum_bridge", 4, bpm, None, 1)[0] == clip
    out, at, ratio = fit(audio, RATE, clip, 4, bpm, 0)
    assert ratio == pytest.approx(bpm * factor / clip_bpm)
    assert out.shape[1] - at == round(4 * 240 / bpm * RATE)  # the asked bars at the asked tempo
    count = int(4 * factor) * 16 - 1
    assert np.abs(hit_errors_ms(out, at, 60 / (bpm * factor), count)).max() < 5


def test_the_asked_tempo_is_preferred_to_half_time():
    near, double = drum_clip(90, 20, name="near"), drum_clip(180, 20, name="double")
    assert {choose([near, double], "drum_bridge", 2, 90, None, s)[0].id for s in range(20)} == {"near"}
    with pytest.raises(LookupError):  # too short once the bars are doubled
        choose([drum_clip(150, 8)], "drum_bridge", 4, 75, None, 1)


@pytest.fixture
def small_bank(tmp_path):
    make_bank(tmp_path / "bank", {"riser": riser()})
    return tmp_path / "bank"


def run_threads(target, count=8):
    errors: list[BaseException] = []

    def guarded(i):
        try:
            target(i)
        except BaseException as error:  # noqa: B036 - reported to the test
            errors.append(error)

    threads = [threading.Thread(target=guarded, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return errors


def test_the_same_pick_from_several_threads(small_bank):
    bank = FxBank(small_bank)
    for round_ in range(4):
        start = threading.Barrier(4)

        def pick(_, bpm=100 + round_, start=start):
            start.wait()
            result = bank.pick("riser", 2, bpm, None, 1)
            assert store.read_wav(Path(result.audio_path))[0].shape[1] > 0

        assert run_threads(pick, 4) == []
    assert not list((small_bank / "renders").glob("*.part"))


def test_the_same_pick_from_two_processes(small_bank):
    """The file must open straight after pick, even while the other process finishes the same one."""
    code = (
        "import sys, soundfile; from pathlib import Path; from dj.ai.fxbank import FxBank\n"
        "bank = FxBank(Path(sys.argv[1]))\n"
        "bank.pick('riser', 1, 99, None, 1); print('ready', flush=True); input()\n"
        "for i in range(25): soundfile.read(bank.pick('riser', 1, 100 + i / 4, None, 1).audio_path)\n"
    )
    both = [
        subprocess.Popen([sys.executable, "-c", code, str(small_bank)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(2)
    ]  # fmt: skip
    for one in both:
        assert one.stdout.readline().strip() == "ready"
    for one in both:
        one.stdin.write("\n")
        one.stdin.flush()
    for one in both:
        assert one.communicate(timeout=60)[1] == ""
        assert one.returncode == 0


def test_the_index_can_be_rewritten_while_it_is_read(small_bank):
    clips = store.load_index(small_bank)
    stop = threading.Event()

    def use(i):
        if i == 0:
            try:
                for _ in range(100):
                    store.rebuild_index(small_bank)
            finally:
                stop.set()
        else:
            while not stop.is_set():
                assert store.load_index(small_bank) == clips
                time.sleep(0.001)

    assert run_threads(use, 3) == []


def test_a_locked_index_is_not_an_empty_bank(small_bank, monkeypatch):
    def locked(self, *args, **kwargs):
        raise PermissionError("locked")

    monkeypatch.setattr(store, "BUSY_WAITS_S", (0.001,))
    monkeypatch.setattr(Path, "read_text", locked)
    with pytest.raises(PermissionError):
        store.load_index(small_bank)


def test_writing_waits_for_a_reader_to_let_go(tmp_path):
    target = tmp_path / "index.json"
    store.write_json(target, 1)
    reader = open(target, "rb")
    release = threading.Timer(0.1, reader.close)
    release.start()
    store.write_json(target, 2)
    release.join()
    assert store.read_json(target) == 2
    assert os.listdir(tmp_path) == ["index.json"]


def test_a_moved_bank_still_works(small_bank, tmp_path):
    FxBank(small_bank).pick("riser", 2, 100, None, 1)
    moved = tmp_path / "moved"
    shutil.move(small_bank, moved)
    for bpm in (100, 110):  # one render that was there already, one new
        result = FxBank(moved).pick("riser", 2, bpm, None, 1)
        assert Path(result.audio_path).is_relative_to(moved) and Path(result.audio_path).is_file()
    assert [Path(c.path).is_relative_to(moved) for c in store.rebuild_index(moved)] == [True]


def test_clips_with_missing_audio_are_skipped(tmp_path):
    make_bank(tmp_path, {"riser": riser(), "tape_stop": riser(3)})
    next(tmp_path.glob("tape_stop/*.wav")).unlink()
    assert [c.kind for c in store.load_index(tmp_path)] == ["riser"]
    with pytest.raises(LookupError):
        FxBank(tmp_path).pick("tape_stop", 1, 100, None, 1)
    next(tmp_path.glob("riser/*.wav")).write_bytes(b"not audio")
    with pytest.raises(LookupError):
        FxBank(tmp_path).pick("riser", 1, 100, None, 1)


def test_nearby_tempos_share_a_render_and_old_renders_are_removed(small_bank):
    bank = FxBank(small_bank)
    first = bank.pick("riser", 2, 100.001, None, 1)
    assert bank.pick("riser", 2, 99.998, None, 1) == first
    second = bank.pick("riser", 2, 110, None, 1)
    renders = small_bank / "renders"
    os.utime(first.audio_path, (1000, 1000))
    os.utime(second.audio_path, (2000, 2000))
    third = bank.pick("riser", 2, 120, None, 1)

    with open(first.audio_path, "rb"):  # in use: stays, and the next oldest goes instead
        prune_renders(renders, cap=Path(third.audio_path).stat().st_size * 2)
    assert Path(first.audio_path).is_file() and not Path(second.audio_path).exists()
    prune_renders(renders, cap=0)  # the one just made is recent, so it stays
    assert [p.name for p in renders.glob("*.wav")] == [Path(third.audio_path).name]
    assert len(list(renders.glob("*.json"))) == 1


def test_a_new_bank_version_measures_again_without_generating(tmp_path):
    make_bank(tmp_path, {"riser": riser()})
    record = next(tmp_path.glob("riser/*.json"))
    old = store.read_json(record) | {"version": BANK_VERSION - 1}
    store.write_json(record, old)
    store.write_json(tmp_path / "index.json", {"version": BANK_VERSION - 1, "clips": [old]})
    calls: list = []
    report = build_module.build(tmp_path, FxBankPlan(items=[item("riser", riser().shape[1] / RATE)]),
                                generator=fake_generator({}, calls), log=lambda _: None)
    assert (report.kept, report.made, calls) == (1, 0, [])
    assert [c.version for c in store.load_index(tmp_path)] == [BANK_VERSION]


def test_the_index_is_written_during_the_build(tmp_path, monkeypatch):
    monkeypatch.setattr(build_module, "INDEX_EVERY", 2)
    real, sizes = store.rebuild_index, []
    def rebuild(bank):
        clips = real(bank)
        sizes.append(len(clips))
        return clips

    monkeypatch.setattr(store, "rebuild_index", rebuild)
    monkeypatch.setattr(store, "load_index", lambda bank: [])
    sounds = {"riser": riser(), "tape_stop": riser(3), "rewind": riser(3), "glitch": riser(3),
              "reverse_cymbal": riser(4)}
    make_bank(tmp_path, sounds)
    assert sizes == [2, 4, 5]


def test_a_melodic_clip_is_always_kept_in_key(tmp_path):
    make_bank(tmp_path, {"melodic_bridge": drums(100)}, fake_analyzer(100.0))
    (clip,) = store.load_index(tmp_path)
    assert clip.pitched and clip.camelot == "8A"
