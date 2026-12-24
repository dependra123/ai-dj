"""Exercise the two Python processes and publication without model weights or a GPU."""

import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from dj.analysis import lyrics, stems, voices
from dj.config import load_config
from dj.files import track_id

REAL_SCRIPT = voices.SCRIPT
RATE = voices.RATE
FAKE = """
import json, sys, os, time
from pathlib import Path
job = json.loads(Path(sys.argv[1]).read_text())
song = job["songs"][0]
out = Path(song["out"])
mode = os.environ.get("ANSWER")
if mode == "sleep":
    while True:
        Path(sys.argv[1]).with_suffix(".alive").touch()
        time.sleep(.05)
import soundfile as sf
audio, rate = sf.read(song["input"])
if mode in ("setup", "card", "memory", "song"):
    print(json.dumps(dict(step="error", kind=mode, message="no good")))
    sys.exit(1)
if mode == "silent":
    audio = audio * 0
if mode == "noise":
    import numpy
    audio = numpy.random.default_rng(0).uniform(-3.6, 3.6, audio.shape)  # written at a quarter
if mode == "short":
    audio = audio[:-1]
if mode == "nan":
    audio[0] = float("nan")
    sf.write(out, audio, rate, format="WAV", subtype="FLOAT")
else:
    sf.write(out, audio / 4, rate, subtype="PCM_24")
print(json.dumps(dict(step="done")))
"""


@pytest.fixture
def song(tmp_path, monkeypatch):
    home = tmp_path / "données 音"
    library = tmp_path / "music 🎧"
    library.mkdir()
    monkeypatch.setenv("DJ_LIBRARY", str(library))
    monkeypatch.setenv("DJ_DATA_DIR", str(home))
    monkeypatch.setenv("DJ_SEPARATOR_PYTHON", sys.executable)
    monkeypatch.delenv("ANSWER", raising=False)
    monkeypatch.delenv("DJ_VOICES_CARD_WAIT_S", raising=False)
    for name, value in [("_card_from", 0.0), ("_working", None), ("_owner", None), ("_server", None),
                        ("_spare", None), ("_unsaved", {})]:
        monkeypatch.setattr(voices, name, value)
    script = tmp_path / "séparer.py"
    script.write_text(FAKE, encoding="utf-8")
    monkeypatch.setattr(voices, "SCRIPT", script)
    path = library / "島 ♫.wav"
    t = np.arange(RATE + 137) / RATE
    mix = np.stack([1.7 * np.sin(333 * t), 1.6 * np.cos(123 * t)], axis=1)
    mix = (mix * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))[:, None]).astype("float32")
    sf.write(path, mix, RATE, subtype="FLOAT")
    tid = track_id(path)
    base = load_config().track_cache(tid)
    (base / "stems").mkdir(parents=True)
    for name in stems.NAMES:
        # The voice is turned over, so that it isn't a copy of the backing, as no real voice is.
        sf.write(base / "stems" / f"{name}.flac", mix / (-4 if name == "vocals" else 8), RATE)
    for name in ["lyrics", "transcript", "stems/chroma", "stems/levels"]:
        (base / f"{name}.json").write_text('{"old":true}')

    calls = []

    def demucs(audio):
        calls.append(audio)
        # Deliberately inconsistent and over full scale, even in isolation.
        return dict(drums=audio * 2, bass=-audio * 1.5, other=audio * 0.1, vocals=audio * 0.2)

    monkeypatch.setattr(stems, "_split", demucs)
    monkeypatch.setattr(stems, "_chroma", lambda audio, rate: [[int(np.max(audio) * 100)] * 12])
    monkeypatch.setattr(lyrics, "find_notes", lambda *args: [])
    monkeypatch.setitem(sys.modules, "librosa", SimpleNamespace(resample=lambda a, **kwargs: a))
    fake_model = SimpleNamespace(transcribe=lambda *a, **kw: ([], None))
    monkeypatch.setattr(lyrics, "_whisper", lambda threads: fake_model)
    cached = home / "separator" / "voices" / f"{tid}.flac"
    return SimpleNamespace(tid=tid, path=path, base=base, cached=cached, mix=mix, calls=calls)


def save_voice(song):
    song.cached.parent.mkdir(parents=True)
    sf.write(song.cached, song.mix / 4, RATE, subtype="PCM_24")


def test_upgrade_and_pin_held_song(song):
    s = song
    old = stems.load_stems(s.tid)
    assert voices.pending() == [(s.tid, s.path)]
    with open(old.vocals, "rb") as held, voices.pin(s.tid):
        new = voices.upgrade(s.tid, s.path)
        assert voices.generation(s.tid) == s.base
        assert held.read(4) == b"fLaC"
        assert old.vocals != new.vocals
        assert Path(old.vocals).is_file()
        assert json.loads((s.base / "lyrics.json").read_text()) == {"old": True}
    root = voices.generation(s.tid)
    assert root != s.base
    saved = {}
    for name in stems.NAMES:
        path = Path(getattr(new, name))
        assert path.parent == root / "stems"
        audio, rate = sf.read(path)
        assert rate == RATE and audio.shape == s.mix.shape
        saved[name] = audio
    assert np.max(np.abs(s.mix)) > 1
    assert np.mean((sum(saved.values()) - s.mix) ** 2) < 1e-5 * np.mean(s.mix**2)
    np.testing.assert_allclose(saved["vocals"], s.mix / 4, atol=5e-7)
    np.testing.assert_allclose(s.calls[0].T, s.mix * 0.75, atol=2e-7)
    record = json.loads((root / "models.json").read_text())
    assert record["error_db"] < -50 and record["vocals"] == voices.MODEL and record["backing"] == stems.MODEL
    words = lyrics.Lyrics.model_validate_json((root / "lyrics.json").read_bytes())
    assert words.track_id == s.tid and any(words.voice)
    assert json.loads((root / "transcript.json").read_text())["model"] == lyrics.MODEL
    assert json.loads((root / "stems/levels.json").read_text())["vocals"]
    peak = np.max(saved["vocals"].mean(axis=1))
    assert json.loads((root / "stems/chroma.json").read_text())["voice"][0][0] == int(peak * 100)
    assert voices.pending() == []
    assert voices.upgrade(s.tid, s.path) == new and len(s.calls) == 1


def test_damaged_saved_voice_and_damaged_resume(song, monkeypatch):
    s = song
    s.cached.parent.mkdir(parents=True)
    sf.write(s.cached, s.mix[:-5] / 4, RATE, subtype="PCM_24")  # too short: made again

    class Crash(BaseException):
        pass

    def crash(*args):
        raise Crash

    with monkeypatch.context() as m:
        m.setattr(stems, "stem_levels", crash)
        with pytest.raises(Crash):
            voices.upgrade(s.tid, s.path)
    assert sf.info(s.cached).frames == len(s.mix)
    drums = s.base / f".{voices.VERSION}.tmp" / "stems" / "drums.flac"
    drums.write_bytes(drums.read_bytes()[:200])  # what a power cut can leave behind the marker
    voices.upgrade(s.tid, s.path)
    root = voices.generation(s.tid)
    assert all(sf.info(root / "stems" / f"{n}.flac").frames == len(s.mix) for n in stems.NAMES)
    assert len(s.calls) == 2


def test_quick_split_first_and_optional_install(song, monkeypatch):
    s = song
    monkeypatch.setenv("DJ_SEPARATOR_PYTHON", str(s.base / "missing"))
    assert not voices.available() and not voices.pending()
    assert voices.upgrade(s.tid, s.path) == stems.load_stems(s.tid)
    monkeypatch.delenv("DJ_SEPARATOR_PYTHON")
    assert voices._python() == s.cached.parent.parent / "venv-dml/Scripts/python.exe"
    monkeypatch.setenv("DJ_SEPARATOR_PYTHON", sys.executable)
    Path(stems.load_stems(s.tid).other).unlink()
    assert not voices.pending()
    assert voices.upgrade(s.tid, s.path).vocals is None
    assert not s.calls
    db = sqlite3.connect(load_config().db_path)
    db.execute("CREATE TABLE tracks (id, path, stems_ready)")
    db.execute("INSERT INTO tracks VALUES (?, ?, 0)", (s.tid, str(s.path)))
    db.commit()
    try:
        assert voices._queues() == ([(s.tid, s.path)], [])
        voices._quick(s.tid, s.path)
        assert db.execute("SELECT stems_ready FROM tracks").fetchone() == (1,)
        assert voices.pending() == [(s.tid, s.path)]
    finally:
        db.close()


@pytest.mark.parametrize("mode", ["short", "nan"])
def test_bad_answer_is_never_cached(song, monkeypatch, mode):
    monkeypatch.setenv("ANSWER", mode)
    with pytest.raises(ValueError, match="finite"):
        voices.upgrade(song.tid, song.path)
    assert voices.generation(song.tid) == song.base
    assert not song.cached.exists() and not song.calls


@pytest.mark.parametrize("step", [*stems.NAMES, "marker", "levels", "chroma", "words", "before", "after"])
def test_interruption_and_restart(song, monkeypatch, step):
    s = song
    save_voice(s)

    class Crash(BaseException):
        pass

    def crash_after(function, predicate=lambda *args, **kw: True):
        def interrupted(*args, **kw):
            result = function(*args, **kw)
            if predicate(*args, **kw):
                raise Crash
            return result
        return interrupted

    with monkeypatch.context() as m:
        if step in stems.NAMES:
            m.setattr(sf, "write", crash_after(sf.write, lambda path, *a, **kw: Path(path).stem == step))
        elif step == "marker":
            m.setattr(os, "replace", crash_after(os.replace))
        elif step == "levels":
            m.setattr(stems, "stem_levels", crash_after(stems.stem_levels))
        elif step == "chroma":
            m.setattr(stems, "pitch_classes", crash_after(stems.pitch_classes))
        elif step == "words":
            m.setattr(lyrics, "transcribe", crash_after(lyrics.transcribe))
        elif step == "before":
            m.setattr(os, "rename", crash_after(lambda *a: None))
        else:
            m.setattr(os, "rename", crash_after(os.rename))
        with pytest.raises(Crash):
            voices.upgrade(s.tid, s.path)
    seen = voices.generation(s.tid)
    assert (seen == s.base) == (step != "after")
    for name in stems.NAMES:
        assert sf.info(seen / "stems" / f"{name}.flac").frames == len(s.mix)
    for name in ["lyrics", "transcript", "stems/levels", "stems/chroma"]:
        assert ("old" in json.loads((seen / f"{name}.json").read_text())) == (seen == s.base)
    voices.upgrade(s.tid, s.path)
    assert voices.generation(s.tid) != s.base
    assert len(s.calls) == (2 if step in stems.NAMES else 1)


def test_tool_checks_hash_before_torch_and_resumes(song):
    s = song
    save_voice(s)
    model = s.base / voices.MODEL
    model.write_bytes(b"incorrect")
    job = s.base / "job.json"
    answer = s.base / "new.flac"
    songs = [{"input": str(s.path), "out": str(out)} for out in [s.cached, answer]]
    job.write_text(json.dumps(dict(model_dir=str(s.base), songs=songs)))
    result = subprocess.run([sys.executable, REAL_SCRIPT, job], capture_output=True, text=True)
    steps = [json.loads(line) for line in result.stdout.splitlines()]
    assert result.returncode and [s["step"] for s in steps] == ["start", "skip", "start", "error"]
    assert "SHA-256" in steps[-1]["message"] and not answer.exists()


def test_tool_verified_bytes_gain_length_and_resume(song, monkeypatch):
    spec = importlib.util.spec_from_file_location("split", REAL_SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    checkpoint = song.base / tool.MODEL
    checkpoint.write_bytes(b"fake weights")
    tool.SHA256 = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    monkeypatch.setenv("AUDIO_SEPARATOR_FORCE_DML_MDXC", "1")
    monkeypatch.setenv("TORCH_FORCE_WEIGHTS_ONLY_LOAD", "1")
    monkeypatch.setattr(tool, "slice_layers", lambda torch: None)
    events = []
    monkeypatch.setattr(tool, "report", lambda event, **kw: events.append(event))

    def load(stream, *, weights_only):
        assert weights_only is True and stream.read() == b"fake weights"

    torch = SimpleNamespace(load=load, no_grad=nullcontext)
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "torch_directml", SimpleNamespace(is_available=lambda: True))

    class Fake:
        def __init__(self, **kwargs):
            self.model_instance = self
            self.torch_device = "privateuseone:0"

        def load_model(self, name):
            checkpoint.write_bytes(b"changed after hashing")
            torch.load(checkpoint, weights_only=False)

        def demix(self, audio):
            assert np.max(np.abs(audio)) == pytest.approx(0.9)
            return {"Vocals": audio / 4}

    monkeypatch.setitem(sys.modules, "audio_separator.separator", SimpleNamespace(Separator=Fake))
    job = dict(model_dir=str(song.base), songs=[dict(input=str(song.path), out=str(song.cached))])
    tool.run(job)
    tool.run(job)
    assert events == ["start", "verified", "loaded", "done", "start", "skip"]
    assert torch.load is load
    audio, rate = sf.read(song.cached)
    np.testing.assert_allclose(audio, song.mix / 4, atol=2e-7)
    assert rate == RATE and not list(song.cached.parent.glob("*.part"))


@pytest.fixture
def model_cache(song, tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setenv("TORCH_HOME", str(tmp_path / "torch"))

    def snapshot(repo, files):
        root = tmp_path / "hub" / ("models--" + repo.replace("/", "--"))
        (root / "refs").mkdir(parents=True)
        (root / "refs" / "main").write_text("abc")
        folder = root / "snapshots" / "abc"
        folder.mkdir(parents=True)
        for name in files:
            (folder / name).touch()
        return folder

    demucs = snapshot("adefossez/HTDemucs", ["955717e8.safetensors", "htdemucs.yaml"])
    whisper = snapshot(f"Systran/faster-whisper-{lyrics.MODEL}",
                       ["model.bin", "config.json", "tokenizer.json", "vocabulary.txt"])
    weights = voices._home() / "models-dml" / voices.MODEL
    weights.parent.mkdir(parents=True, exist_ok=True)
    weights.touch()
    weights.with_suffix(".yaml").touch()
    return demucs, whisper, weights


@pytest.mark.parametrize("name", ["955717e8.safetensors", "htdemucs.yaml"])
def test_model_cache_demucs(model_cache, tmp_path, monkeypatch, name):
    demucs, _, _ = model_cache
    assert voices._missing_model() is None
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "other"))
    assert voices._missing_model(upgrading=False) is None
    (demucs / name).unlink()
    assert name in voices._missing_model(upgrading=False)
    folder = tmp_path / "torch" / "hub" / "checkpoints"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "955717e8-8726e21a.th").touch()
    assert voices._missing_model() is None


def test_model_cache_quick_then_upgrade(model_cache, song, monkeypatch):
    _, whisper, weights = model_cache
    log, *_ = library(song, monkeypatch, quick=[1], upgrades=[2])
    monkeypatch.setattr(voices, "_server", os.getpid())
    for path in (weights, weights.with_suffix(".yaml"), whisper / "model.bin"):
        path.unlink()
        assert voices._missing_model(upgrading=False) is None
        assert path.name in voices._missing_model()
        if path == weights:
            voices._work(idle=True, one=False)
            assert log == ["q1"]
        path.touch()


def test_music_stops_worker_and_separator(song, monkeypatch, model_cache):
    # Run the real worker entry point and job object, substituting only the GPU script.
    monkeypatch.setenv("ANSWER", "sleep")
    monkeypatch.setenv("DJ_VOICES_CARD_WAIT_S", "0")
    original = subprocess.Popen
    children = []

    def launch(command, **kwargs):
        code = (f"from dj.analysis import voices as v; v.SCRIPT=v.Path({str(voices.SCRIPT)!r}); "
                "raise SystemExit(v._main())")
        child = original([sys.executable, "-c", code, *command[3:]], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(subprocess, "Popen", launch)
    stop, playing = threading.Event(), threading.Event()
    alive = song.base / f".{voices.VERSION}.tmp" / "job.alive"
    thread = threading.Thread(target=voices.run_when_idle, args=(lambda: not playing.is_set(), stop))
    thread.start()
    try:
        deadline = time.monotonic() + 60
        while not alive.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert alive.exists()
        assert json.loads(voices._state_path().read_text())["running"] == f"upgrade:{song.tid}"
        playing.set()
        children[0].wait(timeout=60)
        stamp = alive.stat().st_mtime_ns
        time.sleep(0.3)
        assert alive.stat().st_mtime_ns == stamp and len(children) == 1
        assert voices.generation(song.tid) == song.base
        state = voices._state()  # music stopped it, so the song is not blamed
        assert state["running"] is None and not state["failed"]
        playing.clear()
        deadline = time.monotonic() + 60
        def again():  # the new worker clears the work folder before the separator touches it
            return alive.exists() and alive.stat().st_mtime_ns != stamp

        while not again() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert again() and len(children) == 2
    finally:
        stop.set()
        thread.join(60)
        for child in children:
            child.wait(timeout=60)
    assert not thread.is_alive()


class Crash(BaseException):
    """Stands for the process dying: nothing may catch it."""


def raising(error):
    def fail(*args, **kwargs):
        raise error

    return fail


def work_folder(s):
    return s.base / f".{voices.VERSION}.tmp"


def interrupted_after_stems(s, monkeypatch):
    save_voice(s)
    with monkeypatch.context() as m:
        m.setattr(stems, "stem_levels", raising(Crash()))
        with pytest.raises(Crash):
            voices.upgrade(s.tid, s.path)


# --- what may be published ---


@pytest.mark.parametrize("mode", ["silent", "noise"])
def test_silent_or_unrelated_voice_is_refused(song, monkeypatch, mode):
    monkeypatch.setenv("ANSWER", mode)
    with pytest.raises(voices.Hopeless):
        voices.upgrade(song.tid, song.path)
    assert voices.generation(song.tid) == song.base and not song.cached.exists() and not song.calls


def test_instrumental_may_have_a_silent_voice(song, monkeypatch):
    sf.write(song.base / "stems" / "vocals.flac", song.mix * 0, RATE)
    monkeypatch.setenv("ANSWER", "silent")
    voices.upgrade(song.tid, song.path)
    assert voices.generation(song.tid) != song.base


def test_voice_in_an_instrumental_is_refused(song):
    sf.write(song.base / "stems" / "vocals.flac", song.mix * 0, RATE)
    with pytest.raises(voices.Hopeless, match="hears none"):
        voices.upgrade(song.tid, song.path)


def test_voice_check_parts():
    t = np.arange(200 * RATE) / RATE
    mix = np.stack([np.sin(2000 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.7 * t))] * 2).astype("float32")
    old, mix = mix / 2, mix / 2 + np.random.default_rng(2).uniform(-0.3, 0.3, mix.shape).astype("float32")

    def check(voice, tmp):
        sf.write(tmp / "stems" / "vocals.flac", old.T, RATE)
        voices._check_voice(voice, mix, tmp)

    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        (tmp / "stems").mkdir()
        check(old, tmp)
        for bad, why in [(old * 3, "dB from"), (old[:, ::-1] * np.float32(1.0), "follow")]:
            with pytest.raises(voices.Hopeless, match=why):
                check(np.ascontiguousarray(bad), tmp)
        hole = old.copy()
        hole[:, 10 * RATE : 20 * RATE] *= 0.05
        with pytest.raises(voices.Hopeless, match="drops out"):
            check(hole, tmp)


def test_saved_voice_that_is_wrong_is_made_again(song):
    song.cached.parent.mkdir(parents=True)
    sf.write(song.cached, song.mix * 0, RATE, subtype="PCM_24")
    voices.upgrade(song.tid, song.path)
    np.testing.assert_allclose(sf.read(song.cached)[0], song.mix / 4, atol=5e-7)


def test_stems_that_do_not_add_up_are_refused(song, monkeypatch):
    save_voice(song)
    write = sf.write

    def spoil(path, data, *args, **kwargs):
        write(path, data * 0.5 if Path(path).stem == "other" else data, *args, **kwargs)

    monkeypatch.setattr(sf, "write", spoil)
    with pytest.raises(voices.Hopeless, match="reconstruction"):
        voices.upgrade(song.tid, song.path)
    assert voices.generation(song.tid) == song.base


@pytest.mark.parametrize("bad", [lambda a: a[:, :-1], lambda a: a * np.nan])
def test_bad_demucs_output_is_refused(song, monkeypatch, bad):
    save_voice(song)
    monkeypatch.setattr(stems, "_split", lambda audio: {n: bad(audio) for n in stems.NAMES})
    with pytest.raises(ValueError, match="Invalid Demucs"):
        voices.upgrade(song.tid, song.path)
    assert voices.generation(song.tid) == song.base


@pytest.mark.parametrize("answers", [1, 2])
def test_song_replaced_on_disk(song, monkeypatch, answers):
    """Changed before the work starts, or while it runs."""
    save_voice(song)
    seen = iter([song.tid] * (answers - 1))
    monkeypatch.setattr(voices, "identify", lambda path: next(seen, "0" * 16))
    with pytest.raises(ValueError, match="changed since scan" if answers == 1 else "changed during"):
        voices.upgrade(song.tid, song.path)
    assert voices.generation(song.tid) == song.base
    assert bool(song.calls) == (answers == 2)


def test_nothing_from_an_earlier_try_is_reused(song, monkeypatch):
    save_voice(song)
    with monkeypatch.context() as m:
        m.setattr(stems, "_split", raising(Crash()))
        with pytest.raises(Crash):
            voices.upgrade(song.tid, song.path)
    stale = dict(model=lyrics.MODEL, words=[dict(start=0.1, end=0.4, text="stale", confidence=1)])
    (work_folder(song) / "transcript.json").write_text(json.dumps(stale))
    voices.upgrade(song.tid, song.path)
    new = voices.generation(song.tid)
    assert "stale" not in (new / "transcript.json").read_text(encoding="utf-8")


# --- locks and renames ---


@pytest.mark.parametrize("name", ["voices", "stems", "lyrics"])
def test_waits_for_whoever_holds_the_song(song, name):
    save_voice(song)
    done = threading.Thread(target=voices.upgrade, args=(song.tid, song.path), daemon=True)
    with stems.song_lock(song.tid, name):
        done.start()
        done.join(3)
        assert done.is_alive() and voices.generation(song.tid) == song.base
    done.join(60)
    assert voices.generation(song.tid) != song.base


def test_rename_is_retried_while_a_scanner_holds_a_file(song, monkeypatch):
    save_voice(song)
    rename, tries = os.rename, []

    def held(old, new):
        if str(new).endswith(voices.VERSION):
            tries.append(1)
            if len(tries) < 3:
                raise PermissionError("held")
        rename(old, new)

    monkeypatch.setattr(os, "rename", held)
    voices.upgrade(song.tid, song.path)
    assert len(tries) == 3 and voices.generation(song.tid) != song.base


# --- the separator process ---


def test_separator_gets_a_time_limit_and_low_priority(song, monkeypatch):
    seen = {}
    run = subprocess.run

    def spy(command, **kwargs):
        seen.update(kwargs)
        return run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    voices.upgrade(song.tid, song.path)
    assert 900 <= seen["timeout"] < 2000
    if sys.platform == "win32":
        assert seen["creationflags"] & subprocess.IDLE_PRIORITY_CLASS


@pytest.mark.parametrize("kind", ["setup", "card", "memory", "song"])
def test_card_trouble_is_told_apart(song, monkeypatch, kind):
    monkeypatch.setenv("ANSWER", kind)
    with pytest.raises(RuntimeError) as caught:
        voices.upgrade(song.tid, song.path)
    assert isinstance(caught.value, voices.CardError) == (kind != "song")


def test_card_is_left_alone_until_its_time(song, monkeypatch):
    started = []
    run = subprocess.run
    def spy(*args, **kwargs):
        started.append(time.monotonic())
        return run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    due = time.monotonic() + 2
    monkeypatch.setattr(voices, "_card_from", due)
    voices.upgrade(song.tid, song.path)
    assert started[0] >= due


@pytest.mark.parametrize("engine", [True, False])
def test_no_network(engine):
    load = ("from dj.analysis.voices import _offline as hook" if engine else
            f"import runpy; hook = runpy.run_path({str(REAL_SCRIPT)!r})['offline']")
    code = f"{load}\nimport sys, socket\nsys.addaudithook(hook)\nsocket.getaddrinfo('localhost', 80)"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode and ("locally cached" if engine else "Offline separator") in result.stderr


def test_worker_blocks_the_network_and_speaks_utf8(song, monkeypatch):
    hooks, encodings = [], []
    monkeypatch.setattr(sys, "addaudithook", hooks.append)
    for name in ("stdout", "stderr"):
        stream = SimpleNamespace(reconfigure=lambda **kw: encodings.append(kw["encoding"]), write=len,
                                 flush=lambda: None)
        monkeypatch.setattr(sys, name, stream)
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS",
                "HF_HUB_OFFLINE"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setattr(sys, "argv", ["voices"])
    monkeypatch.setattr(voices, "_work", lambda **kw: 0)
    assert voices._main() == 0
    assert hooks == [voices._offline] and encodings == ["utf-8", "utf-8"]


def tool_run(song, monkeypatch, *, available=True, demix=None, load=None):
    """split.py's own main, with a stand-in for torch and the library."""
    model = song.base / voices.MODEL
    model.write_bytes(b"fake weights")
    job = song.base / "job.json"
    out = song.base / "out.flac"
    songs = [dict(input=str(song.path), out=str(out))]
    job.write_text(json.dumps(dict(model_dir=str(song.base), songs=songs)))
    stubs = song.base / "stubs"
    package = stubs / "audio_separator"
    package.mkdir(parents=True)
    (stubs / "torch.py").write_text("from contextlib import nullcontext as no_grad\n"
                                    "def load(stream, **kw):\n    return stream.read()\n")
    (stubs / "torch_directml.py").write_text(f"def is_available():\n    return {available}\n")
    (package / "__init__.py").write_text("")
    (package / "separator.py").write_text(
        "import torch\nclass Separator:\n"
        "    def __init__(self, **kw):\n        self.model_instance, self.torch_device = self, 'dml:0'\n"
        f"    def load_model(self, name):\n        {load or 'torch.load(name)'}\n"
        f"    def demix(self, audio):\n        {demix or 'return audio / 4'}\n")
    real_hash = "5b84f37e8d444c8cb30c79d77f613a41c05868ff9c9ac6c7049c00aefae115aa"
    code = (f"import sys, hashlib\nsys.path.insert(0, {str(stubs)!r})\n"
            f"source = open({str(REAL_SCRIPT)!r}, encoding='utf-8').read()\n"
            f"source = source.replace({real_hash!r}, "
            f"hashlib.sha256(b'fake weights').hexdigest())\n"
            "source = source.replace('slice_layers(torch)\\n        from', 'None\\n        from')\n"
            f"sys.argv = ['split.py', {str(job)!r}]\n"
            "exec(compile(source, 'split.py', 'exec'), {'__name__': '__main__'})")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8")
    events = [json.loads(line) for line in result.stdout.splitlines()]
    return events[-1], out


@pytest.mark.parametrize(
    "options, kind, words",
    [
        ({}, None, ""),
        ({"available": False}, "setup", "No DirectML card"),
        ({"load": "raise SystemExit(1)"}, "memory", "Too little GPU or system memory"),
        ({"demix": "raise RuntimeError('Could not allocate tensor')"}, "memory", "Too little GPU or system"),
        ({"demix": "raise RuntimeError('The GPU device instance has been suspended')"}, "card", "suspended"),
        ({"demix": "raise RuntimeError('odd song')"}, "song", "odd song"),
        ({"demix": "import socket; socket.getaddrinfo('localhost', 80)"}, "song", "Offline separator"),
        ({"demix": "return audio[:, :-1]"}, "song", "Invalid vocals"),
        ({"demix": "return audio * float('nan')"}, "song", "Invalid vocals"),
    ],
)
def test_tool_says_what_went_wrong(song, monkeypatch, options, kind, words):
    last, out = tool_run(song, monkeypatch, **options)
    if kind is None:
        assert last["step"] == "done" and out.exists()
    else:
        assert last["step"] == "error" and last["kind"] == kind and words in last["message"]
        assert not out.exists()


def test_tool_never_leaves_half_a_file(song, monkeypatch):
    spec = importlib.util.spec_from_file_location("split", REAL_SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setattr(tool, "load_model", lambda folder: None)
    monkeypatch.setattr(tool, "separate", lambda model, audio: audio / 4)
    monkeypatch.setattr(tool, "report", lambda *args, **kw: None)
    write = sf.write
    out, seen = song.base / "out.flac", []

    def cut_short(path, data, *args, **kwargs):
        write(path, data[: len(data) // 2], *args, **kwargs)
        seen.append(out.exists())  # a process killed here must not leave the real name behind
        raise OSError("disk full")

    monkeypatch.setattr(sf, "write", cut_short)
    with pytest.raises(OSError):
        tool.run(dict(model_dir=str(song.base), songs=[dict(input=str(song.path), out=str(out))]))
    assert seen == [False] and not out.exists() and not list(song.base.glob("*.part"))


# --- the queue ---


def library(song, monkeypatch, quick=(), upgrades=()):
    """Stand-in songs: what _work does with a queue, without any audio."""
    names = [f"{i:016x}" for i in range(20)]
    lists = [[(names[i], Path(f"{i}.wav")) for i in quick], [(names[i], Path(f"{i}.wav")) for i in upgrades]]
    done, log = set(), []

    def queues():
        return (
            [(t, p) for t, p in lists[0] if ("q", t) not in done],
            [(t, p) for t, p in lists[1] if ("u", t) not in done],
        )

    behaviour = {}

    def act(kind, tid):
        number = int(tid, 16)
        log.append(f"{kind}{number}")
        behaviour.get(f"{kind}{number}", lambda: None)()
        done.add((kind, tid))

    monkeypatch.setattr(voices, "_queues", queues)
    monkeypatch.setattr(voices, "_quick", lambda tid, path: act("q", tid))
    monkeypatch.setattr(voices, "upgrade", lambda tid, path: act("u", tid))
    monkeypatch.setattr(voices, "generation", lambda tid: song.base)
    (song.base / "models.json").write_text("{}")
    add = SimpleNamespace(quick=lambda i: lists[0].append((names[i], Path(f"{i}.wav"))))
    return log, behaviour, add, names


def rest_of(tid, kind="upgrade"):
    record = voices._state()["failed"][f"{kind}:{tid}"]
    return record["until"] - time.time()


def test_new_song_is_split_before_the_next_upgrade(song, monkeypatch):
    log, behaviour, add, _ = library(song, monkeypatch, quick=[1], upgrades=[2, 3])
    behaviour["u2"] = lambda: add.quick(4)
    assert voices._work(idle=True, one=False) == 0
    assert log == ["q1", "u2", "q4", "u3"]


def test_one_failing_song_rests_alone(song, monkeypatch):
    log, behaviour, _, names = library(song, monkeypatch, quick=[1], upgrades=[2, 3])
    behaviour["q1"] = raising(ValueError("bad"))
    behaviour["u2"] = raising(ValueError("bad"))
    assert voices._work(idle=True, one=False) == 0
    assert log == ["q1", "u2", "u3"]
    assert 590 < rest_of(names[2]) <= 600 and 590 < rest_of(names[1], "quick") <= 600
    log.clear()
    voices._work(idle=True, one=False)
    assert log == []  # both still resting
    voices._work(idle=False, one=False)  # run by hand: no waiting, quick splits are left to the worker
    assert log == ["u2"] and 1190 < rest_of(names[2]) <= 1200


def test_a_song_that_cannot_work_rests_a_day(song, monkeypatch):
    log, behaviour, _, names = library(song, monkeypatch, upgrades=[2])
    behaviour["u2"] = raising(voices.Hopeless("4.42"))
    voices._work(idle=True, one=False)
    assert rest_of(names[2]) > 80_000


def test_song_that_killed_the_worker_goes_last(song, monkeypatch):
    log, behaviour, _, names = library(song, monkeypatch, upgrades=[1, 2, 3])
    behaviour["u1"] = raising(Crash())
    with monkeypatch.context() as m:
        real = voices._note_running
        # A dead process doesn't get to clear its note.
        m.setattr(voices, "_note_running", lambda key: real(key) if key else None)
        with pytest.raises(Crash):
            voices._work(idle=True, one=False)
    assert voices._state()["running"] == f"upgrade:{names[1]}"
    log.clear()
    voices._work(idle=True, one=False)
    assert log == ["u2", "u3"] and 590 < rest_of(names[1]) <= 600
    state = voices._state()
    state["failed"][f"upgrade:{names[1]}"]["until"] = 0
    voices._save(state)
    behaviour.clear()
    log.clear()
    voices._work(idle=True, one=False)
    assert log == ["u1"] and not voices._state()["failed"]


def test_dead_song_waits_behind_the_others(song, monkeypatch):
    log, _, _, names = library(song, monkeypatch, quick=[1], upgrades=[2])
    voices._save(dict(running=None, failed={f"quick:{names[1]}": dict(n=1, until=0, died=True)}))
    voices._work(idle=True, one=False)
    assert log == ["u2", "q1"]


@pytest.mark.parametrize("error", [voices.CardError("no card"), MemoryError()])
def test_no_card_ends_the_pass(song, monkeypatch, error):
    log, behaviour, _, _ = library(song, monkeypatch, upgrades=[1, 2])
    behaviour["u1"] = raising(error)
    assert voices._work(idle=True, one=False) == voices.NO_CARD
    assert log == ["u1"]
    assert voices._state()["running"] is None
    log.clear()
    assert voices._work(idle=True, one=False) == voices.NO_CARD  # the others are not stuck behind it
    assert log == ["u2", "u1"]
    log.clear()
    behaviour.clear()
    behaviour["u2"] = raising(error)
    voices._work(idle=True, one=False)
    voices._work(idle=True, one=False)
    assert "u1" in log and not voices._state()["failed"].get("upgrade:" + "0" * 15 + "1")


def test_damaged_state_file_is_ignored(song):
    voices._state_path().parent.mkdir(parents=True)
    for text in ["{", "[]", '{"running": 1}', '{"running": null, "failed": {"a": 3}}']:
        voices._state_path().write_text(text)
        assert voices._state() == voices._empty()


# --- the supervisor ---


def drive(monkeypatch, codes, *, music=lambda now: False, card_wait="300", running=None):
    """run_when_idle on a clock of its own. Returns (time, card_in) for every pass started."""
    now = [1000.0]
    stop = threading.Event()
    passes = []
    codes = iter(codes)

    def supervise(is_idle, stopping, card_in, quick_only):
        passes.append((now[0] - 1000, card_in, quick_only))
        code = next(codes, "end")
        if code == "end":
            stop.set()
            return None
        return code

    def wait(seconds):
        now[0] += max(seconds, 1.0)
        return stop.is_set()

    monkeypatch.setenv("DJ_VOICES_CARD_WAIT_S", card_wait)
    clock = SimpleNamespace(monotonic=lambda: now[0], time=time.time, sleep=time.sleep)
    monkeypatch.setattr(voices, "time", clock)
    monkeypatch.setattr(voices, "_supervise", supervise)
    monkeypatch.setattr(voices, "_state", lambda: {**voices._empty(), "running": running})
    monkeypatch.setattr(stop, "wait", wait)
    voices.run_when_idle(lambda: not music(now[0] - 1000), stop)
    return passes


def gaps(passes):
    return [round(b[0] - a[0]) for a, b in zip(passes, passes[1:], strict=False)]


def test_rest_between_passes(song, monkeypatch):
    assert gaps(drive(monkeypatch, [0, 0])) == [60, 60]
    assert gaps(drive(monkeypatch, [1, 1, 0])) == [120, 240, 60]  # the worker itself keeps failing


def test_a_song_that_kills_the_worker_does_not_slow_the_rest(song, monkeypatch):
    assert gaps(drive(monkeypatch, [-1, -1], running="upgrade:x")) == [60, 60]


def test_card_waits_for_a_quiet_stretch(song, monkeypatch):
    assert drive(monkeypatch, [0]) == [(300, 0, False), (360, 0, False)]
    assert drive(monkeypatch, [], music=lambda now: 20 < now < 30) == [(330, 0, False)]
    assert drive(monkeypatch, [], card_wait="0") == [(0, 0, False)]
    assert drive(monkeypatch, [None])[1][0] == 601


@pytest.mark.parametrize("unset", ["", "junk", "nan", "inf", "-1"])
def test_default_quiet_time(song, monkeypatch, unset):
    assert drive(monkeypatch, [], card_wait=unset) == [(300, 0, False)]


def test_missing_local_model_skips_pass(song, monkeypatch, caplog):
    calls, _, _, _ = library(song, monkeypatch, upgrades=[1])
    monkeypatch.setattr(voices, "_server", 123)
    assert voices._work(idle=True, one=False) == 0
    assert not calls and voices.MODEL in caplog.text
    assert not voices._state()["failed"]


def test_supervisor_survives_errors(song, monkeypatch):
    calls = []
    stop = threading.Event()

    def supervise(*args):
        calls.append(1)
        if len(calls) == 2:
            stop.set()
        raise OSError("no more processes")

    monkeypatch.setenv("DJ_VOICES_CARD_WAIT_S", "0")
    monkeypatch.setattr(voices, "REST", 0.0)
    monkeypatch.setattr(voices, "_supervise", supervise)
    voices.run_when_idle(lambda: True, stop)
    assert len(calls) == 2


# --- closing the app, a locked or damaged notes file, one worker ---


def dead_process():
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


@pytest.mark.parametrize("server, blamed", [("dead", False), ("mine", True), (None, True)])
def test_a_closed_app_is_not_the_songs_fault(song, monkeypatch, server, blamed):
    log, _, _, names = library(song, monkeypatch, upgrades=[1, 2])
    pid = dict(dead=dead_process(), mine=os.getpid()).get(server)
    voices._save(dict(running=f"upgrade:{names[1]}", owner="x", server=pid, failed={}))
    voices._work(idle=True, one=False)
    assert log == (["u2"] if blamed else ["u2", "u1"])
    assert blamed or voices._state()["failed"] == {}


def test_the_worker_notes_who_started_it(song, monkeypatch, model_cache):
    log, behaviour, _, names = library(song, monkeypatch, upgrades=[1])
    seen = {}
    behaviour["u1"] = lambda: seen.update(voices._state())
    monkeypatch.setattr(sys, "argv", ["v", "--idle", "job-7", "--server", "4321"])
    monkeypatch.setattr(voices, "_join", lambda name: None)
    monkeypatch.setattr(sys, "addaudithook", lambda hook: None)
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS",
                "HF_HUB_OFFLINE"):
        monkeypatch.setenv(key, "1")
    assert voices._main() == 0
    assert (seen["running"], seen["owner"], seen["server"]) == (f"upgrade:{names[1]}", "job-7", 4321)


def test_waiting_for_the_card_is_not_work(song, monkeypatch):
    monkeypatch.setattr(voices, "_card_from", time.monotonic() + 1.5)
    monkeypatch.setattr(voices, "_working", "upgrade:x")
    voices._note_running("upgrade:x")
    seen = []
    sleep = time.sleep
    monkeypatch.setattr(time, "sleep", lambda s: (seen.append(voices._state()["running"]), sleep(s)))
    voices.upgrade(song.tid, song.path)
    assert seen and set(seen) == {None} and voices._state()["running"] == "upgrade:x"


def test_deaths_rest_an_hour_at_most(song):
    state = voices._empty()
    for _ in range(12):
        voices._strike(state, "died", died=True)
        voices._strike(state, "failed", died=False)
    assert state["failed"]["died"]["until"] - time.time() <= voices.LONGEST_REST
    assert state["failed"]["failed"]["until"] - time.time() > voices.LONGEST_REST


def test_no_card_still_splits_new_songs(song, monkeypatch):
    with monkeypatch.context() as m:
        passes = drive(m, [voices.NO_CARD, 0, voices.NO_CARD, 0])
    assert gaps(passes) == [60, 60, 60, 60]
    assert [quick for _, _, quick in passes] == [False, True, False, True, True]
    log, _, _, _ = library(song, monkeypatch, quick=[1], upgrades=[2])
    voices._work(idle=True, one=False, quick_only=True)
    assert log == ["q1"]


def test_card_rest_grows(song, monkeypatch):
    passes = drive(monkeypatch, [voices.NO_CARD, 0, voices.NO_CARD, 0, 0, 0, 0])
    tried = [at for at, _, quick in passes if not quick]
    assert [round(b - a) for a, b in zip(tried, tried[1:], strict=False)][:2] == [120, 240]


def test_supervisor_passes_quick_only_and_its_own_pid(song, monkeypatch):
    seen = []

    def launch(command, **kwargs):
        seen.append(command)
        return SimpleNamespace(poll=lambda: 0, returncode=0, pid=1)

    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr(voices, "_job", lambda: nullcontext("job"))
    for quick_only in (False, True):
        assert voices._supervise(lambda: True, threading.Event(), 0.0, quick_only) == 0
    assert ["--quick-only" in c for c in seen] == [False, True]
    assert seen[0][seen[0].index("--server") + 1] == str(os.getpid())


def test_stopping_a_worker_clears_only_its_own_note(song, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen",
                        lambda *a, **kw: SimpleNamespace(poll=lambda: None, wait=lambda t: 0, pid=1))
    monkeypatch.setattr(voices, "_job", lambda: nullcontext("job"))
    for owner, left in [("job", None), ("other", "upgrade:x")]:
        voices._save(dict(running="upgrade:x", owner=owner, failed={}))
        calls = iter([True, False])  # music starts once the worker is up
        assert voices._supervise(lambda calls=calls: next(calls), threading.Event()) is None
        assert voices._state()["running"] == left


@pytest.mark.parametrize("trouble", ["directory", "replace"])
def test_notes_that_cannot_be_written_do_not_stop_the_work(song, monkeypatch, trouble):
    log, _, _, _ = library(song, monkeypatch, upgrades=[1, 2])
    if trouble == "directory":
        voices._state_path().mkdir(parents=True)
    else:
        real = os.replace

        def held(old, new):
            if str(new).endswith("worker.json"):
                raise PermissionError("held")
            real(old, new)

        monkeypatch.setattr(os, "replace", held)
    assert voices._work(idle=True, one=False) == 0
    assert log == ["u1", "u2"]


def test_a_short_hold_on_the_notes_is_waited_out(song, monkeypatch):
    real, tries = os.replace, []

    def held(old, new):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError("held")
        real(old, new)

    monkeypatch.setattr(os, "replace", held)
    voices._note_running("upgrade:x")
    assert voices._state()["running"] == "upgrade:x"


def test_notes_that_cannot_be_read_are_not_overwritten(song, monkeypatch):
    voices._save(dict(running=None, failed={"upgrade:a": dict(n=5, until=0, died=False)}))
    before = voices._state_path().read_bytes()
    with monkeypatch.context() as m:
        read = Path.read_text

        def locked(self, *args, **kwargs):
            if self.name == "worker.json":
                raise PermissionError("locked")
            return read(self, *args, **kwargs)

        m.setattr(Path, "read_text", locked)
        voices._note_running("upgrade:b")
    assert voices._state_path().read_bytes() == before


def test_nonsense_in_the_notes(song):
    voices._state_path().parent.mkdir(parents=True)
    far, inf = time.time() + 5 * 365 * 86_400, float("inf")
    records = dict(
        far=dict(n=5000, until=far, died=True),
        inf=dict(n=1, until=inf, died=False, at=inf),
        nan=dict(n=-3, until=float("nan"), died=False),
        soon=dict(n=2, until=time.time() + 600, died=False),
    )
    text = json.dumps(dict(running={"a": 1}, server="x", failed=records))
    voices._state_path().write_text(text)
    state = voices._state()
    failed = state["failed"]
    assert state["running"] is None and state["server"] is None
    assert [failed[k]["until"] for k in ("far", "inf", "nan")] == [0, 0, 0] and failed["soon"]["until"] > 0
    assert failed["far"]["n"] == 30 and failed["nan"]["n"] == 0 and failed["inf"]["at"] == 0
    voices._strike(state, "far", died=True)  # no overflow
    endless = dict(n=float("inf"), until=0, died=False)
    voices._state_path().write_text(json.dumps(dict(running=None, failed=dict(a=endless))))
    assert voices._state() == voices._empty()


def test_a_second_worker_keeps_off(song, monkeypatch):
    log, _, _, names = library(song, monkeypatch, upgrades=[1])
    voices._save(dict(running=f"upgrade:{names[0]}", failed={}))  # the first worker's song
    with voices._only_worker() as mine:
        assert mine and voices._work(idle=True, one=False) == 0
    assert log == [] and voices._state()["running"] == f"upgrade:{names[0]}"
    assert not voices._state()["failed"]


# --- where Demucs is the one that is wrong ---


def sung(seconds, seed=0):
    g = np.random.default_rng(seed)
    n, hop = int(seconds * RATE), RATE // 5
    shape = np.repeat(g.choice([0, 0.3, 1, 1], n // hop + 1), hop)[:n]
    return np.stack([g.normal(0, 0.12, n) * shape] * 2).astype("float32")


def verdict(tmp_path, voice, old, mix):
    (tmp_path / "stems").mkdir(exist_ok=True)
    sf.write(tmp_path / "stems" / "vocals.flac", old.T, RATE, subtype="PCM_24")
    try:
        voices._check_voice(voice, mix, tmp_path)
    except voices.NeedsListen:
        return "listen"
    except voices.Hopeless:
        return "broken"
    return "fine"


@pytest.fixture(scope="module")
def parts():
    n = 60 * RATE
    music = np.stack([np.random.default_rng(5).normal(0, 0.2, n)] * 2).astype("float32")
    return sung(60), music


def bleed(music, level_db):
    return music * np.float32(10 ** (level_db / 20))


@pytest.mark.parametrize("level", [-24, -18])
def test_instrumental_with_bleed_passes(tmp_path, parts, level):
    voice, music = parts
    assert verdict(tmp_path, bleed(music, -60), bleed(music, level), music) == "fine"
    faint = sung(60, 9) * np.float32(0.001)  # what is left follows nothing, and there is nothing to follow
    assert verdict(tmp_path, faint, bleed(music, level), music) == "fine"
    # Digital silence is what a faulty card gives: never taken where Demucs hears something.
    assert verdict(tmp_path, voice * 0, bleed(music, level), music) == "listen"


@pytest.mark.parametrize("level", [-30, -20, -15])
def test_a_few_seconds_of_singing_with_bleed_passes(tmp_path, parts, level):
    voice, music = parts
    some = voice.copy()
    some[:, 8 * RATE :] = 0
    assert verdict(tmp_path, some, some + bleed(music, level), some + music) == "fine"


def test_a_sliver_at_the_end_is_not_judged(tmp_path, parts):
    voice = sung(61)[:, : 60 * RATE + 300]
    voice[:, -300:] = 0.1
    short = voice.copy()
    short[:, -300:] = 0
    assert verdict(tmp_path, short, voice, voice) == "fine"


def test_a_synth_demucs_called_a_voice_needs_a_listen(tmp_path, parts):
    voice, music = parts
    synth = np.zeros_like(voice)
    synth[:, 20 * RATE : 32 * RATE] = 0.09 * np.sin(2 * np.pi * 440 * np.arange(12 * RATE) / RATE)
    real = voice.copy()
    real[:, 20 * RATE : 32 * RATE] = 0
    assert verdict(tmp_path, real, real + synth, real + synth + music) == "listen"


def test_a_voice_that_went_missing_is_still_refused(tmp_path, parts):
    voice, music = parts
    old, mix = voice + bleed(music, -30), voice + music
    hole = voice.copy()
    hole[:, 20 * RATE : 40 * RATE] = 0
    assert verdict(tmp_path, hole, old, mix) == "listen"
    assert verdict(tmp_path, voice * 0.02, old, mix) == "listen"
    assert verdict(tmp_path, voice * 0, old, mix) == "broken"  # digital silence
    noise = np.random.default_rng(1).uniform(-0.2, 0.2, voice.shape).astype("float32")
    assert verdict(tmp_path, noise, old, mix) == "broken"
    # Not quieter than Demucs's: nothing can have been left out, however much the backing sounds like it.
    assert verdict(tmp_path, noise, voice, voice * 2) == "broken"


def test_a_doubtful_song_is_put_aside(song, monkeypatch):
    log, behaviour, _, names = library(song, monkeypatch, upgrades=[1, 2])
    behaviour["u1"] = raising(voices.NeedsListen("which one is right?"))
    assert voices._work(idle=True, one=False) == 0
    age(names[1])
    voices._work(idle=True, one=False)
    mark = voices._state()["listen"][names[1]]
    assert mark["why"] == "which one is right?" and mark["by"] == voices.CHECK_ID
    assert not voices._state()["failed"]
    log.clear()
    behaviour.clear()
    voices._work(idle=True, one=False)
    voices._work(idle=False, one=False)
    assert "u1" not in log  # no more card time for it
    monkeypatch.setattr(voices, "CHECK_ID", "a newer check")
    log.clear()
    voices._work(idle=True, one=False)
    assert "u1" in log


def age(tid, seconds=voices.LONGEST_SONG_REST + 1):
    """As if the first refusal had been that long ago and its rest were over."""
    state = voices._state()
    state["doubts"][tid]["at"] -= seconds
    state["failed"][f"upgrade:{tid}"]["until"] = 0
    voices._save(state)


# --- a lost voice is worse than a missed upgrade ---


@pytest.mark.parametrize("level", [-20, -12, -8, -5, -2])
def test_digital_silence_under_loud_bleed_is_refused(tmp_path, parts, level):
    voice, music = parts
    old = voice + bleed(music, level) * np.float32(voice.std() / music.std())
    assert verdict(tmp_path, voice * 0, old, voice + music) != "fine"


def test_a_wrong_quiet_voice_is_refused_under_loud_bleed(tmp_path, parts):
    voice, music = parts
    old = voice + bleed(music, -3) * np.float32(voice.std() / music.std())
    assert verdict(tmp_path, sung(60, 9) * np.float32(0.45), old, voice + music) == "listen"


def cut(audio, start, end, keep=0.0):
    audio = audio.copy()
    audio[:, int(start * RATE) : int(end * RATE)] *= np.float32(keep)
    return audio


@pytest.mark.parametrize("leak", [-20, -30, -40])
def test_a_faint_leak_is_not_music(tmp_path, parts, leak):
    voice, music = parts
    old = cut(voice, 20, 40, keep=1 - 10 ** (leak / 20))  # the rest of it is in Demucs's backing
    mix = voice + cut(music, 20, 40)
    assert verdict(tmp_path, cut(voice, 20, 40), old, mix) != "fine"
    assert verdict(tmp_path, voice * 0, voice * np.float32(1 - 10 ** (leak / 20)), voice) == "broken"


@pytest.mark.parametrize("start", [20, 22.5, 27])
def test_a_ten_second_hole_is_found_wherever_it_is(tmp_path, start):
    # In a long song one hole hardly moves the envelope or the level: only the windows see it.
    voice = sung(200)
    music = np.stack([np.random.default_rng(5).normal(0, 0.2, voice.shape[1])] * 2).astype("float32")
    assert verdict(tmp_path, cut(voice, start, start + 10), voice, voice + music) == "listen"


def test_a_saved_voice_is_never_written_over(song, monkeypatch):
    song.cached.parent.mkdir(parents=True)
    sf.write(song.cached, song.mix * 0, RATE, subtype="PCM_24")
    before = song.cached.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(stems, "_rename", lambda old, new: False)  # held open by something
        with pytest.raises(PermissionError):
            voices.upgrade(song.tid, song.path)
    assert song.cached.read_bytes() == before
    voices.upgrade(song.tid, song.path)
    assert (song.cached.parent / f"{song.tid}.earlier1.flac").read_bytes() == before
    np.testing.assert_allclose(sf.read(song.cached)[0], song.mix / 4, atol=5e-7)


def test_a_saved_voice_survives_a_refused_new_one(song, monkeypatch):
    song.cached.parent.mkdir(parents=True)
    sf.write(song.cached, song.mix * 0, RATE, subtype="PCM_24")
    before = song.cached.read_bytes()
    monkeypatch.setenv("ANSWER", "noise")
    with pytest.raises(voices.Hopeless):
        voices.upgrade(song.tid, song.path)
    assert song.cached.read_bytes() == before
    assert (song.cached.parent / f"{song.tid}.refused.flac").is_file()


def test_one_bad_answer_does_not_put_a_song_aside(song, monkeypatch):
    log, behaviour, _, names = library(song, monkeypatch, upgrades=[1])
    behaviour["u1"] = raising(voices.NeedsListen("?"))
    key = f"upgrade:{names[1]}"
    voices._work(idle=True, one=False)
    assert not voices._state()["listen"] and 86_000 < rest_of(names[1]) <= 86_400
    voices._work(idle=False, one=False)  # by hand, straight after: still not a day
    assert not voices._state()["listen"]
    age(names[1], 86_000)
    voices._work(idle=True, one=False)
    assert not voices._state()["listen"] and rest_of(names[1]) < 500
    age(names[1], 500)
    voices._work(idle=True, one=False)
    assert names[1] in voices._state()["listen"] and key not in voices._state()["failed"]
    assert names[1] not in voices._state()["doubts"]


def test_a_good_second_answer_clears_the_doubt(song, monkeypatch):
    log, behaviour, _, names = library(song, monkeypatch, upgrades=[1])
    behaviour["u1"] = raising(voices.NeedsListen("?"))
    voices._work(idle=True, one=False)
    behaviour.clear()
    age(names[1])
    voices._work(idle=True, one=False)
    assert not voices._state()["doubts"] and not voices._state()["listen"]


def test_a_refused_voice_can_be_accepted_by_hand(song, monkeypatch):
    monkeypatch.setenv("ANSWER", "noise")
    assert voices._work(idle=True, one=False) == 0
    refused = song.cached.parent / f"{song.tid}.refused.flac"
    kept = refused.read_bytes()
    state = voices._state()
    state["listen"][song.tid] = dict(by=voices.CHECK_ID, why="?", name="x")
    voices._save(state)
    monkeypatch.setattr(sys, "argv", ["v", "--accept", song.tid])
    assert voices._main() == 0
    assert song.cached.read_bytes() == kept and not refused.exists()
    state = voices._state()
    assert not state["listen"] and not state["failed"]
    monkeypatch.delenv("ANSWER")
    voices.SCRIPT.write_text("raise SystemExit('no card should be needed')")
    voices.upgrade(song.tid, song.path)
    assert voices.generation(song.tid) != song.base
    np.testing.assert_allclose(sf.read(voices.generation(song.tid) / "stems" / "vocals.flac")[0],
                               sf.read(song.cached)[0], atol=5e-7)  # fmt: skip


def test_accepting_covers_that_file_only(song, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["v", "--accept", song.tid])
    with pytest.raises(SystemExit):
        voices._main()  # nothing was refused
    song.cached.parent.mkdir(parents=True)
    sf.write(song.cached.with_name(f"{song.tid}.refused.flac"), song.mix * 0, RATE, subtype="PCM_24")
    assert voices.accept(song.tid) and voices._accepted(song.tid)
    sf.write(song.cached, song.mix / 8, RATE, subtype="PCM_24")
    assert not voices._accepted(song.tid)


def test_a_song_that_takes_the_pc_down_goes_last(song, monkeypatch):
    log, _, _, names = library(song, monkeypatch, upgrades=[1, 2, 3])
    voices._save(dict(voices._empty(), running=f"upgrade:{names[1]}", server=dead_process()))
    voices._work(idle=True, one=False)
    assert log == ["u2", "u3", "u1"]


def unwritable(monkeypatch):
    real = os.replace

    def held(old, new):
        if Path(new).name == "worker.json":
            raise PermissionError("read only")
        real(old, new)

    monkeypatch.setattr(os, "replace", held)
    monkeypatch.setattr(voices, "TRIES", 1)


def test_rests_are_kept_in_memory_when_they_cannot_be_written(song, monkeypatch):
    log, behaviour, _, names = library(song, monkeypatch, upgrades=[1, 2])
    behaviour["u1"] = raising(ValueError("bad"))
    voices._save(voices._empty())
    with monkeypatch.context() as m:
        unwritable(m)
        voices._work(idle=True, one=False)
        log.clear()
        voices._work(idle=True, one=False)
        assert log == [] and 590 < rest_of(names[1]) <= 600
    voices._update(lambda state: None)  # writable again: written out
    assert not voices._unsaved and voices._read_state()[0]["failed"]


def test_memory_passes_from_one_worker_to_the_next(song, monkeypatch):
    """Each pass is a new process, so the server has to hold what a worker could not write."""
    seen, spares = [], []

    def launch(command, **kwargs):
        spare = Path(command[command.index("--spare") + 1])
        spares.append(spare)
        seen.append(json.loads(spare.read_text()))
        with monkeypatch.context() as m:  # the worker's side
            m.setattr(voices, "_unsaved", {})
            m.setattr(voices, "_spare", spare)
            voices._read_spare(spare)
            voices._update(lambda s: voices._strike(s, f"upgrade:{len(seen)}", died=False))
        return SimpleNamespace(poll=lambda: 0, returncode=0, pid=0)

    unwritable(monkeypatch)
    monkeypatch.setattr(voices, "_job", lambda: nullcontext("job"))
    monkeypatch.setattr(voices.subprocess, "Popen", launch)
    monkeypatch.setattr(voices.sys, "platform", "win32")
    for _ in range(2):
        assert voices._supervise(lambda: True, threading.Event()) == 0
    assert seen[0] == {} and list(seen[1]["failed"]) == ["upgrade:1"]
    assert sorted(voices._state()["failed"]) == ["upgrade:1", "upgrade:2"]
    assert not spares[0].exists()


def test_a_worker_starts_with_what_the_last_could_not_write(song, monkeypatch, tmp_path):
    log, _, _, names = library(song, monkeypatch, upgrades=[1, 2])
    spare = tmp_path / "spare.json"
    rest = dict(n=1, until=time.time() + 600, died=False, at=time.time())
    spare.write_text(json.dumps(dict(failed={f"upgrade:{names[1]}": rest})))
    monkeypatch.setattr(sys, "argv", ["v", "--idle", "job-7", "--spare", str(spare)])
    monkeypatch.setattr(voices, "_join", lambda name: None)
    monkeypatch.setattr(sys, "addaudithook", lambda hook: None)
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS",
                "HF_HUB_OFFLINE"):  # fmt: skip
        monkeypatch.setenv(key, "1")
    assert voices._main() == 0
    assert log == ["u2"]


# --- damaged and rebuilt sets ---


def short(path):
    audio, rate = sf.read(path)
    sf.write(path, audio[: len(audio) // 2], rate)


def cut_off(path):
    """What a power cut leaves: the header still says how long it was."""
    path.write_bytes(path.read_bytes()[:-200])


@pytest.mark.parametrize("harm", [Path.unlink, short, cut_off])
def test_a_damaged_set_is_not_read_and_is_made_again(song, harm):
    save_voice(song)
    voices.upgrade(song.tid, song.path)
    newer = voices.generation(song.tid)
    first = json.loads((newer / "models.json").read_text())
    assert newer != song.base and not voices.pending()
    harm(newer / "stems" / "vocals.flac")
    assert voices.generation(song.tid) == song.base  # the whole Demucs set, not a mix of the two
    assert Path(stems.load_stems(song.tid).drums).parent == song.base / "stems"
    assert voices.pending() == [(song.tid, song.path)]
    voices.upgrade(song.tid, song.path)
    assert voices.generation(song.tid) == newer and not list(song.base.glob(".voices-v1*"))
    assert sf.info(newer / "stems" / "vocals.flac").frames == len(song.mix)
    again = json.loads((newer / "models.json").read_text())
    assert first["id"] != again["id"]  # every publication has its own


# --- a voice that is gone for a long stretch ---


def tone(seconds, level, pitch=220):
    wave = level * np.sin(2 * np.pi * pitch * np.arange(round(RATE * seconds)) / RATE)
    return np.stack([wave, wave]).astype("float32")


@pytest.mark.parametrize("start", [5, 5.04, 5.25, 5.47])
@pytest.mark.parametrize("keep", [0.0, 0.001])  # digital silence, and merely next to nothing
def test_a_hole_counts_wherever_it_starts(tmp_path, start, keep):
    old = cut(tone(20, 0.2), start, start + 10, keep=0.5)
    new = cut(old, start, start + 10, keep=keep)
    assert verdict(tmp_path, new, old, old + old * np.float32(10 ** (-30 / 20))) == "listen"


def test_silence_is_looked_for_before_a_song_is_called_instrumental(tmp_path):
    old = cut(tone(20, 0.02), 10, 20)  # ten seconds of voice alone, then loud music
    mix = old.copy()
    mix[:, 10 * RATE :] = tone(10, 0.6, 110)
    assert verdict(tmp_path, old * 0, old, mix) == "broken"


def test_a_silent_stretch_is_never_excused_as_music(tmp_path):
    old = cut(tone(20, 0.2), 5, 15, keep=0.5)
    mix = old + old * np.float32(10 ** (-2.9 / 20))  # loud enough to count as music
    assert verdict(tmp_path, cut(old, 5, 15), old, mix) == "listen"


def test_a_shorter_gap_passes(tmp_path):
    voice = sung(200)
    music = np.stack([np.random.default_rng(5).normal(0, 0.2, voice.shape[1])] * 2).astype("float32")
    assert verdict(tmp_path, cut(voice, 20, 28), voice, voice + music) == "fine"


# --- the worker and its supervisor ---


def supervised(monkeypatch, is_idle, stop, *, waits=0.0, job=None):
    """_supervise with a stand-in child that never ends. Returns what was started and waited for."""
    seen = SimpleNamespace(started=0, waited=0, command=None)

    def wait(timeout):
        seen.waited += 1
        time.sleep(waits)

    def launch(command, **kwargs):
        seen.started, seen.command = seen.started + 1, command
        return SimpleNamespace(poll=lambda: None, wait=wait, pid=0)

    monkeypatch.setattr(voices, "_job", job or (lambda: nullcontext("job")))
    monkeypatch.setattr(voices.subprocess, "Popen", launch)
    monkeypatch.setattr(voices.sys, "platform", "win32")
    assert voices._supervise(is_idle, stop) is None
    return seen


def test_music_that_starts_just_before_the_launch_is_seen(song, monkeypatch):
    playing = []

    @contextmanager
    def job():
        playing.append(True)
        yield "job"

    assert supervised(monkeypatch, lambda: not playing, threading.Event(), job=job).started == 0


@pytest.mark.parametrize("stopping", [True, False])
def test_stopping_does_not_wait_for_the_worker(song, monkeypatch, stopping):
    stop, playing = threading.Event(), threading.Event()
    seen = SimpleNamespace(n=0)

    def is_idle():
        seen.n += 1
        if seen.n > 1:  # after the launch
            stop.set() if stopping else playing.set()
        return not playing.is_set()

    made = supervised(monkeypatch, is_idle, stop)
    assert made.started == 1 and made.waited == (0 if stopping else 1)


def test_the_spare_file_stays_in_the_separator_folder(song, monkeypatch):
    calls = iter([True, True, False])
    made = supervised(monkeypatch, lambda: next(calls), threading.Event())
    spare = Path(made.command[made.command.index("--spare") + 1])
    assert spare.parent == voices._home()


def test_notes_stay_in_memory_if_the_spare_cannot_be_written(song, monkeypatch):
    voices._home().parent.mkdir(parents=True, exist_ok=True)
    voices._home().write_text("a file where the folder should be")
    monkeypatch.setattr(voices, "_unsaved", {"failed": {"a": dict(n=1, until=0, died=False, at=0)}})
    monkeypatch.setattr(voices, "_update", lambda change: None)
    calls = iter([True, True, False])
    made = supervised(monkeypatch, lambda: next(calls), threading.Event())
    assert made.started == 1 and "--spare" not in made.command
    assert list(voices._unsaved["failed"]) == ["a"]


# --- old files ---


def test_three_old_refused_voices_are_kept(song, monkeypatch):
    kept = []
    refused = voices._voice_file(song.tid, "refused.flac")
    work = song.base / "work"
    work.mkdir()
    (voices._home() / "voices").mkdir(parents=True)

    def fake(command, **kwargs):
        sf.write(work / "answer.flac", (song.mix * 0.01 * (len(kept) + 1)).astype("float32"), RATE)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(voices.subprocess, "run", fake)
    for _ in range(5):
        with pytest.raises(voices.Hopeless):
            voices._voice(song.tid, song.mix.T.copy(), work)
        kept.append(refused.read_bytes())
    old = [refused.with_name(f"{song.tid}.refused.old{n}.flac") for n in (1, 2, 3, 4)]
    assert [p.read_bytes() for p in old[:3]] == kept[3:0:-1] and not old[3].exists()


def test_the_tool_keeps_what_it_replaces(song, monkeypatch):
    spec = importlib.util.spec_from_file_location("split", REAL_SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setattr(tool, "load_model", lambda folder: None)
    monkeypatch.setattr(tool, "separate", lambda model, audio: audio / 4)
    monkeypatch.setattr(tool, "report", lambda *args, **kw: None)
    out = song.base / "out.flac"
    kept = []
    for n in range(5):
        sf.write(out, song.mix[: 100 + n], RATE)  # the wrong length, so it is made again
        kept.append(out.read_bytes())
        tool.run(dict(model_dir=str(song.base), songs=[dict(input=str(song.path), out=str(out))]))
    old = [out.with_name(f"out.old{n}.flac") for n in (1, 2, 3, 4)]
    assert [p.read_bytes() for p in old[:3]] == kept[:1:-1] and not old[3].exists()


def test_demucs_stems_are_read_under_their_lock(song, monkeypatch):
    held = []

    def check(voice, mix, quick):
        with open(quick / "stems.lock", "a+b") as file:
            free = stems._try_lock(file.fileno())
            if free:
                stems._unlock(file.fileno())
        held.append(not free)

    save_voice(song)
    monkeypatch.setattr(voices, "_check_voice", check)
    voices.upgrade(song.tid, song.path)
    assert held == [True]


@pytest.mark.parametrize(
    "number",
    ["MIN_LIKENESS", "MIN_WINDOW_DB", "QUIET_DB", "STILL_QUIET_DB", "MUSIC_LIKENESS", "BACKING_DB", "RUN",
     "LOUD", "DIGITAL", "CLEAR_DB", "FLOOR_DB", "QUIETER_DB", "LEVEL_RANGE_DB", "MODEL"],  # fmt: skip
)
def test_the_check_id_follows_the_numbers(monkeypatch, number):
    assert voices.CHECK_ID == voices._check_id()
    monkeypatch.setattr(voices, number, "changed")
    assert voices._check_id() != voices.CHECK_ID


# --- every way out of upgrade leaves the old set or a whole new one ---


def published(song):
    save_voice(song)
    voices.upgrade(song.tid, song.path)
    newer = song.base / voices.VERSION
    return newer, newer / "stems" / "vocals.flac"


@contextmanager
def held_open(path):
    """As another program can on Windows: nobody else may open the file."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]  # fmt: skip
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
    assert handle != wintypes.HANDLE(-1).value
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


def files(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def aside(song):
    return list(song.base.glob(".voices-v1.damaged-*"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing")
def test_a_held_file_is_not_damage(song, monkeypatch):
    newer, vocals = published(song)
    kept = files(newer)
    monkeypatch.setattr(voices, "_mix", raising(AssertionError("set about repairing a held set")))
    voices._checked.cache_clear()  # as a new process: it has not seen the set yet
    with held_open(vocals), pytest.raises(PermissionError, match="open"):
        voices.upgrade(song.tid, song.path)
    assert files(newer) == kept and not aside(song)


def test_a_set_that_is_whole_again_at_the_end_is_kept(song, monkeypatch):
    newer, vocals = published(song)
    kept = files(newer)
    good, stamp = vocals.read_bytes(), vocals.stat()
    vocals.write_bytes(good[:-200])
    measure = voices._measure

    def healed(tid, work):
        vocals.write_bytes(good)
        os.utime(vocals, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        measure(tid, work)

    monkeypatch.setattr(voices, "_measure", healed)
    voices.upgrade(song.tid, song.path)
    assert files(newer) == kept and not list(song.base.glob(".voices-v1*"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing")
def test_a_set_that_is_held_at_the_end_is_left_alone(song, monkeypatch):
    newer, vocals = published(song)
    vocals.write_bytes(vocals.read_bytes()[:-200])
    kept = files(newer)
    measure, holds = voices._measure, []

    def hold(tid, work):
        measure(tid, work)
        holds.append(held_open(newer / "stems" / "bass.flac"))
        holds[0].__enter__()

    monkeypatch.setattr(voices, "_measure", hold)
    try:
        with pytest.raises(PermissionError, match="open"):
            voices.upgrade(song.tid, song.path)
    finally:
        holds[0].__exit__(None, None, None)
    assert files(newer) == kept and not aside(song)


@pytest.mark.parametrize("how", ["refused", "raises"])
def test_the_old_folder_is_put_back_if_the_new_one_will_not_go_in(song, monkeypatch, how):
    newer, vocals = published(song)
    vocals.write_bytes(vocals.read_bytes()[:-200])
    kept = files(newer)
    rename = stems._rename

    def stuck(old, new):
        if old.name == ".voices-v1.tmp":
            if how == "raises":
                raise OSError("disk error")
            return False
        return rename(old, new)

    monkeypatch.setattr(stems, "_rename", stuck)
    with pytest.raises(OSError):
        voices.upgrade(song.tid, song.path)
    assert files(newer) == kept and not aside(song)


def test_a_whole_set_left_aside_by_a_death_is_put_back(song, monkeypatch):
    newer, _ = published(song)
    kept = files(newer)
    os.rename(newer, song.base / ".voices-v1.damaged-0")
    monkeypatch.setattr(voices, "_mix", raising(AssertionError("made it again")))
    voices.upgrade(song.tid, song.path)
    assert files(newer) == kept


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing")
def test_a_held_new_stem_does_not_throw_the_work_away(song, monkeypatch):
    save_voice(song)
    measure, holds = voices._measure, []
    work = song.base / ".voices-v1.tmp"

    def hold(tid, folder):
        measure(tid, folder)
        holds.append(held_open(folder / "stems" / "other.flac"))
        holds[0].__enter__()

    monkeypatch.setattr(voices, "_measure", hold)
    try:
        with pytest.raises(PermissionError, match="open"):
            voices.upgrade(song.tid, song.path)
    finally:
        holds[0].__exit__(None, None, None)
    assert (work / "models.json").exists() and not (song.base / voices.VERSION).exists()


def test_stems_damaged_after_they_were_written_are_not_published(song, monkeypatch):
    save_voice(song)
    measure = voices._measure

    def harm(tid, work):
        measure(tid, work)
        cut_off(work / "stems" / "vocals.flac")

    with monkeypatch.context() as m:
        m.setattr(voices, "_measure", harm)
        with pytest.raises(ValueError, match="damaged before"):
            voices.upgrade(song.tid, song.path)
    assert not (song.base / voices.VERSION).exists()
    voices.upgrade(song.tid, song.path)  # starts over
    newer = song.base / voices.VERSION
    assert voices.generation(song.tid) == newer and voices._whole(newer, newer / "models.json")


# --- pauses between words must not hide a hole ---


def rap(seconds=60, seed=3):
    """Words of 0.5 to 1 s with pauses of 0.2 to 0.4 s."""
    g = np.random.default_rng(seed)
    shape, at = np.zeros(seconds * RATE, dtype="float32"), 0
    while at < len(shape):
        word, pause = (int(g.uniform(*span) * RATE) for span in ((0.5, 1.0), (0.2, 0.4)))
        shape[at : at + word] = 1
        at += word + pause
    return np.stack([g.normal(0, 0.12, len(shape)).astype("float32") * shape] * 2)


@pytest.fixture(scope="module")
def rapped():
    voice = rap(240)  # long, so one hole hardly moves the envelope or the level
    music = np.stack([np.random.default_rng(5).normal(0, 0.2, voice.shape[1])] * 2).astype("float32")
    return voice, voice + music


@pytest.mark.parametrize("hiss", [-90, -70, -60])
@pytest.mark.parametrize("seconds", [12, 20, 30])
def test_a_hole_filled_with_hiss_is_found_in_a_rap(tmp_path, rapped, seconds, hiss):
    voice, mix = rapped
    holed = voice.copy()
    noise = np.random.default_rng(8).normal(0, 10 ** (hiss / 20), (2, seconds * RATE))
    holed[:, 20 * RATE : (20 + seconds) * RATE] = noise
    assert verdict(tmp_path, voice, voice, mix) == "fine"
    assert verdict(tmp_path, holed, voice, mix) == "listen"


def test_silence_with_a_click_every_few_seconds_is_found(tmp_path, rapped):
    voice, mix = rapped
    holed = cut(voice, 15, 45)
    for at in (15, 24, 33, 42):  # 1 ms, enough to end a run
        holed[:, at * RATE : at * RATE + 44] = 0.8
    assert verdict(tmp_path, holed, voice, mix) == "listen"


# --- folders a repair moved aside ---


@pytest.mark.parametrize("state", ["whole", "damaged", "gone"])
def test_folders_left_aside_are_deleted_once_the_set_is_whole(song, state):
    newer, vocals = published(song)
    left = song.base / ".voices-v1.damaged-0"
    shutil.copytree(newer, left)
    cut_off(left / "stems" / "vocals.flac")
    if state == "damaged":
        cut_off(vocals)
    elif state == "gone":
        shutil.rmtree(newer)
    voices.upgrade(song.tid, song.path)
    assert not aside(song) and voices.generation(song.tid) == newer
