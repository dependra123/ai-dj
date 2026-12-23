"""Analyse many files in worker processes, with a progress bar and a table at the end."""

from __future__ import annotations

import multiprocessing
import os
import sys
import threading
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from dj.contracts import Analysis
from dj.files import track_id

_THREAD_SETTINGS = ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS")
_POOL_LOCK = Lock()


@dataclass
class Result:
    path: Path
    analysis: Analysis | None = None
    error: str | None = None
    cached: bool = False


def analyze_many(
    paths: Iterable[Path], force: bool = False, workers: int = 4, *, quiet: bool = False
) -> list[Result]:
    """Analyse every file. One bad file is reported in its Result and the rest carry on.

    Cached songs are read here, so a finished folder never starts a worker. A single song is analysed in this
    process, which can hold up its other threads: never call it in the process that plays audio.
    """
    from dj.analysis import load_cached

    results = [Result(Path(p)) for p in paths]
    todo: dict[str, list[Result]] = {}  # by track id: copies of a song are analysed once
    for result in results:
        try:
            tid = track_id(result.path)
        except OSError as error:
            result.error = str(error)
            continue
        found = None if force else load_cached(tid)
        if found:
            result.analysis, result.cached = found, True
        else:
            todo.setdefault(tid, []).append(result)

    done = sum(1 for r in results if r.analysis or r.error)

    def progress(name: str) -> None:
        if not quiet:
            filled = 30 * done // max(1, len(results))
            bar = "#" * filled + "-" * (30 - filled)
            print(f"\r[{bar}] {done}/{len(results)}  {name[:40]:40}", end="", file=sys.stderr, flush=True)

    progress("")
    for tid, outcome in _run([(tid, group[0].path) for tid, group in todo.items()], force, workers):
        for result in todo[tid]:
            if isinstance(outcome, Analysis):
                result.analysis = outcome
            else:
                result.error = outcome
        done += len(todo[tid])
        progress(todo[tid][0].path.name)
    if not quiet:
        print(file=sys.stderr)
        print(table(results))
    return results


def _one(path: Path, force: bool) -> Analysis | str:
    from dj.analysis import analyze

    try:
        return analyze(path, force=force)
    except Exception as error:  # report it against the file and keep going
        return f"{type(error).__name__}: {error}"


def _start_worker(threads: int) -> None:
    """Runs first in each pool process. Without the watch they stay behind when their parent is killed."""
    parent = multiprocessing.parent_process()

    def watch() -> None:
        if parent is not None:
            parent.join()
            os._exit(0)

    threading.Thread(target=watch, daemon=True, name="parent-watch").start()
    _limit_threads(threads)


def _limit_threads(threads: int) -> None:
    os.environ.update({name: str(threads) for name in _THREAD_SETTINGS})
    import torch

    torch.set_num_threads(threads)


def _run(jobs: list[tuple[str, Path]], force: bool, workers: int) -> Iterable[tuple[str, Analysis | str]]:
    workers = max(1, min(workers, len(jobs), 4))
    if not jobs:
        return
    if workers == 1:
        for tid, path in jobs:
            yield tid, _one(path, force)
        return
    threads = max(1, (os.cpu_count() or 4) // (2 * workers))
    # Concurrent requests from server threads share the four-process budget.
    with _POOL_LOCK:
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(
            workers, mp_context=context, initializer=_start_worker, initargs=(threads,)
        ) as pool:
            futures = {pool.submit(_one, path, force): tid for tid, path in jobs}
            for future in as_completed(futures):
                try:
                    yield futures[future], future.result()
                except Exception as error:  # a worker died
                    yield futures[future], f"{type(error).__name__}: {error}"


def table(results: list[Result]) -> str:
    lines = [f"{'BPM':>6}  {'conf':>4}  {'key':>3}  {'1st db':>7}  {'phrases':>7}  {'LUFS':>6}  file"]
    for r in results:
        a = r.analysis
        if a is None:
            lines.append(f"FAILED  {r.path.name}: {r.error}")
            continue
        first = a.downbeats[0] if a.downbeats else float("nan")
        lines.append(
            f"{a.bpm:6.1f}  {a.bpm_confidence:4.2f}  {a.key.camelot:>3}  {first:7.3f}  "
            f"{len(a.phrases):7d}  {a.loudness_lufs:6.1f}  {r.path.name}"
        )
    return "\n".join(lines)
