"""Running tools/sa3 (its own environment, its own torch) as a subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from dj.config import REPO_DIR

TOOL_DIR = REPO_DIR / "tools" / "sa3"
# Not a DJ_ name: those are read only by dj.config, which has no field for this yet.
PYTHON_SETTING = "SA3_PYTHON"


@dataclass
class Job:
    model: str  # "sfx" or "music"
    prompt: str
    seconds: float
    seed: int
    out: str


def sa3_python(override: Path | None = None) -> Path:
    """The interpreter of the Stable Audio 3 environment: argument, then SA3_PYTHON, then tools/sa3."""
    chosen = override or os.environ.get(PYTHON_SETTING) or TOOL_DIR / ".venv" / "Scripts" / "python.exe"
    path = Path(chosen)
    if not path.is_file():
        raise FileNotFoundError(f"No Stable Audio 3 environment at {path}. Set {PYTHON_SETTING} to its "
                                "python.exe (see tools/sa3/README.md).")
    return path


def run_batch(
    jobs: list[Job], work_dir: Path, *, python: Path | None = None, threads: int = 4,
    log: Callable[[str], None] = print,
) -> int:
    """Make every job's WAV in one process. Returns the exit code; finished clips stay either way."""
    interpreter = sa3_python(python)
    work_dir.mkdir(parents=True, exist_ok=True)
    job_file = work_dir / "jobs.json"
    job_file.write_text(json.dumps([asdict(j) for j in jobs], indent=2), encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(TOOL_DIR), PYTHONUTF8="1", HF_HUB_OFFLINE="1")
    flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
    done = 0
    with open(work_dir / "generator.log", "a", encoding="utf-8") as errors:
        process = subprocess.Popen(
            [str(interpreter), "-m", "sa3.batch", str(job_file), "--threads", str(threads)],
            env=env, stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8",
            errors="replace", creationflags=flags,
        )
        try:
            assert process.stdout is not None
            for line in process.stdout:
                kind, _, rest = line.strip().partition(" ")
                if kind not in ("LOAD", "CLIP", "FAIL"):
                    continue
                info = json.loads(rest)
                if kind == "LOAD":
                    log(f"loaded {info['model']} model in {info['took_s']} s")
                    continue
                done += 1
                name = Path(info["out"]).stem
                detail = info["error"] if kind == "FAIL" else f"{info['took_s']} s, raw peak {info['peak']}"
                log(f"[{done}/{len(jobs)}] {'FAILED' if kind == 'FAIL' else 'made'} {name}: {detail}")
            return process.wait()
        finally:
            if process.poll() is None:
                process.terminate()
