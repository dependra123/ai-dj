"""Write the telemetry, now_playing and cover fixtures. Same output every run.

Run: uv run --project engine python scripts/make_fixtures.py
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from PIL import Image

from dj.config import REPO_DIR

OUT = REPO_DIR / "contracts" / "fixtures"
RATE, SECONDS, BPM = 60, 60, 120
LATENCY_MS = 40.0

DEFAULT = {"core": "#5FD6E6", "edge": "#D8FBFF", "glow": "#7FE9F5", "accent": "#A9F3FF", "shadow": "#0B1E24"}
IDS = ["a1" * 8, "b2" * 8, "c3" * 8]
ROLES = ("core", "edge", "glow", "accent", "shadow")

# (area share, colour) for each cover, drawn as flat blocks so the expected clusters are unambiguous.
COVERS = [
    [(0.46, "#1B0E09"), (0.24, "#D9481C"), (0.14, "#F2A33A"), (0.10, "#7A2E14"), (0.06, "#F6E3C5")],
    [(0.34, "#2A0A4A"), (0.28, "#A020F0"), (0.20, "#FF3FA4"), (0.12, "#4B2BD6"), (0.06, "#FFD1EC")],
    [(0.40, "#161616"), (0.25, "#5A5A5A"), (0.20, "#A8A8A8"), (0.15, "#EDEDED")],
]
TRACKS = [
    {
        "title": "Ember Street",
        "artist": "Fixture One",
        "bpm": 92.0,
        "camelot": "5A",
        "key": "C minor",
        "energy": 0.55,
    },
    {
        "title": "Neon Violet",
        "artist": "Fixture Two",
        "bpm": 140.0,
        "camelot": "9A",
        "key": "E minor",
        "energy": 0.85,
    },
    {
        "title": "Grey Area",
        "artist": "Fixture Three",
        "bpm": 84.0,
        "camelot": "2B",
        "key": "F# major",
        "energy": 0.35,
    },
]
PALETTES = [
    {"core": "#D9481C", "edge": "#F6E3C5", "glow": "#F2A33A", "accent": "#7A2E14", "shadow": "#1B0E09"},
    {"core": "#A020F0", "edge": "#FFD1EC", "glow": "#FF3FA4", "accent": "#4B2BD6", "shadow": "#1A0530"},
    {**DEFAULT, "shadow": "#121212"},
]
VIBES = [
    {"brightness": 0.36, "saturation": 0.42, "warmth": 0.92, "contrast": 0.72, "texture": 0.3},
    {"brightness": 0.46, "saturation": 0.86, "warmth": 0.1, "contrast": 0.66, "texture": 0.55},
    {"brightness": 0.47, "saturation": 0.0, "warmth": 0.0, "contrast": 0.8, "texture": 0.2},
]
WEIGHTS = {"core": 0.3, "edge": 0.1, "glow": 0.15, "accent": 0.1, "shadow": 0.35}


def srgb_to_oklab(hex_colour: str) -> list[float]:
    c = np.array([int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)])
    rgb = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m1 = [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]
    m2 = [
        [0.2104542553, 0.7936177850, -0.0040720468],
        [1.9779984951, -2.4285922050, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.8086757660],
    ]
    return (np.array(m2) @ np.cbrt(np.array(m1) @ rgb)).tolist()


def oklab_to_linear(lab: list[float]) -> np.ndarray:
    lightness, a, b = lab
    lms = np.array(
        [
            lightness + 0.3963377774 * a + 0.2158037573 * b,
            lightness - 0.1055613458 * a - 0.0638541728 * b,
            lightness - 0.0894841775 * a - 1.2914855480 * b,
        ]
    )
    m = [
        [4.0767416621, -3.3077115913, 0.2309699292],
        [-1.2684380046, 2.6097574011, -0.3413193965],
        [-0.0041960863, -0.7034186147, 1.7076147010],
    ]
    return np.array(m) @ lms**3


def guard(hex_colour: str) -> str:
    """Contrast guard from VISUALIZER.md: L >= 0.72, same hue, chroma reduced until it fits sRGB."""
    lab = srgb_to_oklab(hex_colour)
    if lab[0] >= 0.72:
        return hex_colour
    lab[0] = 0.725
    scale = 1.0
    while True:
        rgb = oklab_to_linear([lab[0], lab[1] * scale, lab[2] * scale])
        if (rgb >= -1e-6).all() and (rgb <= 1 + 1e-6).all():
            break
        scale -= 0.01
    rgb = np.clip(rgb, 0, 1)
    c = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - 0.055)
    return "#" + "".join(f"{round(float(v) * 255):02X}" for v in c)


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")


def covers() -> None:
    (OUT / "covers").mkdir(parents=True, exist_ok=True)
    for track, blocks in zip(IDS, COVERS, strict=True):
        image = np.zeros((512, 512, 3), dtype=np.uint8)
        top = 0.0
        for share, colour in blocks:
            rows = slice(round(top * 512), round((top + share) * 512))
            image[rows] = [int(colour[i : i + 2], 16) for i in (1, 3, 5)]
            top += share
        Image.fromarray(image).save(OUT / "covers" / f"{track}.png", optimize=True)


def now_playing() -> None:
    for i, (track_id, info) in enumerate(zip(IDS, TRACKS, strict=True)):
        colours = []
        for role in ROLES:
            value = PALETTES[i][role]
            if role in ("core", "edge", "glow"):
                value = guard(value)
            lab = [round(v, 4) for v in srgb_to_oklab(value)]
            colours.append({"hex": value, "oklab": lab, "weight": WEIGHTS[role], "role": role})
        duration = 180.0 + 15 * i
        event = {
            "type": "now_playing",
            "deck": "ab"[i % 2],
            "track": {
                "id": track_id,
                "path": f"C:\\Music\\Fixtures\\{info['title']}.mp3",
                "title": info["title"],
                "artist": info["artist"],
                "album": "Contract Fixtures",
                "duration_s": duration,
                "sample_rate": 48000,
                "added_at": "2026-12-22T00:00:00Z",
            },
            "analysis_summary": {
                "bpm": info["bpm"],
                "camelot": info["camelot"],
                "key_name": info["key"],
                "energy": info["energy"],
                "duration_s": duration,
                "bars": int(duration * float(info["bpm"]) / 240),
            },
            "palette": {"track_id": track_id, "version": 1, "colors": colours, "is_monochrome": i == 2},
            "vibe": VIBES[i],
            "cover_url": f"/tracks/{track_id}/cover",
        }
        write_json(OUT / f"now_playing_{i + 1}.json", event)


def telemetry() -> None:
    """A kick on every beat, hats on the off-beats, a 16-beat bass swap starting at 30 s."""
    rng = np.random.default_rng(120)
    beat_s = 60 / BPM
    centres = np.linspace(0, 1, 16)
    lines = []
    for n in range(RATE * SECONDS):
        t = n / RATE
        beat = int(t / beat_s + 1e-9)
        phase = min(1.0, max(0.0, t / beat_s - beat))
        since_hat = ((phase + 0.5) % 1.0) * beat_s
        kick = math.exp(-phase * beat_s / 0.09)
        hat = math.exp(-since_hat / 0.04)
        song = 0.45 + 0.35 * math.sin(math.pi * t / SECONDS)
        progress = (t - 30) / (16 * beat_s)
        mixing = 0 <= progress < 1
        bass = 0.12 + 0.85 * kick
        mid = 0.3 + 0.25 * math.sin(2 * math.pi * t / 4) * song + 0.1 * kick
        high = 0.1 + 0.55 * hat
        noise = rng.uniform(-0.03, 0.03, 16)
        bands = [
            bass * math.exp(-((c / 0.22) ** 2)) + mid * math.exp(-(((c - 0.5) / 0.22) ** 2))
            + high * math.exp(-(((c - 0.95) / 0.2) ** 2)) + e
            for c, e in zip(centres, noise, strict=True)
        ]  # fmt: skip

        def unit(value: float) -> float:
            return round(min(1.0, max(0.0, float(value))), 4)

        ms = round(t * 1000, 3)
        event = {
            "type": "telemetry",
            "engine_ms": ms,
            "audible_at_ms": round(ms + LATENCY_MS, 3),
            "bands": [unit(b) for b in bands],
            "bass": unit(bass),
            "mid": unit(mid),
            "high": unit(high),
            "rms": unit(0.25 + 0.35 * song + 0.2 * kick),
            "onset": unit(max(1 - phase * beat_s / 0.05, 0.45 * (1 - since_hat / 0.04))),
            "beat": {
                "index": beat,
                "phase": unit(phase),
                "bar_phase": unit((beat % 4 + phase) / 4),
                "is_downbeat": beat % 4 == 0,
                "is_phrase": beat % 32 == 0,
            },
            "bpm": BPM,
            "energy": unit(song),
            "crossfade": unit(progress),
            "transition": {"name": "bass_swap", "tier": "clean", "progress": unit(progress)}
            if mixing
            else None,
        }
        lines.append(json.dumps(event, separators=(",", ":")))
    (OUT / "telemetry_120bpm.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    covers()
    now_playing()
    telemetry()
    print("fixtures written")
