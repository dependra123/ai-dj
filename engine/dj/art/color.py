"""sRGB <-> OKLab (Björn Ottosson's matrices) and the contrast guard."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

Floats = NDArray[np.float64]

MIN_LINE_L = 0.72  # line and glow colours on the dark background

_RGB_TO_LMS = np.array(
    [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]
)
_LMS_TO_LAB = np.array(
    [
        [0.2104542553, 0.7936177850, -0.0040720468],
        [1.9779984951, -2.4285922050, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.8086757660],
    ]
)
_LAB_TO_LMS = np.linalg.inv(_LMS_TO_LAB)
_LMS_TO_RGB = np.linalg.inv(_RGB_TO_LMS)


def rgb_to_oklab(rgb: Floats) -> Floats:
    """rgb in 0..1, any shape ending in 3."""
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    lab: Floats = np.cbrt(linear @ _RGB_TO_LMS.T) @ _LMS_TO_LAB.T
    return lab


def _linear_rgb(lab: Floats) -> Floats:
    lms: Floats = lab @ _LAB_TO_LMS.T
    return np.asarray(lms**3 @ _LMS_TO_RGB.T, dtype=np.float64)


def _in_gamut(lab: Floats) -> bool:
    rgb = _linear_rgb(lab)
    return bool(rgb.min() >= -1e-4 and rgb.max() <= 1 + 1e-4)


def fit_gamut(lab: Floats) -> Floats:
    """Keep L and hue; reduce chroma until the colour exists in sRGB."""
    lightness = float(np.clip(lab[0], 0.0, 1.0))
    full = np.array([lightness, lab[1], lab[2]])
    if _in_gamut(full):
        return full
    low, high = 0.0, 1.0
    for _ in range(24):
        middle = (low + high) / 2
        if _in_gamut(np.array([lightness, lab[1] * middle, lab[2] * middle])):
            low = middle
        else:
            high = middle
    return np.array([lightness, lab[1] * low, lab[2] * low])


def guard(lab: Floats) -> Floats:
    """The contrast guard: raise L to the minimum, keep hue, stay in gamut.

    The minimum holds for the 8-bit hex too, so L is nudged up when rounding would drop under it.
    """
    lightness = max(float(lab[0]), MIN_LINE_L)
    while True:
        result = fit_gamut(np.array([lightness, lab[1], lab[2]]))
        if from_hex(to_hex(result))[0] >= MIN_LINE_L or lightness >= 1.0:
            return result
        lightness += 0.001


def vivid_at_hue(lab: Floats, degrees: float) -> Floats:
    """The same colour at another hue, with the same chroma so every hue looks as strong.

    sRGB can't hold one chroma at one lightness all round the wheel, so L moves as little as it
    must (never under the contrast minimum). Falls back to less chroma if no L can hold it.
    """
    lightness, size = float(lab[0]), float(chroma(lab))
    angle = np.radians(degrees)
    a, b = size * np.cos(angle), size * np.sin(angle)
    for step in range(300):
        for candidate in (lightness - step * 0.001, lightness + step * 0.001):
            colour = np.array([candidate, a, b])
            if MIN_LINE_L <= candidate <= 1.0 and _in_gamut(colour):
                return guard(colour)
    return guard(np.array([lightness, a, b]))


def to_hex(lab: Floats) -> str:
    linear = np.clip(_linear_rgb(lab), 0.0, 1.0)
    rgb = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
    return "#" + "".join(f"{int(round(float(v) * 255)):02X}" for v in np.clip(rgb, 0.0, 1.0))


def from_hex(text: str) -> Floats:
    return rgb_to_oklab(np.array([int(text[i : i + 2], 16) / 255 for i in (1, 3, 5)]))


def chroma(lab: Floats) -> Floats:
    result: Floats = np.hypot(lab[..., 1], lab[..., 2])
    return result


def hue_deg(lab: Floats) -> Floats:
    result: Floats = np.degrees(np.arctan2(lab[..., 2], lab[..., 1])) % 360
    return result
