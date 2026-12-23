"""Generate the planned clips, measure them, and keep the good ones. Resumable."""

from __future__ import annotations

import hashlib
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from dj.ai.fxbank import store
from dj.ai.fxbank.generate import Job, run_batch
from dj.ai.fxbank.plan import ANCHORS, BANK_VERSION, MUSICAL, MUST_BUILD
from dj.contracts import Analysis, FxBankPlan, FxBankPlanItem, FxClip

Analyzer = Callable[[Path], Analysis]
Generator = Callable[[list[Job], Path], int]
MIN_BEAT_CONFIDENCE = 0.6
# The index is rewritten this often, so a long build can be used (or stopped) before it ends.
INDEX_EVERY = 20


@dataclass
class Report:
    made: int = 0
    kept: int = 0
    skipped: int = 0
    rejected: dict[str, str] = field(default_factory=dict)
    seconds: float = 0.0
    generator_failed: bool = False


@dataclass
class Wanted:
    id: str
    item: FxBankPlanItem
    seed: int


def clip_id(item: FxBankPlanItem, seed: int) -> str:
    text = f"{item.kind}|{item.model}|{item.prompt}|{item.seconds:g}|{seed}"
    return f"{item.kind}-{hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()[:8]}-s{seed}"


def _analyze(path: Path) -> Analysis:
    from dj.analysis import analyze

    return analyze(path)


def limit_load(threads: int) -> None:
    """Keep this process gentle: few threads, below-normal priority. Call before numpy is imported."""
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS"):
        os.environ[name] = str(threads)
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x4000)


def process_clip(bank: Path, wanted: Wanted, raw: Path, analyzer: Analyzer) -> FxClip:
    """Measure one generated file and write it into the bank, or raise Rejected."""
    import numpy as np

    from dj.ai.fxbank import detect
    from dj.analysis.features import estimate_key

    item = wanted.item
    audio, rate = store.read_wav(raw)
    detect.check_clean(audio, rate)
    pitched, chroma = detect.tonality(audio, rate)
    # Chords have no single dominant note, but a melodic clip must still be kept in key.
    pitched = pitched or item.kind == "melodic_bridge"
    camelot: str | None = estimate_key(chroma)[0] if pitched else None
    bpm: float | None = None

    if item.kind in MUSICAL:
        try:
            found = analyzer(raw)
        except ValueError as error:
            raise detect.Rejected(f"no clear hit: no beat grid ({error})") from error
        if found.bpm_confidence < MIN_BEAT_CONFIDENCE or not found.downbeats:
            raise detect.Rejected(f"no clear hit: unsteady beat (confidence {found.bpm_confidence:.2f})")
        period, origin = detect.fit_beats(audio, rate, found.beats)
        first = int(np.argmin([abs(b - found.downbeats[0]) for b in found.beats]))
        bpm, hit_at_s = 60 / period, max(0.0, origin + period * first)
        if hit_at_s + 2 * 240 / bpm > audio.shape[1] / rate:
            raise detect.Rejected("no clear hit: under two bars after the first downbeat")
        camelot = found.key.camelot if pitched else None
    else:
        hit = detect.find_hit(audio, rate, ANCHORS[item.kind], must_build=item.kind in MUST_BUILD)
        hit_at_s = hit.at / rate

    gain, lufs = detect.normalise_gain(audio, rate)
    path = bank / item.kind / f"{wanted.id}.wav"
    store.write_wav(path, audio * gain, rate)
    clip = FxClip(
        version=BANK_VERSION, id=wanted.id, kind=item.kind, model=item.model, prompt=item.prompt,
        seed=wanted.seed, duration_s=audio.shape[1] / rate, sample_rate=rate, hit_at_s=hit_at_s,
        pitched=pitched, camelot=camelot, bpm=bpm, lufs=round(lufs, 2), path=str(path),
    )
    store.write_json(path.with_suffix(".json"), clip.model_dump())  # last: marks the clip as done
    return clip


def build(
    bank: Path, plan: FxBankPlan, *, python: Path | None = None, threads: int = 4,
    analyzer: Analyzer | None = None, generator: Generator | None = None,
    log: Callable[[str], None] | None = None,
) -> Report:
    log = log or (lambda line: print(line, flush=True))
    limit_load(threads)
    started = time.perf_counter()
    report = Report()
    with store.build_lock(bank):
        rejected_file = bank / "rejected.json"
        rejected = store.read_json(rejected_file) or {}
        todo: list[Wanted] = []
        for item in plan.items:
            for seed in item.seeds:
                wanted = Wanted(clip_id(item, seed), item, seed)
                old = rejected.get(wanted.id)
                if store.read_clip(bank / item.kind / f"{wanted.id}.json"):
                    report.skipped += 1
                elif old and old["version"] == BANK_VERSION:
                    report.skipped += 1
                else:
                    todo.append(wanted)

        raws = {w.id: bank / "raw" / f"{w.id}.wav" for w in todo}
        jobs = [
            Job(w.item.model.removeprefix("sa3-small-"), w.item.prompt, w.item.seconds, w.seed,
                str(raws[w.id]))
            for w in todo if not raws[w.id].is_file()
        ]
        log(f"{len(todo)} clips to do ({len(jobs)} to generate), {report.skipped} already done")
        if jobs:
            run = generator or (lambda j, d: run_batch(j, d, python=python, threads=threads, log=log))
            report.generator_failed = run(jobs, bank / "raw") != 0
            report.made = sum(Path(j.out).is_file() for j in jobs)
        generated = time.perf_counter() - started

        if any(w.item.kind in MUSICAL for w in todo):
            import torch

            torch.set_num_threads(threads)
        measured = 0
        for wanted in todo:
            raw = raws[wanted.id]
            if not raw.is_file():
                continue
            from dj.ai.fxbank.detect import Rejected

            try:
                process_clip(bank, wanted, raw, analyzer or _analyze)
                report.kept += 1
                rejected.pop(wanted.id, None)
            except Rejected as error:
                report.rejected[wanted.id] = str(error)
                rejected[wanted.id] = {
                    "version": BANK_VERSION, "kind": wanted.item.kind, "reason": str(error), "raw": str(raw),
                }
                log(f"rejected {wanted.id}: {error}")
            except Exception as error:  # carry on overnight; the next run tries this one again
                report.rejected[wanted.id] = f"error: {type(error).__name__}: {error}"
                log(f"could not process {wanted.id}: {type(error).__name__}: {error}")
            store.write_json(rejected_file, rejected)
            measured += 1
            if measured % INDEX_EVERY == 0:
                try:
                    store.rebuild_index(bank)
                except OSError as error:  # not worth stopping for; it is written again later
                    log(f"index not updated yet: {error}")

        clips = store.rebuild_index(bank)
        report.seconds = time.perf_counter() - started
        line = (f"{datetime.now():%Y-%m-%d %H:%M} built in {report.seconds:.0f} s "
                f"(generate {generated:.0f} s): {report.made} made, {report.kept} kept, "
                f"{len(report.rejected)} rejected, {report.skipped} skipped, {len(clips)} in the bank")
        with open(bank / "build.log", "a", encoding="utf-8") as file:
            file.write(line + "\n")
        log(line)
    return report
