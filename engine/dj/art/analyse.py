"""Palette roles and vibe numbers from a decoded cover. Follows docs/VISUALIZER.md."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image

from dj.art.color import (
    MIN_LINE_L,
    Floats,
    chroma,
    fit_gamut,
    from_hex,
    guard,
    hue_deg,
    rgb_to_oklab,
    to_hex,
    vivid_at_hue,
)
from dj.contracts import PaletteColor, Vibe

SIZE = 128
K = 6
SEED = 0
MONO_CHROMA = 0.04
HUE_APART = 40.0
TINT_CHROMA = 0.08  # a pixel this colourful is "clearly coloured"
TINT_SHARE = 0.005  # and this many of them decide a black-and-white cover's tint
SHADOW_MAX_L = 0.18
SAME_COLOUR = 0.04  # OKLab distance below which edge and core look alike

ROLES = ("core", "edge", "glow", "accent", "shadow")
DEFAULT_HEX = {
    "core": "#5FD6E6",
    "edge": "#D8FBFF",
    "glow": "#7FE9F5",
    "accent": "#A9F3FF",
    "shadow": "#0B1E24",
}
# Calm, cool and fairly smooth, like the reference orb.
DEFAULT_VIBE = Vibe(brightness=0.5, saturation=0.5, warmth=0.0, contrast=0.5, texture=0.3)


@dataclass(frozen=True)
class Cluster:
    lab: Floats
    weight: float


def _color(role: str, lab: Floats, weight: float, hex_text: str | None = None) -> PaletteColor:
    return PaletteColor(
        role=role,  # type: ignore[arg-type]
        hex=hex_text or to_hex(lab),
        oklab=[round(float(v), 4) for v in lab],
        weight=round(min(max(weight, 0.0), 1.0), 4),
    )


def default_colors() -> list[PaletteColor]:
    return [_color(role, from_hex(DEFAULT_HEX[role]), 0.2, DEFAULT_HEX[role]) for role in ROLES]


def pixels(image: Image.Image) -> Floats:
    """The cover at 128 px on its longest side, as an (h, w, 3) OKLab array."""
    small = image.convert("RGB")
    small.thumbnail((SIZE, SIZE), Image.Resampling.BOX)
    return rgb_to_oklab(np.asarray(small, dtype=np.float64) / 255.0)


def kmeans(points: Floats, k: int = K, seed: int = SEED) -> list[Cluster]:
    """k-means++ start, fixed seed. Fewer than k colours gives fewer clusters."""
    rng = np.random.default_rng(seed)
    centres = [points[rng.integers(len(points))]]
    distance = ((points - centres[0]) ** 2).sum(axis=1)
    while len(centres) < k and distance.max() > 1e-8:
        centres.append(points[rng.choice(len(points), p=distance / distance.sum())])
        distance = np.minimum(distance, ((points - centres[-1]) ** 2).sum(axis=1))
    middle = np.array(centres)

    labels = np.full(len(points), -1)
    for _ in range(50):
        new = ((points[:, None, :] - middle[None, :, :]) ** 2).sum(axis=2).argmin(axis=1)
        if np.array_equal(new, labels):
            break
        labels = new
        for i in range(len(middle)):
            if (labels == i).any():
                middle[i] = points[labels == i].mean(axis=0)

    counts = np.bincount(labels, minlength=len(middle))
    return [Cluster(middle[i].copy(), counts[i] / len(points)) for i in range(len(middle)) if counts[i]]


def _is_extreme(cluster: Cluster) -> bool:
    return bool(cluster.lab[0] < 0.12 or cluster.lab[0] > 0.96)


def _hue_gap(a: Floats, b: Floats) -> float:
    gap = abs(float(hue_deg(a)) - float(hue_deg(b))) % 360
    return min(gap, 360 - gap)


def _rotate(lab: Floats, degrees: float) -> Floats:
    angle = np.radians(float(hue_deg(lab)) + degrees)
    size = float(chroma(lab))
    return np.array([lab[0], size * np.cos(angle), size * np.sin(angle)])


def _shadow(cluster: Cluster) -> PaletteColor:
    lab = cluster.lab
    capped = fit_gamut(np.array([min(float(lab[0]), SHADOW_MAX_L), lab[1], lab[2]]))
    return _color("shadow", capped, cluster.weight)


def id_hue(track_id: str) -> float:
    """A hue that is this track's for good. Ids are sha1 prefixes, so they spread evenly."""
    return int(track_id, 16) / 16**16 * 360


def accent_hue(lab: Floats) -> float | None:
    """The dominant hue of the clearly coloured pixels, if there are enough of them."""
    coloured = lab[chroma(lab) > TINT_CHROMA]
    if len(coloured) < TINT_SHARE * lab[..., 0].size:
        return None
    hues = hue_deg(coloured)
    # The busiest 30 degree window, then the mean hue inside it.
    near = np.abs((hues[None, :] - np.arange(0, 360, 5)[:, None] + 180) % 360 - 180) <= 15
    best = coloured[near[(near * chroma(coloured)).sum(axis=1).argmax()]]
    return float(hue_deg(best.mean(axis=0)))


def _monochrome(clusters: list[Cluster], hue: float) -> list[PaletteColor]:
    """The default palette turned so its core sits at `hue`, over the cover's own darkest tone."""
    turn = hue - float(hue_deg(from_hex(DEFAULT_HEX["core"])))
    colors = []
    for role in ("core", "edge", "glow", "accent"):
        lab = from_hex(DEFAULT_HEX[role])
        colors.append(_color(role, vivid_at_hue(lab, float(hue_deg(lab)) + turn), 0.2))
    return [*colors, _shadow(min(clusters, key=lambda c: float(c.lab[0])))]


def roles(clusters: list[Cluster], mono_hue: float) -> tuple[list[PaletteColor], bool]:
    """The five role colours in ROLES order, and whether the cover is monochrome."""
    # Near-black and near-white only count when they are most of the picture.
    kept = [c for c in clusters if not _is_extreme(c) or c.weight > 0.6] or clusters
    if max(float(chroma(c.lab)) for c in kept) < MONO_CHROMA:
        return _monochrome(kept, mono_hue), True

    dominant = next((c for c in kept if _is_extreme(c) and c.weight > 0.6), None)
    ranked = sorted(
        (c for c in kept if c is not dominant),
        key=lambda c: float(chroma(c.lab)) * c.weight**0.5,
        reverse=True,
    ) or list(kept)

    core = ranked[0]
    core_lab = guard(core.lab)
    if dominant is not None and dominant.lab[0] > 0.5:
        edge = dominant
    else:
        # Ties at the minimum go to the colour that started lighter, not to hex rounding.
        edge = max(ranked[:3], key=lambda c: (max(float(c.lab[0]), MIN_LINE_L), float(c.lab[0])))
    edge_lab = guard(edge.lab)
    if float(np.linalg.norm(edge_lab - core_lab)) < SAME_COLOUR:
        # The guard can lift both to the same colour; the rim has to stand out from the body.
        lifted = max(float(edge_lab[0]), min(float(core_lab[0]) + 0.12, 0.96))
        edge_lab = guard(np.array([lifted, edge_lab[1], edge_lab[2]]))

    second = next(
        (
            c
            for c in ranked[1:]
            if float(chroma(c.lab)) >= MONO_CHROMA and _hue_gap(c.lab, core.lab) >= HUE_APART
        ),
        None,
    )
    glow_lab = guard(second.lab) if second else guard(_rotate(core_lab, 20.0))

    used = [core, edge] + ([second] if second else [])
    left = [c for c in kept if all(c is not u for u in used)] or kept
    accent = max(left, key=lambda c: float(chroma(c.lab)))

    colors = [
        _color("core", core_lab, core.weight),
        _color("edge", edge_lab, edge.weight),
        _color("glow", glow_lab, (second or core).weight),
        _color("accent", guard(accent.lab), accent.weight),
        _shadow(min(kept, key=lambda c: float(c.lab[0]))),
    ]
    return colors, False


def warm_share(lab: Floats) -> float:
    """Share of pixels that are red, orange or yellow. Greys have no hue, so they don't count."""
    hue = hue_deg(lab)
    return float(((chroma(lab) > 0.02) & (hue >= 10) & (hue <= 115)).mean())


def edge_density(lightness: Floats) -> float:
    """Share of pixels on a Sobel edge (a step of about 0.1 in L or more)."""
    p = np.pad(lightness, 1, mode="edge")
    across = (p[:-2, 2:] + 2 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[1:-1, :-2] + p[2:, :-2])
    down = (p[2:, :-2] + 2 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2 * p[:-2, 1:-1] + p[:-2, 2:])
    return float((np.hypot(across, down) > 0.4).mean())


def _unit(value: float) -> float:
    return round(min(max(value, 0.0), 1.0), 4)


def vibe(lab: Floats) -> Vibe:
    lightness = lab[..., 0]
    return Vibe(
        brightness=_unit(float(lightness.mean())),
        saturation=_unit(float(chroma(lab).mean()) / 0.25),
        warmth=_unit(warm_share(lab)),
        contrast=_unit(float(lightness.std()) / 0.3),
        texture=_unit(edge_density(lightness)),
    )


def analyse(image: Image.Image, track_id: str) -> tuple[list[PaletteColor], bool, Vibe]:
    lab = pixels(image)
    hue = accent_hue(lab)
    colors, mono = roles(kmeans(lab.reshape(-1, 3)), id_hue(track_id) if hue is None else hue)
    return colors, mono, vibe(lab)
