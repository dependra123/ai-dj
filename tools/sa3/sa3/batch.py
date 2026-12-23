"""Batch mode: load each model once and make many clips.

`python -m sa3.batch jobs.json --threads 4`, where jobs.json is a list of
{"model", "prompt", "seconds", "seed", "out"}. Each finished clip prints one `CLIP {json}` line.
A clip appears under its final name only once it is complete, so a stopped batch can be run again.
"""

import argparse
import ctypes
import json
import os
import sys
import time
from pathlib import Path

# Generation never goes online: weights come from disk.
os.environ["HF_HUB_OFFLINE"] = "1"

from sa3 import MODELS  # noqa: E402
from sa3.__main__ import MAX_SECONDS, generate, load_model  # noqa: E402

BELOW_NORMAL_PRIORITY = 0x4000


def lower_priority() -> None:
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY)


def read_jobs(path: Path) -> list[dict]:
    jobs = json.loads(path.read_text(encoding="utf-8"))
    for job in jobs:
        if job["model"] not in MODELS:
            raise SystemExit(f"unknown model {job['model']!r}")
        if not 0 < job["seconds"] <= MAX_SECONDS or not 0 <= job["seed"] < 2**32:
            raise SystemExit(f"bad seconds or seed in {job}")
    # One model in memory at a time, so all of its clips run together.
    return sorted(jobs, key=lambda j: MODELS.index(j["model"]))


def report(kind: str, **fields) -> None:
    print(f"{kind} {json.dumps(fields)}", flush=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="sa3.batch")
    parser.add_argument("jobs", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args(argv)
    jobs = read_jobs(args.jobs)

    lower_priority()
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[name] = str(args.threads)

    import soundfile
    import torch

    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)

    model, loaded, failed = None, None, 0
    for job in jobs:
        if job["model"] != loaded:
            model = None  # free the old one first
            started = time.perf_counter()
            model, loaded = load_model(job["model"]), job["model"]
            report("LOAD", model=loaded, took_s=round(time.perf_counter() - started, 2))
        started = time.perf_counter()
        out = Path(job["out"])
        try:
            samples, peak = generate(model, job["prompt"], job["seconds"], job["seed"])
            out.parent.mkdir(parents=True, exist_ok=True)
            part = out.with_name(out.name + ".part")
            soundfile.write(part, samples, model.model.sample_rate, subtype="PCM_24", format="WAV")
            os.replace(part, out)
        except Exception as error:  # one bad clip must not end an overnight run
            failed += 1
            report("FAIL", out=str(out), error=f"{type(error).__name__}: {error}")
            continue
        took = round(time.perf_counter() - started, 2)
        report("CLIP", out=str(out), model=loaded, seconds=job["seconds"], took_s=took,
               peak=round(peak, 3))
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
