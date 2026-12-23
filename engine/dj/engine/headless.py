"""Run the live engine without the app: `python -m dj.engine.headless --minutes 30`.

By default nothing is audible. The null output runs the real render thread, ring buffer and callback at
real-time pace. `--output silent` opens the real WASAPI device and sends it zeros. Songs come from
DJ_TEST_AUDIO. Every frame that is played is also compared with the file it came from.
"""

from __future__ import annotations

import argparse
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from dj.config import load_config
from dj.engine.dsp import SR
from dj.engine.live import Engine
from dj.engine.mixer import Solo
from dj.engine.output import READ, NullOutput
from dj.engine.tracks import FolderTracks

log = logging.getLogger("dj.engine")
CHUNK = 4800


class Tap(threading.Thread):
    """Follows what was played through the ring. Checks it against the songs, and can record it."""

    def __init__(self, engine: Engine, wav: Path | None) -> None:
        super().__init__(daemon=True, name="tap")
        self.engine, self.wav = engine, wav
        self.checked = self.wrong = self.lost = self.blends = 0
        self.first_wrong: list[str] = []
        self.done = threading.Event()

    def run(self) -> None:
        at, block = 0, np.zeros((CHUNK, 2), np.float32)
        file = sf.SoundFile(str(self.wav), "w", SR, 2, "PCM_16") if self.wav else None
        ring = self.engine.ring
        while not self.done.is_set():
            if int(ring.head[READ]) < at + CHUNK:
                time.sleep(0.02)
                continue
            if ring.window(at, CHUNK, block):
                self._check(at, block)
                if file:
                    file.write(block)
            else:
                self.lost += 1
            at += CHUNK
        if file:
            file.close()

    def _check(self, at: int, block: np.ndarray) -> None:
        """Where one song plays alone and the limiter is at rest, output and file must be the same samples."""
        segment = self.engine.mixer.at(at)
        if not isinstance(segment, Solo) or at < segment.at + SR // 2:
            self.blends += 1
            return
        if (later := self.engine.mixer.at(at + CHUNK)) is not segment:
            self.blends += later is not None
            return
        source = segment.audio(at - SR, CHUNK + SR)
        if np.abs(source).max() > 0.89:
            return
        self.checked += 1
        if np.abs(source[SR:] - block).max() > 1e-3:
            self.wrong += 1
            self.first_wrong.append(f"{at / SR:.2f}s in {segment.song.track.title}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="dj.engine.headless")
    parser.add_argument("--minutes", type=float, default=1.0)
    parser.add_argument("--output", choices=["null", "silent", "wasapi"], default="null")
    parser.add_argument("--record", type=Path, help="also write what was played to this WAV")
    parser.add_argument("--report", type=Path, help="write the results as JSON")
    parser.add_argument("--skip-every", type=float, default=0, help="press skip this often, in seconds")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    config = load_config()
    engine = Engine(config, tracks=FolderTracks(config.test_audio), output=args.output, seed=7)
    counts: dict[str, int] = {}
    moves: dict[str, int] = {}
    gaps = {"last": 0.0, "worst": 0.0}

    def listen(event: Any) -> None:
        kind = event.root.type
        counts[kind] = counts.get(kind, 0) + 1
        if kind == "transition" and event.root.phase == "end":
            moves[event.root.name] = moves.get(event.root.name, 0) + 1
        if kind == "telemetry":
            now = time.perf_counter()
            gaps["worst"] = max(gaps["worst"], now - gaps["last"]) if gaps["last"] else 0.0
            gaps["last"] = now

    engine.subscribe(listen)
    tap = Tap(engine, args.record)
    engine.start()
    engine.play()
    tap.start()
    begin, cpu, last_skip = time.perf_counter(), time.process_time(), time.perf_counter()
    reported = begin
    while (now := time.perf_counter()) - begin < args.minutes * 60:
        time.sleep(0.25)
        if args.skip_every and now - last_skip > args.skip_every:
            last_skip = now
            engine.skip()
        if now - reported >= 30:
            reported = now
            log.info("%5.1f min %s", (now - begin) / 60, engine.stats())
    result: dict[str, Any] = {"wall_s": round(time.perf_counter() - begin, 1), **engine.stats()}
    result["cpu_percent_of_one_core"] = round(
        100 * (time.process_time() - cpu) / (time.perf_counter() - begin), 1
    )
    tap.done.set()
    tap.join(5)
    if isinstance(engine._output, NullOutput):
        result["null_worst_late_ms"] = round(engine._output.worst_late_s * 1000, 1)
    result |= {
        "telemetry_hz": round(counts.get("telemetry", 0) / result["wall_s"], 1),
        "telemetry_worst_gap_ms": round(gaps["worst"] * 1000, 1),
        "transitions": moves,
        "events": counts,
        "chunks_checked_against_files": tap.checked,
        "chunks_that_differ": tap.wrong,
        "first_differences": tap.first_wrong[:5],
        "tap_chunks_missed": tap.lost,
    }
    engine.stop()
    print(json.dumps(result, indent=2, ensure_ascii=True))
    if args.report:
        args.report.write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
