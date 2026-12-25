"""Compare new transition renders with the moments the user loved. See README.md."""

import argparse
import ast
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy.signal import butter, correlate, resample_poly, sosfiltfilt

HERE = Path(__file__).resolve().parent
SR = 48000

# Limits. A reference against itself measures 0 on all of them.
MIN_MATCH = 0.80  # waveform correlation of the whole window: less means it is not there
MIN_SLICE_MATCH = 0.80  # the same, for each half beat
MAX_SHIFT_MS = 10.0  # a half beat that arrives early or late
MAX_GAIN_DB = 3.0  # overall level, measured on the lows
MAX_BAND_DB = {"low": 2.5, "voice": 1.5, "high": 2.5}  # per beat, after the overall level
BANDS = {"low": (30.0, 200.0), "voice": (300.0, 3400.0), "high": (4000.0, 16000.0)}
EDGE_DB = 9.0  # a 10 ms block this far off ...
EDGE_BLOCKS = 3  # ... this many times in a row: a cut or a gap has moved
FLOOR_DB = -50.0

MOMENT_KEYS = ("moment_start_s", "moment_s", "moment_starts_s", "moment")


def load(path: Path) -> np.ndarray:
    audio, rate = sf.read(str(path), dtype="float64", always_2d=True)
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    if rate != SR:
        audio = resample_poly(audio, SR, rate, axis=0)
    return np.asarray(audio[:, :2])


def db(x: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(x)))) if x.size else 0.0
    return max(FLOOR_DB, 20 * float(np.log10(rms + 1e-12)))


def locate(part: np.ndarray, whole: np.ndarray) -> tuple[int, float]:
    """Best position of mono `part` in mono `whole` and its normalised correlation."""
    n = len(part)
    if len(whole) < n:
        return 0, 0.0
    dot = correlate(whole, part, mode="valid", method="fft")
    total = np.concatenate(([0.0], np.cumsum(np.square(whole))))
    energy = np.maximum(total[n:] - total[:-n], 0.0) * np.sum(np.square(part))
    score = np.where(energy > 1e-9, dot / np.sqrt(energy + 1e-20), 0.0)
    at = int(np.argmax(score))
    return at, float(score[at])


def compare(ref: np.ndarray, new: np.ndarray, bpm: float) -> dict[str, Any]:
    """`ref` is exactly the scored window; `new` is a whole render (both stereo, 48 kHz)."""
    at, match = locate(ref.mean(axis=1), new.mean(axis=1))
    result: dict[str, Any] = {"found_at_s": at / SR, "match": match, "fails": []}
    fails: list[str] = result["fails"]
    if match < MIN_MATCH:
        fails.append(f"moment not found (best match {match:.2f} < {MIN_MATCH})")
        return result
    cut = new[at : at + len(ref)]
    beat = SR * 60 / bpm
    end = len(ref) / SR

    # Timing and likeness, half beat by half beat, counted back from the window's end.
    half = round(beat / 2)
    reach = round(0.08 * SR)
    mono_ref, mono_new = ref.mean(axis=1), np.pad(new.mean(axis=1), reach)
    shift, worst = (0.0, 0.0), (1.0, 0.0)
    for stop in range(len(ref), half - 1, -half):
        start = stop - half
        piece = mono_ref[start:stop]
        if db(piece) <= -45:
            continue
        found, score = locate(piece, mono_new[at + start : at + stop + 2 * reach])
        ms = (found - reach) * 1000 / SR
        if score >= 0.5 and abs(ms) > abs(shift[0]):
            shift = (ms, start / SR)
        _, here = locate(piece, mono_new[at + start + reach : at + stop + reach])
        if here < worst[0]:
            worst = (here, start / SR)
    result.update(shift_ms=shift[0], slice_match=worst[0])
    if abs(shift[0]) > MAX_SHIFT_MS:
        fails.append(f"timing off {shift[0]:+.0f} ms at {shift[1]:.2f} of {end:.2f} s")
    if worst[0] < MIN_SLICE_MATCH:
        fails.append(f"different audio at {worst[1]:.2f} s (match {worst[0]:.2f})")

    # Level and spectrum, beat by beat.
    spans = [(max(0, round(stop - beat)), round(stop)) for stop in np.arange(len(ref), beat / 2, -beat)]
    diffs: dict[str, list[tuple[float, float]]] = {}
    for name, limits in BANDS.items():
        sos = butter(4, limits, "bandpass", fs=SR, output="sos")
        a, b = sosfiltfilt(sos, ref, axis=0), sosfiltfilt(sos, cut, axis=0)
        loud = db(a)
        diffs[name] = [
            (db(b[s:e]) - db(a[s:e]), s / SR)
            for s, e in spans
            if max(db(a[s:e]), db(b[s:e])) > max(-45.0, loud - 15)
        ]
    lows = [d for d, _ in diffs["low"]] or [d for d, _ in diffs["voice"]] or [db(cut) - db(ref)]
    gain = float(np.median(lows))
    result["gain_db"] = gain
    if abs(gain) > MAX_GAIN_DB:
        fails.append(f"overall level {gain:+.1f} dB")
    for name, values in diffs.items():
        off, when = max(((d - gain, t) for d, t in values), key=lambda v: abs(v[0]), default=(0.0, 0.0))
        result[f"{name}_db"] = off
        if abs(off) > MAX_BAND_DB[name]:
            what = "voice band" if name == "voice" else f"{name} band"
            fails.append(f"{what} {off:+.1f} dB at {when:.2f} s")

    # Where the cuts and gaps are, 10 ms at a time.
    block = SR // 100
    run = longest = 0
    where = 0.0
    for s in range(0, len(ref) - block + 1, block):
        off = abs(db(cut[s : s + block]) - gain - db(ref[s : s + block]))
        run = run + 1 if off > EDGE_DB else 0
        if run > longest:
            longest, where = run, (s - (run - 1) * block) / SR
    result["edge_ms"] = longest * 10
    if longest >= EDGE_BLOCKS:
        fails.append(f"a cut or gap moved: {longest * 10} ms differ from {where:.2f} s")
    return result


def specs() -> list[dict[str, Any]]:
    return list(json.loads((HERE / "specs.json").read_text(encoding="utf-8"))["references"])


def disabled(spec: dict[str, Any]) -> bool:
    """Whether the recipe planner has this reference's recipe or pair switched off (planner.DISABLED)."""
    path = HERE.parents[1] / "engine" / "recipes" / "planner.py"
    if not path.is_file():
        return False
    found = re.search(r"^DISABLED = (\{.*?^\})", path.read_text(encoding="utf-8"), re.M | re.S)
    off = ast.literal_eval(found[1]) if found else set()
    pair = spec.get("ids") or []
    return len(pair) == 2 and bool({(spec.get("recipe"), *pair), (spec.get("recipe"), "*", "*")} & off)


def moves() -> list[dict[str, Any]]:
    """Loved engine moves. Checked on their own (--moves), never as part of the recipe check."""
    return list(json.loads((HERE / "moves.json").read_text(encoding="utf-8"))["references"])


def default_source() -> Path:
    for root in HERE.parents:
        if (root / "logs" / "lab_recipes").is_dir():
            return root / "logs" / "lab_recipes"
    return Path("logs/lab_recipes")


def make_refs(
    source: Path, out: Path, write_hashes: bool = False, chosen: list[dict[str, Any]] | None = None
) -> None:
    """Cut each reference out of its source clip, with a bar of context on each side."""
    out.mkdir(parents=True, exist_ok=True)
    hashes_path = HERE / "refs.sha256.json"
    hashes = json.loads(hashes_path.read_text()) if hashes_path.exists() else {}
    for spec in specs() if chosen is None else chosen:
        folder = source.parent / spec["source"] if "source" in spec else source
        path = folder / f"{spec['clip']}.wav"
        info = sf.info(str(path))
        audio, rate = sf.read(str(path), dtype="int32", always_2d=True)
        context = 4 * 60 / spec["bpm"]
        first = max(0, round((spec["window_s"][0] - context) * rate))
        last = min(len(audio), round((spec["window_s"][1] + context) * rate))
        target = out / f"{spec['name']}.wav"
        sf.write(str(target), audio[first:last], rate, subtype=info.subtype)
        digest = hashlib.sha256(audio[first:last].tobytes()).hexdigest()
        if write_hashes:
            hashes[spec["name"]] = digest
        elif hashes.get(spec["name"]) != digest:
            target.unlink()
            raise SystemExit(f"{path} is not the clip the user rated (hash differs); reference not made.")
    if write_hashes:
        hashes_path.write_text(json.dumps(hashes, indent=2) + "\n", newline="\n")


def window(spec: dict[str, Any], refs: Path) -> np.ndarray:
    """The scored part of a reference WAV."""
    audio = load(refs / f"{spec['name']}.wav")
    start, stop = spec["window_s"]
    skip = start - max(0.0, start - 4 * 60 / spec["bpm"])
    return audio[round(skip * SR) : round((skip + stop - start) * SR)]


def plain(text: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def renders_for(spec: dict[str, Any], entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    for entry in entries:
        if plain(spec["recipe"]) not in plain(entry.get("recipe", "")) + plain(entry.get("file", "")):
            continue
        text = plain(entry.get("pair", "")) + " " + plain(entry.get("file", ""))
        if all(plain(s) in text for s in spec["songs"]) or all(plain(i) in text for i in spec["ids"]):
            found.append(entry)
    return found


def move_renders_for(spec: dict[str, Any], entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        e
        for e in entries
        if all(plain(s) in plain(e.get("pair", "")) + " " + plain(e.get("file", "")) for s in spec["songs"])
    ]


def check(folder: Path, refs: Path, engine_moves: bool = False) -> list[tuple[str, dict[str, Any]]]:
    index = folder / "list.json"
    if engine_moves and not index.exists():
        listed: Any = [{"file": p.name} for p in sorted(folder.glob("*.wav"))]
    else:
        listed = json.loads(index.read_text(encoding="utf-8-sig"))
    if isinstance(listed, dict):
        listed = next((v for v in listed.values() if isinstance(v, list)), [])
    match_renders = move_renders_for if engine_moves else renders_for
    out = []
    for spec in moves() if engine_moves else [s for s in specs() if not disabled(s)]:
        what = "move in this folder" if engine_moves else "recipe and pair in list.json"
        best: dict[str, Any] = {"fails": [f"no render for this {what}"]}
        for entry in match_renders(spec, listed):
            got = compare(window(spec, refs), load(folder / entry["file"]), spec["bpm"])
            got["file"] = entry["file"]
            moment = next((entry[k] for k in MOMENT_KEYS if isinstance(entry.get(k), int | float)), None)
            if moment is not None:
                got["after_moment_s"] = got["found_at_s"] - moment
            if "file" not in best or got["match"] > best["match"]:
                best = got
        out.append((spec["name"], best))
    return out


def line(name: str, r: dict[str, Any]) -> str:
    text = f"{'FAIL' if r['fails'] else 'PASS'} {name:<12}"
    if "match" in r:
        text += f" at {r['found_at_s']:.2f} s, match {r['match']:.3f}"
    if "shift_ms" in r:
        text += (
            f", shift {r['shift_ms']:+.1f} ms, gain {r['gain_db']:+.1f} dB, low {r['low_db']:+.1f},"
            f" voice {r['voice_db']:+.1f}, high {r['high_db']:+.1f} dB, edges {r['edge_ms']} ms"
        )
    if r["fails"]:
        text += "\n     " + "; ".join(r["fails"])
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("renders", nargs="?", type=Path, help="folder of new renders with list.json")
    ap.add_argument("--moves", action="store_true", help="check the loved engine moves, not the recipes")
    ap.add_argument("--refs", type=Path, default=HERE / "refs")
    ap.add_argument("--source", type=Path, default=default_source(), help="the rated clips")
    ap.add_argument("--make-refs", action="store_true", help="only (re)create the reference WAVs")
    ap.add_argument("--write-hashes", action="store_true", help="only when the user changes a reference")
    args = ap.parse_args(argv)
    chosen = moves() if args.moves else specs()
    missing = any(not (args.refs / f"{s['name']}.wav").exists() for s in chosen)
    if args.make_refs or args.write_hashes or missing:
        make_refs(args.source, args.refs, args.write_hashes, chosen)
    if args.renders is None:
        return 0
    results = check(args.renders, args.refs, args.moves)
    for spec in [] if args.moves else chosen:
        if disabled(spec):
            print(f"SKIP {spec['name']:<12} recipe switched off (planner.DISABLED)")
    for name, result in results:
        print(line(name, result))
    failed = sum(bool(r["fails"]) for _, r in results)
    print(f"{len(results) - failed}/{len(results)} golden moments passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
