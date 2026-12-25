"""Build the offline listening lab. No audio is copied."""
import argparse
import json
import math
import re
import subprocess
import sys
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def default_folder():
    if (ROOT / ".git").is_file():
        common = subprocess.check_output(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=ROOT, text=True,
        ).strip()
        return Path(common).parent / "out"
    return ROOT / "out"


def waveform(path):
    try:
        import soundfile
        import numpy as np
    except ImportError:
        with wave.open(str(path)) as audio:
            frames = audio.getnframes()
            width = audio.getsampwidth()
            step = max(1, math.ceil(frames / 1600))
            peaks = []
            for _ in range(0, frames, step):
                # Most significant byte of every channel, unsigned for PCM8.
                high = audio.readframes(step)[width - 1::width]
                if width > 1:
                    high = high.translate(bytes(i ^ 128 for i in range(256)))
                peaks.append(max(128 - min(high), max(high) - 128))
            return frames / audio.getframerate(), peaks
    with soundfile.SoundFile(path) as audio:
        step = max(1, math.ceil(len(audio) / 1600))
        peaks = [round(128 * min(1, np.abs(block).max()))
                 for block in audio.blocks(blocksize=step, dtype="float32")]
        return len(audio) / audio.samplerate, peaks


def seconds(value):
    total = 0
    for part in str(value).strip().rstrip("s").split(":"):
        total = total * 60 + float(part)
    return total


def log_marks(lines, number=None):
    active = number is None
    for line in lines:
        if number is not None and line.startswith("##"):
            heading = re.match(r"#+ Sample (\d+)\b", line, re.I)
            active = bool(heading and int(heading[1]) == number)
        if not active:
            continue
        match = re.match(r"^\s*\|?\s*((?:\d+:)?\d+:\d{2}(?:\.\d+)?"
                         r"(?:,\s*\d+:\d{2})*)\s*(?:\||-|\s)\s*([^|]+)", line)
        if match:
            for stamp in match[1].split(","):
                yield seconds(stamp), match[2].strip()


def json_marks(data):
    if isinstance(data, list):
        for row in data:
            yield from json_marks(row)
    elif isinstance(data, dict):
        for key in ("transitions", "markers", "events", "moves", "changes", "timeline", "clips"):
            if key in data:
                yield from json_marks(data[key])
        name = next((data[k] for k in ("move", "transition", "name", "label", "trick")
                     if isinstance(data.get(k), str)), None)
        if name:
            for key in ("time", "time_s", "at_s", "start_s", "timestamp", "at", "start", "t", "sec", "seconds"):
                if key in data:
                    try:
                        yield seconds(data[key]), name
                        break
                    except ValueError:
                        continue


def markers(path, relative, duration, log):
    def valid(rows):
        return sorted(set((t, name) for t, name in rows if 0 <= t <= duration))

    for suffix in (".json", ".wav.json", ".log", ".txt", ".md"):
        source = path.with_suffix(suffix)
        if not source.is_file():
            continue
        try:
            content = source.read_text(encoding="utf-8-sig")
            marks = valid(json_marks(json.loads(content)) if suffix.endswith("json")
                          else log_marks(content.splitlines()))
            if marks:
                return marks
        except (OSError, ValueError) as error:
            print(source, error, file=sys.stderr)
    sample = re.search(r"sample[ _#-]*(\d+)", relative, re.I)
    if sample:
        return valid(log_marks(log, int(sample[1])))
    return []


def build(folder, destination):
    log = (ROOT / "docs/MIX-LOG.md").read_text(encoding="utf-8").splitlines()
    samples = []
    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() != ".wav" or not path.is_file():
            continue
        name = path.relative_to(folder).as_posix()
        try:
            duration, peaks = waveform(path)
        except (OSError, RuntimeError, ValueError, wave.Error, EOFError) as error:
            print(name, error, file=sys.stderr)
            continue
        if duration:
            samples.append(dict(sample=name, url=path.as_uri(), duration=duration,
                                peaks=peaks, marks=markers(path, name, duration, log)))
    if not samples:
        raise SystemExit("No readable WAVs found")
    template = (HERE / "lab.html").read_text(encoding="utf-8")
    payload = json.dumps(samples).replace("<", r"\u003c")
    destination.write_text(template.replace("/*DATA*/", payload), encoding="utf-8")
    print(destination, len(samples), "samples")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    build((parser.parse_args().out or default_folder()).resolve(), HERE / "index.html")
