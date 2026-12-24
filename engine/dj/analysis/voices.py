"""Offline voice upgrades. The server only supervises the worker in run_when_idle.

A generation is a directory with the same layout as the original track cache.
The first rename to voices-v1 makes the entire new generation visible. No name
already used by a reader ever changes its contents.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from dj.config import REPO_DIR, Config, load_config
from dj.files import iter_audio_files, os_path
from dj.files import track_id as identify

if TYPE_CHECKING:
    import numpy as np

    from dj.contracts import Stems

SCRIPT = REPO_DIR / "tools" / "separator" / "split.py"
VERSION = "voices-v1"
MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
RATE = 44_100
POLL = 0.15
REST, LONGEST_REST = 60.0, 3600.0  # between passes; doubles while the worker itself keeps failing
SONG_REST, LONGEST_SONG_REST = 600.0, 86_400.0  # a failed song's own rest; doubles each time
TRIES = 5  # at worker.json, which a virus scanner can hold for a moment
NO_CARD = 3  # exit code: the card or the separator is no good, so no song would get further
# A new voice against the Demucs one. All 32 real songs measured: -0.2 to +1.1 dB, envelopes 0.94 or more
# alike, no loud 10 s under -3.3 dB. Noise, another voice, the backing or the whole song: 0.66 or less.
LEVEL_RANGE_DB = (-6.0, 4.0)
MIN_LIKENESS = 0.8
MIN_WINDOW_DB = -12.0
QUIET_DB, STILL_QUIET_DB = -26.0, -20.0  # a voice this far under the song counts as none
# What Demucs has and the new voice hasn't may be Demucs's mistake: music it took for singing. Then it looks
# like the rest of the music. A real voice dropped from any of the 32 songs matched 0.22 at most. The music
# must also be about as loud there as what is missing: a faint leak of a voice matches it too.
MUSIC_LIKENESS = 0.5
BACKING_DB = -3.0
# A voice that is gone for this long at a stretch, where Demucs hears one, has been lost. In tenths of a
# second, so that a 10 s hole counts wherever it starts.
RUN = 95
LOUD = 0.25  # of the Demucs voice's average power: quieter than that, a gap says nothing
DIGITAL = 1e-6  # no sample louder than this: digital silence, which only a fault gives where a voice is
CLEAR_DB = -10.0  # Demucs's voice is this much of what plays or more: no doubt that it hears one there
FLOOR_DB = -100.0  # a tenth of a second this faint is silent, whatever Demucs has there
QUIETER_DB = -1.0  # only a voice this much under Demucs's can have left music out (real ones: -0.2 at least)


def _check_id() -> str:
    """A song put aside is looked at again when this changes: with the model, any of the numbers, or the
    rule number, which goes up when the check works differently with the same numbers."""
    rule = 6
    numbers = (rule, LEVEL_RANGE_DB, MIN_LIKENESS, MIN_WINDOW_DB, QUIET_DB, STILL_QUIET_DB, MUSIC_LIKENESS,
               BACKING_DB, RUN, LOUD, DIGITAL, CLEAR_DB, FLOOR_DB, QUIETER_DB)  # fmt: skip
    return f"{MODEL} check-{hashlib.sha256(repr(numbers).encode()).hexdigest()[:8]}"


CHECK_ID = _check_id()
log = logging.getLogger(__name__)
_pinned: ContextVar[dict[str, tuple[Path, str]] | None] = ContextVar("stem_generations", default=None)
_card_from = 0.0  # time.monotonic() before which the worker leaves the card alone
_working: str | None = None  # the song this worker is on
_owner: str | None = None  # the supervisor's name for this worker
_server: int | None = None  # the process that started it
_unsaved: dict[str, Any] = {}  # what worker.json wouldn't take, kept here instead
_spare: Path | None = None  # how a worker hands _unsaved back to the process that started it


class CardError(RuntimeError):
    """No card, too little memory or a broken install: every song would fail the same way."""


class Hopeless(ValueError):
    """This song would fail the same way again, so don't try it soon."""


class NeedsListen(Hopeless):
    """Demucs and the new voice disagree and neither is clearly wrong. A person has to hear it."""


def _home() -> Path:
    return load_config().data_dir / "separator"


def _python() -> Path:
    config = load_config()
    return config.separator_python or _home() / "venv-dml" / "Scripts" / "python.exe"


def available() -> bool:
    """Installation probe only. Don't load torch, touch the card or hash a model in the server."""
    return os.path.isfile(os_path(_python())) and SCRIPT.is_file()


@lru_cache(maxsize=256)
def _checked(folder: str, stamps: tuple[tuple[int, int], ...]) -> str:
    """The set's publication id, if every stem is all there. Only headers and sizes are read, and only when
    a file has changed. Raises otherwise, and a failure isn't remembered: a scanner may hold a file."""
    import soundfile as sf

    from dj.analysis.stems import NAMES

    root = Path(folder)
    record = json.loads((root / "models.json").read_text(encoding="utf-8"))
    for name, (size, _) in zip(NAMES, stamps[1:], strict=True):
        found = sf.info(os_path(root / "stems" / f"{name}.flac"))
        if (found.frames, found.channels, found.samplerate) != (record["frames"], 2, RATE):
            raise ValueError(f"The {name} stem in {folder} is damaged")
        if size != record["sizes"][name]:  # a cut-off file still says how long it was
            raise ValueError(f"The {name} stem in {folder} has changed size")
    return str(record["id"])


def _set_id(folder: Path) -> str | None:
    """None if there is no whole set in this folder."""
    from dj.analysis.stems import NAMES

    try:
        files = ("models.json", *(f"stems/{name}.flac" for name in NAMES))
        found = [os.stat(os_path(folder / file)) for file in files]
        return _checked(str(folder), tuple((x.st_size, x.st_mtime_ns) for x in found))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return None


def resolve(base: Path) -> tuple[Path, str]:
    """(folder to read, publication id) for a song's cache folder. A damaged new set counts as none."""
    if held := (_pinned.get() or {}).get(base.name):
        return held
    newer = base / VERSION
    made = _set_id(newer)
    return (base, "") if made is None else (newer, made)


def generation(tid: str, config: Config | None = None) -> Path:
    """Root for stems/, lyrics.json and transcript.json. Resolve once per operation."""
    return resolve((config or load_config()).track_cache(tid))[0]


@contextmanager
def pin(*tids: str, config: Config | None = None) -> Iterator[None]:
    """Keep all lookups for a plan and its render on the same generations, even across a publish. Readers
    further down get the same folders, also those that would have looked somewhere else by themselves."""
    config = config or load_config()
    selected = {t: resolve(config.track_cache(t)) for t in tids}
    token = _pinned.set({**(_pinned.get() or {}), **selected})
    try:
        yield
    finally:
        _pinned.reset(token)


def _ready(folder: Path) -> bool:
    from dj.analysis.stems import NAMES

    return all(os.path.isfile(os_path(folder / "stems" / f"{name}.flac")) for name in NAMES)


def _songs(config: Config) -> Iterator[tuple[str, Path]]:
    if config.db_path.is_file():
        with closing(sqlite3.connect(os_path(config.db_path), timeout=2)) as db:
            for tid, path in db.execute("SELECT id, path FROM tracks ORDER BY id"):
                yield tid, Path(path)
    elif config.library:
        # Standalone batch before the first database scan.
        for path in iter_audio_files(config.library):
            try:
                yield identify(path), path
            except OSError as error:
                log.warning("Skipping %s: %s", path, error)


def _queues() -> tuple[list[tuple[str, Path]], list[tuple[str, Path]]]:
    if not available():
        return [], []
    config = load_config()
    quick: dict[str, Path] = {}
    todo: dict[str, Path] = {}
    for tid, path in _songs(config):
        if not re.fullmatch("[0-9a-f]{16}", tid):
            continue
        base = config.track_cache(tid)
        if generation(tid, config) == base and os.path.isfile(os_path(path)):
            queue = todo if _ready(base) else quick
            queue.setdefault(tid, path)
    return list(quick.items()), list(todo.items())


def pending() -> list[tuple[str, Path]]:
    """Only songs which can already play with their quick split. Called in the worker."""
    return _queues()[1]


def _quick(tid: str, path: Path) -> None:
    """Give new songs a playable split before spending time on upgrades."""
    from dj.analysis import stems

    if identify(path) != tid:
        raise ValueError("Song changed since scan")
    stems.separate(path, tid)
    stems._mark_ready(tid)
    stems.stem_levels(tid)
    stems.pitch_classes(tid)


def _mix(path: Path) -> np.ndarray:
    import numpy as np

    from dj.analysis.decode import read_audio

    audio, rate = read_audio(path)
    if audio.shape[1] != 2:
        audio = np.repeat(audio.mean(axis=1, keepdims=True), 2, axis=1)
    if rate != RATE:
        import librosa

        audio = librosa.resample(audio.T, orig_sr=rate, target_sr=RATE).T
    if not np.isfinite(audio).all():
        raise ValueError("Non-finite input")
    return np.ascontiguousarray(audio.T, dtype=np.float32)


def _read(path: Path, frames: int) -> np.ndarray:
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(os_path(path)) as file:
        audio = file.read(dtype="float32", always_2d=True)
        if file.samplerate != RATE or audio.shape != (frames, 2) or not np.isfinite(audio).all():
            raise ValueError(f"Expected {frames} finite stereo frames at {RATE} Hz from {path}")
        if file.format != "FLAC":
            raise ValueError(f"Expected FLAC from {path}")
    return audio.T


def _flags() -> int:
    if sys.platform == "win32":
        return subprocess.IDLE_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
    return 0


def _check_voice(voice: np.ndarray, mix: np.ndarray, quick: Path) -> None:
    """Refuse a voice that is silent or unrelated to what Demucs heard: the stems would still add up.

    Hopeless: clearly broken. NeedsListen: it may as well be Demucs that is wrong.
    """
    import numpy as np
    import soundfile as sf

    old = sf.read(os_path(quick / "stems" / "vocals.flac"), dtype="float32", always_2d=True)[0].T
    if abs(old.shape[1] - voice.shape[1]) > RATE:
        raise Hopeless("The quick split isn't the same length as the song")
    frames = min(old.shape[1], voice.shape[1])
    voice, old, mix = voice[:, :frames], old[:, :frames], mix[:, :frames]

    def power(audio: np.ndarray) -> float:
        return float(np.mean(np.square(audio, dtype=np.float64)))

    def db(a: float, b: float) -> float:
        return float(10 * np.log10(max(a, 1e-20) / max(b, 1e-20)))

    def music(at: int, end: int) -> bool:
        """Did what the new voice leaves out go into the backing as more of the same music?"""
        missing = (old[:, at:end] - voice[:, at:end]).astype(np.float64)
        backing = (mix[:, at:end] - old[:, at:end]).astype(np.float64)
        gone, there = np.vdot(missing, missing), np.vdot(backing, backing)
        if there < gone * 10 ** (BACKING_DB / 10):
            return False
        return bool(np.vdot(missing, backing) >= MUSIC_LIKENESS * max(np.sqrt(gone * there), 1e-20))

    # A card fault can blank part of a song, or all of it, without moving the figures below much. So first:
    # is the voice gone for a long stretch where Demucs hears one? Looked at in tenths of a second.
    hop = RATE // 10
    hops = frames // hop

    def energy(audio: np.ndarray) -> np.ndarray:
        whole = audio[:, : hops * hop]
        return np.square(whole, dtype=np.float64).reshape(2, hops, hop).sum(axis=(0, 2))

    heard, left, played = energy(old), energy(voice), energy(mix)
    peaks = np.abs(voice[:, : hops * hop]).reshape(2, hops, hop).max(axis=(0, 2))
    size = min(RUN, hops)
    faintest = 2 * hop * 10 ** (FLOOR_DB / 10)
    average = power(old)

    def runs(gone: np.ndarray) -> list[tuple[int, int]]:
        edges = np.flatnonzero(np.diff(np.concatenate(([0], gone.astype(np.int8), [0]))))
        return [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True) if b - a >= size]

    def sums(values: np.ndarray, at: int, end: int, length: int) -> np.ndarray:
        total = np.concatenate(([0.0], np.cumsum(values[at:end])))
        return total[length:] - total[:-length]

    def hears(at: int, end: int, part_db: float) -> bool:
        """Is there a second in here where the Demucs voice is this much of what plays?"""
        length = min(10, end - at)
        there = sums(heard, at, end, length)
        return bool(np.any((there >= sums(played, at, end, length) * 10 ** (part_db / 10))
                           & (there > length * faintest)))  # fmt: skip

    silence = float(np.abs(voice).max()) < DIGITAL
    for at, end in runs(peaks < DIGITAL):  # never accepted
        if hears(at, end, CLEAR_DB):
            why = f"The new voice is digital silence {at / 10:.0f} s in, where Demucs hears a voice"
            raise (Hopeless if silence and not music(0, frames) else NeedsListen)(why)
    for first, last in runs(left <= np.maximum(heard * 10 ** (MIN_WINDOW_DB / 10), faintest)):
        if not hears(first, last, QUIET_DB):
            continue
        for at in (*range(first, last - size, 5), last - size):
            loud = heard[at : at + size].sum() / (2 * hop * size) >= LOUD * average
            if loud and not music(at * hop, (at + size) * hop):
                raise NeedsListen(f"The new voice drops out {at / 10:.0f} s in")

    # Each pause between words breaks a run, if the fault left anything at all behind. So also in total.
    if size:
        there, got = sums(heard, 0, hops, size), sums(left, 0, hops, size)
        loud = there >= LOUD * average * 2 * hop * size
        under = got <= np.maximum(there * 10 ** (MIN_WINDOW_DB / 10), faintest * size)
        for at in map(int, np.flatnonzero(loud & under)):
            if hears(at, at + size, QUIET_DB) and not music(at * hop, (at + size) * hop):
                raise NeedsListen(f"The new voice drops out {at / 10:.0f} s in")

    song = max(power(mix), 1e-10)
    if silence and db(average, song) >= QUIET_DB:  # all of it: never accepted, however faint Demucs's is
        why = "The new voice is digital silence where Demucs hears a voice"
        raise (NeedsListen if music(0, frames) else Hopeless)(why)
    if db(average, song) < QUIET_DB:  # an instrumental: nothing to compare with
        if db(power(voice), song) > STILL_QUIET_DB:
            raise NeedsListen("The new voice is loud in a song where Demucs hears none")
        return

    level = db(power(voice), average)
    dropped = level < QUIETER_DB and music(0, frames)

    def envelope(audio: np.ndarray) -> np.ndarray:
        hop = RATE // 10
        whole = audio[:, : frames // hop * hop].astype(np.float64)
        return np.sqrt(np.square(whole).reshape(2, -1, hop).mean(axis=(0, 2)))

    a, b = envelope(voice), envelope(old)
    if dropped:  # the two still have to agree wherever nothing was left out
        kept = np.ones(len(b), dtype=bool)
        for i in np.flatnonzero(a < b * 10 ** (MIN_WINDOW_DB / 20)):
            kept[i] = not music(i * hop, (i + 1) * hop)
        a, b = a[kept], b[kept]
    if len(b) > 1 and b.std() > 1e-3 * b.mean():
        alike = float(np.corrcoef(a, b)[0, 1]) if a.std() > 1e-3 * a.mean() else 0.0
        if not alike >= MIN_LIKENESS:
            why = f"The new voice doesn't follow the Demucs voice ({alike:.2f})"
            raise (Hopeless if level >= QUIETER_DB else NeedsListen)(why)
    if level > LEVEL_RANGE_DB[1] or (level < LEVEL_RANGE_DB[0] and not dropped):
        raise NeedsListen(f"The new voice is {level:+.1f} dB from the Demucs voice")

def _card_trouble(output: str) -> bool:
    """Did the separator say it can't work at all, not just on this song?"""
    for line in reversed(output.splitlines()):
        try:
            event = json.loads(line)
            if event["step"] == "error":
                return event.get("kind") in ("setup", "card", "memory")
        except (ValueError, KeyError, TypeError):
            continue
    return False


def _voice_file(tid: str, kind: str = "flac") -> Path:
    return _home() / "voices" / f"{tid}.{kind}"


def _keep_aside(path: Path, tid: str) -> None:
    """Move a saved voice out of the way of a new one. Saved voices are never written over."""
    if not os.path.isfile(os_path(path)):
        return
    number = 1
    while os.path.exists(os_path(aside := _voice_file(tid, f"earlier{number}.flac"))):
        number += 1
    _move(path, aside)


def _rotate(path: Path) -> None:
    """Move a file that is about to be replaced to <name>.old1. Three old ones are kept."""
    old = [path.with_name(f"{path.stem}.old{n}{path.suffix}") for n in (1, 2, 3)]
    for newer, older in ((old[1], old[2]), (old[0], old[1]), (path, old[0])):
        if os.path.isfile(os_path(newer)):
            os.replace(os_path(newer), os_path(older))


def _move(old: Path, new: Path) -> None:
    from dj.analysis import stems

    if not stems._rename(old, new):  # held open: better to fail than to write over it
        raise PermissionError(f"Couldn't move {old.name}: something has it open")


def _digest(path: Path) -> str:
    with open(os_path(path), "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _accepted(tid: str) -> bool:
    """Was this very file accepted by hand?"""
    try:
        return _voice_file(tid, "accepted").read_text() == _digest(_voice_file(tid))
    except (OSError, ValueError):
        return False


def accept(tid: str) -> bool:
    """Use the refused voice of a song after all: someone has listened to it. False if there is none."""
    from dj.analysis import stems

    refused, cached = _voice_file(tid, "refused.flac"), _voice_file(tid)
    if not os.path.isfile(os_path(refused)):  # before the lock, which would make a folder for a typo
        return False
    with stems.song_lock(tid, "voices"):
        _voice_file(tid, "accepted").write_text(_digest(refused))
        _keep_aside(cached, tid)
        _move(refused, cached)

    def forget(state: dict[str, Any]) -> None:
        state["listen"].pop(tid, None)
        state["doubts"].pop(tid, None)
        state["failed"].pop(f"upgrade:{tid}", None)

    _update(forget)
    return True


def _check_against_demucs(tid: str, voice: np.ndarray, mix: np.ndarray, base: Path) -> None:
    from dj.analysis import stems

    with stems.song_lock(tid, "stems"):  # a new Demucs split renames the folder that is being read
        _check_voice(voice, mix, base)


def _voice(tid: str, mix: np.ndarray, work: Path) -> np.ndarray:
    import soundfile as sf

    cached = _voice_file(tid)
    if os.path.isfile(os_path(cached)):
        try:
            saved = _read(cached, mix.shape[1])
            if not _accepted(tid):
                _check_against_demucs(tid, saved, mix, work.parent)
            return saved
        except (ValueError, RuntimeError) as error:  # damaged or wrong: make another, and keep this one
            log.warning("Making the voice of %s again: %s", tid, error)
    if _card_from > time.monotonic():
        _note_running(None)  # waiting is not work: closing the app now is nobody's fault
        while (left := _card_from - time.monotonic()) > 0:
            time.sleep(min(left, 1.0))
        _note_running(_working)

    source, job = work / "input.wav", work / "job.json"
    # A successful exit alone is insufficient. Validate the answer before caching it.
    answer = work / "answer.flac"
    answer.unlink(missing_ok=True)
    try:
        sf.write(os_path(source), mix.T, RATE, subtype="FLOAT")
        song = {"input": os_path(source), "out": os_path(answer)}
        spec = {"model_dir": os_path(_home() / "models-dml"), "songs": [song]}
        job.write_text(json.dumps(spec), encoding="utf-8")
        result = subprocess.run(
            [os_path(_python()), os_path(SCRIPT), os_path(job)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=dict(os.environ, PYTHONUTF8="1", PYTHONPATH="", HF_HUB_OFFLINE="1"), creationflags=_flags(),
            timeout=900 + 10 * mix.shape[1] / RATE,  # a hung driver must not hold the queue for ever
        )
        if result.returncode:
            kind = CardError if _card_trouble(result.stdout) else RuntimeError
            raise kind(f"Separator exited {result.returncode}: {result.stdout[-800:]} "
                               f"{result.stderr[-400:]}")
        voice = _read(answer, mix.shape[1])
        os.makedirs(os_path(cached.parent), exist_ok=True)
        try:
            _check_against_demucs(tid, voice, mix, work.parent)
        except Hopeless:  # keep it, to be listened to and perhaps accepted
            try:
                _rotate(_voice_file(tid, "refused.flac"))
                os.replace(os_path(answer), os_path(_voice_file(tid, "refused.flac")))
            except OSError as error:
                log.warning("Couldn't keep the refused voice of %s: %s", tid, error)
            raise
        _keep_aside(cached, tid)
        os.replace(os_path(answer), os_path(cached))
        return voice
    finally:
        for path in (source, job, answer, *work.glob("answer.flac.*.part")):
            path.unlink(missing_ok=True)


def _parts(mix: np.ndarray, voice: np.ndarray) -> dict[str, np.ndarray]:
    import numpy as np

    from dj.analysis import stems

    residual = mix - voice
    split = stems._split(np.ascontiguousarray(residual))
    for name in stems.NAMES:
        if split[name].shape != mix.shape or not np.isfinite(split[name]).all():
            raise ValueError(f"Invalid Demucs output for {name}")
    # Demucs isn't mixture-consistent. Adding its voice AND its reconstruction error
    # to other simplifies to residual - drums - bass. Keep the BS voice unchanged
    # wherever possible. Spill peaks that won't fit in one PCM channel into the next.
    peak = 1 - 2**-23
    drums = np.clip(split["drums"], -1, peak)
    bass = np.clip(split["bass"], -1, peak)
    other = np.clip(residual - drums - bass, -1, peak)
    bass = np.clip(residual - drums - other, -1, peak)
    drums = np.clip(residual - bass - other, -1, peak)
    # Preserve even the low bits of the cached FLAC unless the three backing
    # channels have exhausted their combined headroom.
    vocals = np.clip(mix - np.clip(residual, -3, 3 * peak), -1, peak)
    vocals = np.where((residual >= -3) & (residual <= 3 * peak), voice, vocals)
    return dict(drums=drums, bass=bass, other=other, vocals=vocals)


def _write_split(folder: Path, mix: np.ndarray, voice: np.ndarray) -> float:
    import numpy as np
    import soundfile as sf

    folder.mkdir(exist_ok=True)
    total = np.zeros_like(mix, dtype=np.float64)
    for name, data in _parts(mix, voice).items():
        target = folder / f"{name}.flac"
        sf.write(os_path(target), data.T, RATE, subtype="PCM_24")
        total += _read(target, mix.shape[1])
    total -= mix
    error = float(np.mean(total**2))
    power = float(np.mean(np.square(mix, dtype=np.float64)))
    db = 10 * np.log10(max(error / max(power, 1e-30), 1e-30))
    if not np.isfinite(db) or db > -50:
        raise Hopeless(f"Stem reconstruction failed: {db:.1f} dB")
    return float(db)


def _measure(tid: str, work: Path) -> None:
    from dj.analysis import cache, lyrics, stems

    # These APIs take a cache key, so use a private subdirectory as a temporary key.
    # Only Lyrics serializes that key. Restore the real id before publication.
    key = str(work.relative_to(load_config().cache_dir))
    stems.stem_levels(key)
    stems.pitch_classes(key)
    done = cache.read_model(work / "lyrics.json", lyrics.Lyrics)
    if done and done.track_id == tid and done.version == lyrics.LYRICS_VERSION:
        return
    found = lyrics.transcribe(key, threads=stems.THREADS)
    cache.write_model(work / "lyrics.json", found.model_copy(update={"track_id": tid}))


def _paths(tid: str, root: Path) -> Stems:
    from dj.analysis.stems import NAMES
    from dj.contracts import Stems

    return Stems(track_id=tid, **{name: str(root / "stems" / f"{name}.flac") for name in NAMES})


def _whole(work: Path, marker: Path) -> bool:
    """Are the four stems the marker speaks of all there, start to end?"""
    from dj.analysis.stems import NAMES

    try:
        frames = json.loads(marker.read_text(encoding="utf-8"))["frames"]
        for name in NAMES:
            _read(work / "stems" / f"{name}.flac", frames)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        if _held(work):
            raise PermissionError(f"Something has a file of {work} open; keeping it") from error
        return False
    return True


def _held(folder: Path) -> bool:
    """Is one of a set's files open in a way that keeps us out? Then nobody can say it is damaged."""
    from dj.analysis.stems import NAMES

    for file in ("models.json", *(f"stems/{name}.flac" for name in NAMES)):
        try:
            with open(os_path(folder / file), "rb") as opened:
                opened.read(1)
        except FileNotFoundError:
            continue
        except OSError:
            return True
    return False


def _replaceable(final: Path) -> bool:
    """False if a whole set is there. Raises if that can't be told now."""
    if _set_id(final) is not None:
        return False
    if _held(final):
        raise PermissionError(f"Something has a file of {final} open; leaving it as it is")
    return True


def _leftovers(base: Path) -> list[Path]:
    """Folders a repair moved aside and didn't live to delete."""
    return list(base.glob(f".{VERSION}.damaged-*"))


def _sweep(base: Path, final: Path) -> None:
    """With a whole set in place, nothing moved aside is wanted again. Call under the voices lock."""
    if _set_id(final) is not None:
        for aside in _leftovers(base):
            shutil.rmtree(os_path(aside), ignore_errors=True)


def _put_back(base: Path, final: Path) -> None:
    """A death between the two renames of a repair leaves the old folder aside. A whole one goes back."""
    from dj.analysis import stems

    for aside in _leftovers(base):
        if not os.path.isdir(os_path(final)) and _set_id(aside) is not None:
            stems._rename(aside, final)
    _sweep(base, final)


def _publish(work: Path, final: Path) -> None:
    """Swap the finished folder in. If it won't go, whatever was there before is there afterwards."""
    from dj.analysis import stems

    aside = final.with_name(f".{VERSION}.damaged-{uuid4().hex}")
    if os.path.isdir(os_path(final)):
        _move(final, aside)
    published = False
    try:
        published = stems._rename(work, final)  # a virus scanner can hold a new file for a moment
        if not published:
            raise PermissionError(f"Couldn't put the new stems in place in {final.parent}")
    finally:
        if not published and os.path.isdir(os_path(aside)) and not stems._rename(aside, final):
            log.warning("Couldn't put %s back; it is at %s", final, aside)
    _sweep(final.parent, final)


def _stamp(work: Path, marker: Path) -> None:
    """A new id for every publication, so nothing kept from an earlier one is taken for this one."""
    from dj.analysis.stems import NAMES

    record = json.loads(marker.read_text(encoding="utf-8"))
    sizes = {name: os.path.getsize(os_path(work / "stems" / f"{name}.flac")) for name in NAMES}
    temp = marker.with_suffix(".tmp")
    temp.write_text(json.dumps(dict(record, id=uuid4().hex, sizes=sizes)), encoding="utf-8")
    os.replace(os_path(temp), os_path(marker))


def upgrade(track_id: str, path: Path) -> Stems:
    """Blocking offline API. Use run_when_idle in the server. Errors leave the old generation intact."""
    from dj.analysis import stems

    tid = track_id
    if not re.fullmatch("[0-9a-f]{16}", tid):
        raise ValueError("Invalid track id")
    base = load_config().track_cache(tid)
    final = base / VERSION
    if _set_id(final) is not None and not _leftovers(base):
        return _paths(tid, final)
    if not available() or not _ready(base):
        return stems.load_stems(tid)
    with stems.song_lock(tid, "voices"):
        _put_back(base, final)
        if not _replaceable(final):
            return _paths(tid, final)
        if identify(path) != tid:
            raise ValueError("Song changed since scan")
        work = base / f".{VERSION}.tmp"
        marker = work / "models.json"
        if marker.exists() and not _whole(work, marker):
            marker.unlink()  # a power cut can leave short files: start this song over
        if not marker.exists() and work.exists():
            shutil.rmtree(os_path(work))  # nothing from an earlier try may end up in the new set
        os.makedirs(os_path(work), exist_ok=True)
        # This checkpoint follows readback of all four FLACs. Before it exists,
        # no measurement can have started. After it exists, never change these stems.
        if not marker.exists():
            mix = _mix(path)
            voice = _voice(tid, mix, work)
            db = _write_split(work / "stems", mix, voice)
            record = dict(version=1, track_id=tid, vocals=MODEL, backing=stems.MODEL,
                          sample_rate=RATE, frames=mix.shape[1], error_db=db)
            temp = marker.with_suffix(".tmp")
            temp.write_text(json.dumps(record), encoding="utf-8")
            os.replace(os_path(temp), os_path(marker))
            del mix, voice
        for left in work.glob("*.part"):  # from a separator that was stopped while writing
            left.unlink()
        _measure(tid, work)
        if identify(path) != tid:
            raise ValueError("Song changed during upgrade")
        with stems.song_lock(tid, "stems"), stems.song_lock(tid, "lyrics"):
            _stamp(work, marker)
            if not _whole(work, marker):  # every sample of every stem, after all that was done with them
                marker.unlink()
                raise ValueError(f"The new stems of {tid} were damaged before they could be published")
            if _replaceable(final):  # looked at again: it may only have been held when we started
                _publish(work, final)
            else:
                shutil.rmtree(os_path(work), ignore_errors=True)
    return _paths(tid, final)


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Limits(ctypes.Structure):
        """JOBOBJECT_EXTENDED_LIMIT_INFORMATION from winnt.h."""

        _fields_ = [
            ("time_limits", ctypes.c_int64 * 2),
            ("flags", wintypes.DWORD),
            ("working_sets", ctypes.c_size_t * 2),
            ("active_processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
            ("io_counters", ctypes.c_uint64 * 6),
            ("memory_limits", ctypes.c_size_t * 4),
        ]

    def _kernel() -> ctypes.WinDLL:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = kernel.OpenJobObjectW.restype = wintypes.HANDLE
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        return kernel

    @contextmanager
    def _job() -> Iterator[str]:
        """The supervisor alone keeps the job alive. Closing it kills even a busy GPU grandchild."""
        kernel = _kernel()
        name = f"ai-dj-{uuid4().hex}"
        handle = wintypes.HANDLE(kernel.CreateJobObjectW(None, name))
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            info = _Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                raise ctypes.WinError(ctypes.get_last_error())
            yield name
        finally:
            kernel.CloseHandle(handle)

    def _join(name: str) -> None:
        # Join from the interpreter, not its venv launcher (a different Windows PID).
        kernel = _kernel()
        handle = wintypes.HANDLE(kernel.OpenJobObjectW(1, False, name))  # JOB_OBJECT_ASSIGN_PROCESS
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            current = wintypes.HANDLE(kernel.GetCurrentProcess())
            if not kernel.AssignProcessToJobObject(handle, current):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel.CloseHandle(handle)

else:
    @contextmanager
    def _job() -> Iterator[str]:
        yield "session"

    def _join(name: str) -> None:
        os.nice(15)


def _state_path() -> Path:
    return _home() / "worker.json"


def _empty() -> dict[str, Any]:
    return {"running": None, "owner": None, "server": None, "failed": {}, "listen": {}, "doubts": {}}


def _load_state() -> tuple[dict[str, Any], bool]:
    """The notes, and whether the file may be written: not if it is there but couldn't be read."""
    state, may_write = _read_state()
    for name, value in _unsaved.items():
        if not isinstance(state[name], dict):
            state[name] = value
            continue
        for key, record in value.items():
            if record is None:
                state[name].pop(key, None)
            else:
                state[name][key] = dict(record)
    return state, may_write


def _read_state() -> tuple[dict[str, Any], bool]:
    for attempt in range(TRIES):
        try:
            text = _state_path().read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return _empty(), True
        except UnicodeDecodeError:
            return _empty(), True
        except OSError as error:
            if attempt == TRIES - 1:
                log.warning("Can't read %s, leaving it as it is: %s", _state_path(), error)
                return _empty(), False
            time.sleep(0.1)
    try:
        found = json.loads(text)
        latest = time.time() + LONGEST_SONG_REST
        failed = {}
        for key, record in found["failed"].items():
            until, at = float(record["until"]), float(record.get("at", 0.0))
            failed[str(key)] = dict(
                n=min(max(int(record["n"]), 0), 30), died=bool(record["died"]),
                until=until if until <= latest else 0.0,  # the clock jumped back, or nonsense
                at=at if math.isfinite(at) else 0.0,
            )  # fmt: skip
        state = _empty()
        state["failed"] = failed
        for name, kind in (("running", str), ("owner", str), ("server", int)):
            if isinstance(found.get(name), kind):
                state[name] = found[name]
        listen = found.get("listen")
        if isinstance(listen, dict):
            state["listen"] = {str(k): r for k, r in listen.items() if isinstance(r, dict)}
        doubts = found.get("doubts")
        if isinstance(doubts, dict):
            state["doubts"] = {
                str(k): dict(by=str(r.get("by")), at=float(r["at"]))
                for k, r in doubts.items()
                if isinstance(r, dict) and isinstance(r.get("at"), (int, float))
            }
        return state, True
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return _empty(), True


def _state() -> dict[str, Any]:
    """Which song is being worked on, and which have failed. On disk, so a crash can't lose it."""
    return _load_state()[0]


def _save(state: dict[str, Any]) -> bool:
    path = _state_path()
    temp = path.with_name(f"worker.{os.getpid()}.tmp")
    for attempt in range(TRIES):
        try:
            os.makedirs(os_path(path.parent), exist_ok=True)
            temp.write_text(json.dumps(state), encoding="utf-8")
            os.replace(os_path(temp), os_path(path))
            return True
        except OSError as error:
            if attempt == TRIES - 1:  # the work matters more than the notes about it
                log.warning("Couldn't write %s: %s", path, error)
                with suppress(OSError):
                    temp.unlink(missing_ok=True)
                break
            time.sleep(0.1)
    return False


def _update(change: Callable[[dict[str, Any]], object]) -> None:
    state, may_write = _load_state()
    before = json.loads(json.dumps(state))
    change(state)
    if may_write and _save(state):
        _unsaved.clear()
    else:
        for name, value in state.items():
            if isinstance(value, dict):
                for key in before[name].keys() | value.keys():
                    if before[name].get(key) != value.get(key):
                        _unsaved.setdefault(name, {})[key] = value.get(key)
            elif value != before[name]:
                _unsaved[name] = value
    if _spare:
        _write_spare(_spare)


def _write_spare(path: Path) -> bool:
    try:
        os.makedirs(os_path(path.parent), exist_ok=True)
        path.write_text(json.dumps(_unsaved), encoding="utf-8")
    except OSError:
        return False
    return True


def _read_spare(path: Path) -> None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(found, dict):
        _unsaved.clear()
        _unsaved.update(found)


def _strike(state: dict[str, Any], key: str, *, died: bool, hopeless: bool = False) -> None:
    count = min(state["failed"].get(key, {}).get("n", 0) + 1, 30)
    # A death may be no fault of the song's (a power cut), so it never rests a whole day.
    longest = LONGEST_REST if died else LONGEST_SONG_REST
    rest = LONGEST_SONG_REST if hopeless else min(SONG_REST * 2 ** (count - 1), longest)
    state["failed"][key] = dict(n=count, until=time.time() + rest, died=died, at=time.time())


def _note_running(key: str | None) -> None:
    _update(lambda state: state.update(running=key, owner=_owner, server=_server))


def _gone(pid: int) -> bool:
    """Has this process ended? When in doubt it hasn't."""
    if not 0 < pid < 2**31:
        return False
    if sys.platform == "win32":
        import _winapi

        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OSError as error:
            return error.winerror == 87  # no such process
        try:
            return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_OBJECT_0
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        pass
    return False


@contextmanager
def _only_worker() -> Iterator[bool]:
    """One worker at a time, or a second would blame the first one's song. The system frees it on death."""
    from dj.analysis import stems

    path = _home() / "worker.lock"
    os.makedirs(os_path(path.parent), exist_ok=True)
    with open(os_path(path), "a+b") as file:
        mine = stems._try_lock(file.fileno())
        try:
            yield mine
        finally:
            if mine:
                stems._unlock(file.fileno())


def _supervise(
    is_idle: Callable[[], bool], stop: threading.Event, card_in: float = 0.0, quick_only: bool = False
) -> int | None:
    """One pass in a child process: its exit code, or None if music or a stop cut it short."""
    worker = None
    ended = False
    name = ""
    spare = _home() / f"spare-{os.getpid()}.json"
    handed = _write_spare(spare)  # if not, the notes stay here in memory
    try:
        with _job() as name:
            command = [sys.executable, "-m", "dj.analysis.voices", "--idle", name]
            command += ["--server", str(os.getpid()), "--card-in", f"{card_in:.1f}"]
            command += ["--spare", str(spare)] if handed else []
            if stop.is_set() or not is_idle():  # music may have started since the caller looked
                return None
            worker = subprocess.Popen(
                command + (["--quick-only"] if quick_only else []),
                cwd=REPO_DIR / "engine", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                creationflags=_flags(), start_new_session=sys.platform != "win32",
                env=dict(os.environ, PYTHONUTF8="1", HF_HUB_OFFLINE="1"),
            )
            try:
                while worker.poll() is None:
                    if stop.wait(0.025) or not is_idle():
                        return None
                ended = True
                if worker.returncode:
                    log.warning("Voice worker exited %s", worker.returncode)
                return worker.returncode
            finally:
                if sys.platform != "win32" and worker.poll() is None:
                    with suppress(ProcessLookupError):
                        os.killpg(worker.pid, signal.SIGKILL)
    finally:
        # Closing the job has already killed it. On the way out, don't wait to see it go.
        if worker is not None and not ended and not stop.is_set():
            with suppress(subprocess.TimeoutExpired):
                worker.wait(10)
        if handed:
            _read_spare(spare)
        with suppress(OSError):
            spare.unlink(missing_ok=True)
        if worker is not None and not ended:  # we stopped it, so its song is not to blame
            _update(lambda state: state["owner"] == name and state.update(running=None))


def _card_wait() -> float:
    """Quiet seconds before starting an automatic pass."""
    try:
        wait = float(load_config().voices_card_wait_s or "300")
    except ValueError:
        return 300.0
    return wait if math.isfinite(wait) and wait >= 0 else 300.0


def run_when_idle(is_idle: Callable[[], bool], stop: threading.Event) -> None:
    """Call on a server background thread. A failed upgrade must never interrupt playback."""
    rest = card_rest = REST
    quiet_since: float | None = None
    next_pass = upgrades_from = 0.0
    if getattr(sys, "frozen", False) or not available():
        log.warning("Automatic voices unavailable: packaged build or missing separator script or interpreter")
        return
    while not stop.is_set():
        try:
            now = time.monotonic()
            if not is_idle():
                quiet_since = None
            else:
                if quiet_since is None:
                    quiet_since = now
                    next_pass = max(next_pass, now + _card_wait())
                if now >= next_pass:
                    quick_only = now < upgrades_from
                    code = _supervise(is_idle, stop, 0.0, quick_only)
                    if code is None:
                        quiet_since = None
                    elif code == NO_CARD:  # only upgrades need the card: new songs are still split
                        card_rest = min(2 * card_rest, LONGEST_REST)
                        upgrades_from = time.monotonic() + card_rest
                        rest = REST
                        next_pass = time.monotonic() + rest
                    else:
                        # A worker that a song killed is that song's fault: it rests on its own.
                        broken = code and not _state()["running"]
                        rest = min(2 * rest, LONGEST_REST) if broken else REST
                        if not code and not quick_only:
                            card_rest = REST
                        next_pass = time.monotonic() + rest
        except Exception:
            log.exception("Voice worker unavailable")
            quiet_since, next_pass = None, time.monotonic() + REST
        stop.wait(POLL)


def _offline(event: str, args: tuple[object, ...]) -> None:
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname"}:
        raise OSError("Voice upgrades require locally cached Demucs and Whisper weights")


def _work(*, idle: bool, one: bool, quick_only: bool = False) -> int:
    """Songs one at a time, looking again each time, so a new song never waits for the whole list.

    Quick splits come first. A song that killed the last worker, or ran out of card or memory, goes to the
    back of the line, so it can't stand in front of the others on every pass.
    """
    with _only_worker() as mine:
        if not mine:
            print("Another voice worker is running.", flush=True)
            return 0
        return _queue_up(idle=idle, one=one, quick_only=quick_only)


def _to_back(state: dict[str, Any], key: str) -> None:
    """Behind every other song, with no strike and no rest: it may well not be the song's fault."""
    count = state["failed"].get(key, {}).get("n", 0)
    state["failed"][key] = dict(n=count, until=0.0, died=True, at=time.time())


def _doubt(state: dict[str, Any], key: str, tid: str, name: str, why: str) -> None:
    """One bad answer may be the card's: only a second refusal a day or more later puts a song aside."""
    now = time.time()
    first = state["doubts"].get(tid)
    at = min(first["at"], now) if first and first["by"] == CHECK_ID else now
    if now - at >= LONGEST_SONG_REST:
        state["listen"][tid] = dict(by=CHECK_ID, why=why, name=name)
        state["doubts"].pop(tid, None)
        state["failed"].pop(key, None)
        return
    state["doubts"][tid] = dict(by=CHECK_ID, at=at)
    count = state["failed"].get(key, {}).get("n", 0)
    state["failed"][key] = dict(n=count, until=at + LONGEST_SONG_REST, died=False, at=now)


def _cached_model_file(repo: str, filename: str) -> bool:
    home = Path(os.getenv("HF_HOME", Path(os.getenv("XDG_CACHE_HOME", "~/.cache")) / "huggingface"))
    cache = Path(os.getenv("HF_HUB_CACHE", home / "hub")).expanduser()
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        root = cache / ("models--" + repo.replace("/", "--"))
        try:
            revision = (root / "refs" / "main").read_text().strip()
        except OSError:
            return False
        return (root / "snapshots" / revision / filename).is_file()
    return isinstance(try_to_load_from_cache(repo, filename, cache_dir=str(cache)), str)


def _missing_model(*, upgrading: bool = True) -> str | None:
    """Check the local caches needed for this worker job."""
    repo = "adefossez/HTDemucs"
    for filename in ("955717e8.safetensors", "htdemucs.yaml"):
        if not _cached_model_file(repo, filename):
            import torch

            checkpoint = Path(torch.hub.get_dir()) / "checkpoints" / "955717e8-8726e21a.th"
            if not checkpoint.is_file():
                return f"{repo}/{filename} or {checkpoint}"
            break

    if not upgrading:
        return None

    checkpoint = _home() / "models-dml" / MODEL
    for path in (checkpoint, checkpoint.with_suffix(".yaml")):
        if not path.is_file():
            return str(path)

    from dj.analysis import lyrics

    repo = f"Systran/faster-whisper-{lyrics.MODEL}"
    for filename in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt"):
        if not _cached_model_file(repo, filename):
            return f"{repo}/{filename}"
    return None


def _queue_up(*, idle: bool, one: bool, quick_only: bool) -> int:
    global _working
    state = _state()
    if key := state["running"]:
        server = state["server"]
        if server and _gone(server):  # the app closed, or this song took the whole PC down
            _update(lambda s: _to_back(s, key))
        else:
            _update(lambda s: _strike(s, key, died=True))
        _note_running(None)
    tried: set[str] = set()
    failed = 0
    while True:
        quick, jobs = _queues()
        state = _state()
        records, listen = state["failed"], state["listen"]
        ready: list[tuple[bool, float, bool, int, str, str, Path]] = []
        for kind, songs in (("quick", quick if idle else []), ("upgrade", [] if quick_only else jobs)):
            for tid, path in songs:
                key = f"{kind}:{tid}"
                record = records.get(key)
                if key in tried or (idle and record and record["until"] > time.time()):
                    continue
                if kind == "upgrade" and listen.get(tid, {}).get("by") == CHECK_ID:
                    continue
                back = bool(record and record["died"])
                since = record["at"] if record and back else 0.0
                ready.append((back, since, kind != "quick", len(ready), key, tid, path))
        if not ready:
            break
        _, _, upgrading, _, key, tid, path = min(ready)
        if idle and _server is not None:
            if missing := _missing_model(upgrading=upgrading):
                log.warning("Skipping automatic voices: missing local model %s", missing)
                return 0
        tried.add(key)
        print(f"{'Upgrading' if upgrading else 'Splitting'} {tid} {path.name}", flush=True)
        error: Exception | None = None
        doubt: str | None = None
        _working = key
        _note_running(key)
        try:
            if upgrading:
                upgrade(tid, path)
                print((generation(tid) / "models.json").read_text(encoding="utf-8"), flush=True)
            else:
                _quick(tid, path)
        except (CardError, MemoryError):
            log.exception("The separator can't work now; stopping this pass")
            _update(lambda s, key=key: _to_back(s, key))  # type: ignore[misc]
            return NO_CARD
        except NeedsListen as why:
            log.warning("Keeping the Demucs stems of %s; the new voice may be wrong: %s", path.name, why)
            doubt = str(why)
        except Exception as caught:
            log.exception("Kept the previous stems for %s", tid)
            error = caught
        finally:
            _note_running(None)  # still there on the next start only if the process died

        def settle(s: dict[str, Any], key: str = key, tid: str = tid,
                   name: str = path.name,
                   error: Exception | None = error, doubt: str | None = doubt) -> None:  # fmt: skip
            if error:
                _strike(s, key, died=False, hopeless=isinstance(error, Hopeless))
                return
            if doubt:
                _doubt(s, key, tid, name, doubt)
                return
            s["failed"].pop(key, None)
            s["doubts"].pop(tid, None)

        _update(settle)
        failed += bool(error or doubt)
        if one and upgrading:
            break
    return 0 if idle else int(bool(failed))


def _main() -> int:
    import argparse

    global _card_from, _owner, _server, _spare
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Upgrade previously split songs, offline.")
    parser.add_argument("--idle", help=argparse.SUPPRESS)
    parser.add_argument("--server", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--quick-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--card-in", type=float, default=0.0, help=argparse.SUPPRESS)
    parser.add_argument("--one", action="store_true", help="Only the first pending song")
    parser.add_argument("--accept", metavar="ID", help="Use the refused voice of a song: you listened to it")
    parser.add_argument("--spare", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.accept:
        if not re.fullmatch(r"[0-9a-f]+", args.accept) or not accept(args.accept):
            parser.error(f"No refused voice for {args.accept!r}")
        print("Accepted. The next run makes its stems.")
        return 0
    if args.spare:
        _spare = args.spare
        _read_spare(_spare)
    if args.idle:
        _join(args.idle)
    _card_from = time.monotonic() + args.card_in
    _owner, _server = args.idle, args.server
    sys.addaudithook(_offline)
    os.environ["HF_HUB_OFFLINE"] = "1"
    if not available():
        parser.error(f"No separator environment at {_python()}")
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS"):
        os.environ[key] = "6"
    return _work(idle=bool(args.idle), one=args.one, quick_only=args.quick_only)


if __name__ == "__main__":
    sys.exit(_main())
