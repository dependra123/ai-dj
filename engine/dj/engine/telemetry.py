"""Numbers for the visualizer, worked out from the frames being handed to the sound card."""

from __future__ import annotations

import numpy as np

from dj.engine.dsp import SR

SIZE = 2048
BANDS = 16
FLOOR_DB, RANGE_DB = -62.0, 62.0


class Analyser:
    """One FFT per call. bands, bass, mid, high, rms and onset are all 0..1."""

    def __init__(self) -> None:
        hz = np.fft.rfftfreq(SIZE, 1 / SR)
        self._window = np.hanning(SIZE).astype(np.float32)
        edges = np.geomspace(30, 16_000, BANDS + 1)
        weights = np.zeros((BANDS, len(hz)))
        for band in range(BANDS):
            low, high = edges[band], edges[band + 1]
            inside = (hz >= low) & (hz < high)
            if inside.sum() < 2:  # the lowest bands are narrower than one FFT bin
                centre = np.sqrt(low * high)
                inside = np.zeros(len(hz))
                right = int(np.searchsorted(hz, centre))
                share = (centre - hz[right - 1]) / (hz[right] - hz[right - 1])
                inside[right - 1], inside[right] = 1 - share, share
            weights[band] = inside
        self._weights = weights
        # Music falls off towards the top, so lift each band by 3 dB an octave to use the whole range.
        self._tilt = 3.0 * np.log2(np.sqrt(edges[:-1] * edges[1:]) / 60)
        self._scale = 4 / (self._window.sum() ** 2)
        self._groups = [(hz >= a) & (hz < b) for a, b in ((30, 150), (150, 2_500), (2_500, 16_000))]
        self._heard = (hz >= 30) & (hz < 16_000)
        self._last = np.zeros(int(self._heard.sum()))
        self._flux_peak = 0.0

    def run(self, frames: np.ndarray) -> dict[str, list[float] | float]:
        mono = frames.mean(axis=1)
        power = np.abs(np.fft.rfft(mono * self._window)) ** 2 * self._scale
        bands = self._level(self._weights @ power, self._tilt)
        bass, mid, high = (
            float(self._level(power[group].sum(), tilt))
            for group, tilt in zip(self._groups, (-6.0, 0.0, 6.0), strict=True)
        )
        rms = float(np.sqrt(np.mean(mono**2)))
        # Compressing first makes a hi-hat count next to a kick.
        shape = np.log1p(1000 * np.sqrt(power[self._heard]))
        flux = float(np.maximum(shape - self._last, 0).mean())
        self._last = shape
        self._flux_peak = max(flux, self._flux_peak * 0.997, 0.05)  # falls by half in about 4 s
        return {
            "bands": [round(float(v), 4) for v in bands],
            "bass": round(bass, 4),
            "mid": round(mid, 4),
            "high": round(high, 4),
            "rms": round(min(1.0, rms * 2.5), 4),
            "onset": round((flux / self._flux_peak) ** 1.5, 4),
        }

    @staticmethod
    def _level(power: np.ndarray, tilt: np.ndarray | float) -> np.ndarray:
        db = 10 * np.log10(np.asarray(power) + 1e-12) + tilt
        return np.clip((db - FLOOR_DB) / RANGE_DB, 0, 1)
