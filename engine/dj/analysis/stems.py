"""Demucs stem pass, with word timings straight after. Meant to run overnight, away from playback.

Each song ends up with <cache>/<track_id>/stems/{drums,bass,vocals,other}.flac. A song's four files appear
together (written to a side folder, then renamed), so a killed run leaves nothing half done and the next one
carries on with the first unfinished song.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import queue
import shutil
import sqlite3
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np

from dj.analysis.voices import generation, pin
from dj.config import load_config
from dj.contracts import Stems
from dj.files import iter_audio_files, os_path, track_id

MODEL = "htdemucs"
NAMES = ("drums", "bass", "vocals", "other")
STEM_SR = 44_100
LEVEL_RATE = 20  # stem level readings per second
CHROMA_RATE = 22_050 / 4096  # note readings per second
HELD_TRIES = 25  # times a rename is tried while something has a stem open, 0.2 s apart
WORKERS, THREADS = 2, 6  # songs at once, and torch threads for each


def stems_folder(tid: str) -> Path:
    return generation(tid) / "stems"


def _quick_folder(tid: str) -> Path:
    """Where the plain Demucs split goes, whether or not a better one has replaced it for reading."""
    return load_config().track_cache(tid) / "stems"


def stems_ready(tid: str) -> bool:
    folder = stems_folder(tid)
    return all(os.path.isfile(os_path(folder / f"{name}.flac")) for name in NAMES)


def load_stems(tid: str) -> Stems:
    """Paths of the finished stems, all None until the song has been split."""
    with pin(tid):
        if not stems_ready(tid):
            return Stems(track_id=tid, drums=None, bass=None, vocals=None, other=None)
        return Stems(track_id=tid, **{name: str(stems_folder(tid) / f"{name}.flac") for name in NAMES})


@contextmanager
def song_lock(tid: str, job: str) -> Iterator[None]:
    """One process at a time per song and job. The system lets go of it when its owner dies."""
    folder = load_config().track_cache(tid)
    os.makedirs(os_path(folder), exist_ok=True)
    with open(os_path(folder / f"{job}.lock"), "a+b") as file:
        while not _try_lock(file.fileno()):
            time.sleep(0.2)
        try:
            yield
        finally:
            _unlock(file.fileno())


if sys.platform == "win32":
    import msvcrt

    def _try_lock(handle: int) -> bool:
        os.lseek(handle, 0, os.SEEK_SET)
        try:
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(handle: int) -> None:
        os.lseek(handle, 0, os.SEEK_SET)
        msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(handle: int) -> bool:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(handle: int) -> None:
        fcntl.flock(handle, fcntl.LOCK_UN)


def stem_levels(tid: str) -> dict[str, list[int]]:
    with pin(tid):
        return _stem_levels(tid)


def _stem_levels(tid: str) -> dict[str, list[int]]:
    """Loudness of each stem, LEVEL_RATE times a second, as a percentage of its loud passages.

    Kept next to the stems, so a transition can look for bars where the drums or the melody really play.
    "hits" holds the times of the drum hits in ms instead. Empty when the song hasn't been split.
    """
    path = stems_folder(tid) / "levels.json"
    try:
        return _read_levels(str(path), os.stat(os_path(path)).st_mtime_ns)
    except (OSError, ValueError):
        pass
    if not stems_ready(tid):
        return {}
    import soundfile as sf

    made: dict[str, list[int]] = {}
    for name in NAMES:
        audio, rate = sf.read(os_path(stems_folder(tid) / f"{name}.flac"), dtype="float32", always_2d=True)
        made[name] = _levels(audio, rate)
        if name == "drums":
            made["hits"] = hit_times_ms(audio, rate)
    temp = path.with_name(f"levels.{uuid4().hex}.tmp")
    with open(os_path(temp), "w", encoding="utf-8") as file:
        json.dump(made, file)
    os.replace(os_path(temp), os_path(path))
    return made


@lru_cache(maxsize=64)
def _read_levels(path: str, stamp: int) -> dict[str, list[int]]:
    with open(os_path(Path(path)), encoding="utf-8") as file:
        found: dict[str, list[int]] = json.load(file)
    return found


def _levels(audio: np.ndarray, rate: int) -> list[int]:
    hop = rate // LEVEL_RATE
    power = np.square(audio[: len(audio) // hop * hop], dtype=np.float64).mean(axis=1).reshape(-1, hop)
    level = np.sqrt(power.mean(axis=1))
    # Averaged over 2 s first: drums are mostly gaps, and their loud parts still have to read as 1.
    bars = np.convolve(level, np.ones(2 * LEVEL_RATE) / (2 * LEVEL_RATE), "same")
    top = max(float(np.percentile(bars, 90)) if len(bars) else 0.0, 10 ** (-50 / 20))
    return [int(v) for v in np.clip(np.round(level / top * 100), 0, 1000)]


def pitch_classes(tid: str) -> dict[str, list[list[int]]]:
    with pin(tid):
        return _pitch_classes(tid)


def _pitch_classes(tid: str) -> dict[str, list[list[int]]]:
    """How strong each of the 12 notes (from C) is in the voice and in the melody, CHROMA_RATE times a
    second. Kept next to the stems. Empty when the song hasn't been split.

    The bass is left out: a held 808 drowns the chords. Measured on songs against themselves, this version put
    the voice's own pitch in the top 2 of 12 most often (55% of 26 s stretches; chance is 17%). A strict gate.
    """
    path = stems_folder(tid) / "chroma.json"
    try:
        return _read_chroma(str(path), os.stat(os_path(path)).st_mtime_ns)
    except (OSError, ValueError):
        pass
    if not stems_ready(tid):
        return {}
    import soundfile as sf

    def mono(name: str) -> tuple[np.ndarray, int]:
        audio, rate = sf.read(os_path(stems_folder(tid) / f"{name}.flac"), dtype="float32", always_2d=True)
        return audio.mean(axis=1), rate

    made = {"voice": _chroma(*mono("vocals")), "backing": _chroma(*mono("other"))}
    temp = path.with_name(f"chroma.{uuid4().hex}.tmp")
    with open(os_path(temp), "w", encoding="utf-8") as file:
        json.dump(made, file)
    os.replace(os_path(temp), os_path(path))
    return made


@lru_cache(maxsize=64)
def _read_chroma(path: str, stamp: int) -> dict[str, list[list[int]]]:
    with open(os_path(Path(path)), encoding="utf-8") as file:
        found: dict[str, list[list[int]]] = json.load(file)
    return found


def _chroma(audio: np.ndarray, rate: int) -> list[list[int]]:
    import librosa

    low = librosa.resample(audio, orig_sr=rate, target_sr=22_050)
    notes = librosa.feature.chroma_cqt(y=low, sr=22_050, hop_length=4096, norm=None).T
    # Between raw energy, where one loud note decides everything, and equal say for every quiet moment.
    notes = notes / np.sqrt(notes.sum(axis=1, keepdims=True) + 1e-9)
    top = max(float(np.percentile(notes, 99)), 1e-9)
    kept: list[list[int]] = np.clip(np.round(notes / top * 100), 0, 255).astype(int).tolist()
    return kept


def pitch_rank(voice: np.ndarray, backing: np.ndarray) -> int:
    """Where the voice's own pitch comes among all 12 shifts of it over this music; 1 = the best."""
    if np.ptp(voice) < 1e-9 or np.ptp(backing) < 1e-9:
        return 12
    fits = [float(np.corrcoef(np.roll(voice, k), backing)[0, 1]) for k in range(12)]
    return 1 + sum(fit > fits[0] + 1e-9 for fit in fits)


def hit_times_ms(drums: np.ndarray, rate: int) -> list[int]:
    """When each clear drum hit starts, in whole ms. Times come from the kick's click, the snare and hats."""
    from scipy.signal import butter, sosfilt

    band = np.abs(sosfilt(butter(2, (1500, 8000), "band", fs=rate, output="sos"), drums.mean(axis=1)))
    edges = np.round(np.arange(int(len(band) / rate * 1000)) * (rate / 1000)).astype(int)
    if len(edges) < 100:
        return []
    level = np.convolve(np.maximum.reduceat(band, edges), np.ones(3) / 3, "same")
    rise = np.maximum(np.r_[0, level[3:] - level[:-3], 0, 0], 0)
    strong = 0.35 * float(np.percentile(rise[rise > 0], 99.5)) if (rise > 0).any() else np.inf
    peaks = np.flatnonzero((rise > strong) & (rise >= np.roll(rise, 1)) & (rise > np.roll(rise, -1)))
    kept: list[int] = []
    for at in peaks:
        if not kept or at - kept[-1] > 60:
            kept.append(int(at))
    return kept


def usual_offset_ms(offsets_ms: np.ndarray, least: int = 12) -> float | None:
    """The commonest distance between hits and beats, or None when too few hits fall near a beat.

    A median over everything would be pulled around by swung hats, so this takes the densest 12 ms.
    """
    near = offsets_ms[np.abs(offsets_ms) < 45]
    if len(near) < least:
        return None
    middle = near[int(np.argmax([(np.abs(near - x) < 6).sum() for x in near]))]
    return round(float(np.median(near[np.abs(near - middle) < 6])), 1)


def separate(path: Path, tid: str | None = None, *, force: bool = False) -> Stems:
    """Split one song, or return the cached stems. Takes minutes of CPU."""
    tid = tid or track_id(path)
    if stems_ready(tid) and not force:
        return load_stems(tid)
    with song_lock(tid, "stems"):
        if generation(tid) != load_config().track_cache(tid):  # upgraded: never put plain Demucs back
            return load_stems(tid)
        _sweep(tid)
        if stems_ready(tid) and not force:  # another pass finished it while this one waited
            return load_stems(tid)
        from dj.analysis.decode import read_audio

        audio, rate = read_audio(path)
        if audio.shape[1] != 2:
            audio = np.repeat(audio.mean(axis=1, keepdims=True), 2, axis=1)
        if rate != STEM_SR:
            import librosa

            audio = librosa.resample(audio.T, orig_sr=rate, target_sr=STEM_SR).T
        _write(tid, _split(np.ascontiguousarray(audio.T, dtype=np.float32)), force=force)
    return load_stems(tid)


@lru_cache(maxsize=1)
def _model() -> Any:
    from demucs.pretrained import get_model

    return get_model(MODEL).eval()


def _split(audio: np.ndarray) -> dict[str, np.ndarray]:
    """(2, frames) at 44.1 kHz -> the same per stem. No random shifts, so it always gives the same answer."""
    import torch
    from demucs.apply import apply_model

    model = _model()
    mono = audio.mean(axis=0)
    mean, spread = float(mono.mean()), float(mono.std()) + 1e-8
    with torch.inference_mode():
        made = apply_model(
            model, torch.from_numpy((audio - mean) / spread)[None], shifts=0, split=True, overlap=0.1
        )[0].numpy()
    return {name: made[i] * spread + mean / len(model.sources) for i, name in enumerate(model.sources)}


def _write(tid: str, stems: dict[str, np.ndarray], *, force: bool = False) -> None:
    """Put four finished files in place together. Call with the song's lock held.

    Finished stems are never deleted before the new ones are in: the old folder is renamed aside first, and
    put back if anything goes wrong.
    """
    import soundfile as sf

    final = _quick_folder(tid)
    if not force and stems_ready(tid):
        return
    side = final.with_name(f"stems.{os.getpid()}.{uuid4().hex}.tmp")
    aside = side.with_suffix(".old")
    os.makedirs(os_path(side), exist_ok=True)
    try:
        for name in NAMES:
            sf.write(os_path(side / f"{name}.flac"), np.clip(stems[name].T, -1, 1), STEM_SR, subtype="PCM_16")
        if stems_ready(tid) and not force:  # by an older version of this pass, which knows no lock
            return
        if os.path.isdir(os_path(final)) and not _rename(final, aside):
            if stems_ready(tid):
                print(f"Kept the old stems of {tid}: something has them open.", file=sys.stderr)
                return
            raise PermissionError(f"Something has {final} open, so the new stems can't go in")
        try:
            if not _rename(side, final):
                raise PermissionError(f"Couldn't put the new stems of {tid} in place")
        finally:
            if not os.path.isdir(os_path(final)) and os.path.isdir(os_path(aside)):
                _rename(aside, final)
    finally:
        for left in (side, aside):
            if left is side or stems_ready(tid):
                shutil.rmtree(os_path(left), ignore_errors=True)


def _rename(old: Path, new: Path) -> bool:
    """Windows won't rename a folder while a file in it is open. That is usually over in a moment."""
    for attempt in range(HELD_TRIES):
        try:
            os.rename(os_path(old), os_path(new))
        except PermissionError:
            if attempt < HELD_TRIES - 1:
                time.sleep(0.2)
        else:
            return True
    return False


def _abandoned(folder: Path) -> bool:
    """Age alone can't tell us whether a writer is still alive."""
    parts = folder.name.split(".")
    if len(parts) != 4 or not parts[1].isdigit():
        return False
    pid = int(parts[1])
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


def _sweep(tid: str) -> None:
    """Recover interrupted swaps under the song lock. Keep any backup we couldn't restore."""
    final = _quick_folder(tid)
    if not os.path.isdir(os_path(final)):  # killed between the two renames: the old stems are still good
        for aside in sorted(final.parent.glob("stems.*.old")):
            whole = all(os.path.isfile(os_path(aside / f"{name}.flac")) for name in NAMES)
            if whole and _abandoned(aside) and _rename(aside, final):
                break
    for left in (*final.parent.glob("stems.*.tmp"), *final.parent.glob("stems.*.old")):
        try:
            if _abandoned(left) and (left.suffix == ".tmp" or stems_ready(tid)):
                shutil.rmtree(os_path(left), ignore_errors=True)
        except OSError:
            continue


def _mark_ready(tid: str) -> None:
    """Tell the library database. A song it hasn't scanned yet is picked up by the next scan instead."""
    path = load_config().db_path
    if not path.is_file():
        return
    try:
        with closing(sqlite3.connect(os_path(path), timeout=10)) as db, db:
            db.execute("UPDATE tracks SET stems_ready = 1 WHERE id = ?", (tid,))
    except sqlite3.Error as error:
        print(f"Couldn't mark {tid} in the library: {error}", file=sys.stderr)


def _prepare_worker(threads: int) -> None:
    """Few threads and a low priority, so the PC stays usable."""
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS"):
        os.environ[name] = str(threads)
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x4000)  # below normal
    import torch

    torch.set_num_threads(threads)


def _one(path: Path, tid: str, words: bool, threads: int) -> str:
    from dj.analysis import lyrics

    begun = time.perf_counter()
    separate(path, tid)
    stem_levels(tid)
    pitch_classes(tid)
    _mark_ready(tid)
    split = time.perf_counter() - begun
    if not words:
        return f"stems {split:.0f}s"
    begun = time.perf_counter()
    found = lyrics.transcribe(tid, threads=threads)
    return f"stems {split:.0f}s, words {time.perf_counter() - begun:.0f}s ({len(found.words)} words)"


class _Hand:
    """One worker process, replaced when it dies. A shared pool would take every other song down with it.

    Always a child process: torch and whisper keep their memory until the process ends.
    """

    def __init__(self, threads: int) -> None:
        self.threads = threads
        self.pool: ProcessPoolExecutor | None = None

    def do(self, path: Path, tid: str, words: bool) -> str:
        if self.pool is None:
            self.pool = ProcessPoolExecutor(
                1, mp_context=multiprocessing.get_context("spawn"), initializer=_prepare_worker,
                initargs=(self.threads,),
            )  # fmt: skip
        try:
            return self.pool.submit(_one, path, tid, words, self.threads).result()
        except BrokenProcessPool:
            self.rest()
            raise

    def rest(self) -> None:
        if self.pool is not None:
            self.pool.shutdown()
            self.pool = None


def separate_folder(
    folder: Path, *, workers: int = WORKERS, threads: int = THREADS, words: bool = True
) -> list[Stems]:
    """Split every song in a folder and time its words. Skips what is cached; one bad song doesn't stop it."""
    from dj.analysis import lyrics

    songs: dict[str, Path] = {}
    for path in iter_audio_files(folder) if folder.is_dir() else [folder]:
        try:
            songs.setdefault(track_id(path), path)
        except OSError as error:
            print(f"Skipped {path.name}: {error}", file=sys.stderr)
    todo = [
        (path, tid)
        for tid, path in songs.items()
        if not stems_ready(tid) or (words and lyrics.load(tid) is None)
    ]
    print(f"{len(songs) - len(todo)} of {len(songs)} songs are already done.", flush=True)
    if todo:
        workers = max(1, min(workers, len(todo)))
        hands: queue.SimpleQueue[_Hand] = queue.SimpleQueue()
        for _ in range(workers):
            hands.put(_Hand(threads))

        def run(path: Path, tid: str) -> str:
            hand = hands.get()
            try:
                return hand.do(path, tid, words)
            finally:
                hands.put(hand)

        with ThreadPoolExecutor(workers) as pool:
            jobs = {pool.submit(run, path, tid): path for path, tid in todo}
            for count, job in enumerate(as_completed(jobs), start=1):
                try:
                    note = job.result()
                except Exception as error:  # report it against the song and keep going
                    note = f"FAILED: {type(error).__name__}: {error}"
                print(f"[{count}/{len(todo)}] {jobs[job].name}: {note}", flush=True)
        for _ in range(workers):
            hands.get().rest()
    return [load_stems(tid) for tid in songs]
