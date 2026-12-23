"""Beat number <-> track time. Beat numbers are floats: 12.5 is halfway between beats 12 and 13."""

from __future__ import annotations

from bisect import bisect_right

import numpy as np

from dj.contracts import Analysis

BAR = 4  # beats


class Grid:
    def __init__(self, beats: list[float], downbeats: list[float], bpm: float) -> None:
        self.beats = np.asarray(beats, dtype=np.float64)
        if len(self.beats) < 2:
            self.beats = np.arange(2) * 60.0 / bpm
        self._numbers = np.arange(len(self.beats), dtype=np.float64)
        # Median of the ends, so one bad beat can't tilt the extrapolation.
        gaps = np.diff(self.beats)
        self._head, self._tail = float(np.median(gaps[:16])), float(np.median(gaps[-16:]))
        nearest = np.abs(self.beats[:, None] - np.asarray(downbeats)[None, :]).argmin(axis=0)
        self.downbeats: list[int] = sorted({int(i) for i in nearest}) or [0]

    @classmethod
    def of(cls, analysis: Analysis) -> Grid:
        return cls(analysis.beats, analysis.downbeats, analysis.bpm)

    def time_at(self, beat: float) -> float:
        last = len(self.beats) - 1
        if beat < 0:
            return float(self.beats[0] + beat * self._head)
        if beat > last:
            return float(self.beats[-1] + (beat - last) * self._tail)
        return float(np.interp(beat, self._numbers, self.beats))

    def beat_at(self, time: float) -> float:
        if time < self.beats[0]:
            return float((time - self.beats[0]) / self._head)
        if time > self.beats[-1]:
            return float(len(self.beats) - 1 + (time - self.beats[-1]) / self._tail)
        return float(np.interp(time, self.beats, self._numbers))

    def bar_position(self, beat: float) -> float:
        """0..4: how far into its bar this beat number is."""
        i = bisect_right(self.downbeats, beat) - 1
        start = self.downbeats[max(i, 0)]
        return (beat - start) % BAR

    def bar_index(self, beat: float) -> int:
        return max(0, bisect_right(self.downbeats, beat) - 1)

    def bpm_between(self, first: float, last: float) -> float:
        """Tempo of the straight line through the beats in this range."""
        index = np.arange(max(0, int(np.floor(first))), min(len(self.beats), int(np.ceil(last)) + 1))
        if len(index) < 4:
            return 60.0 / float(np.median(np.diff(self.beats)))
        return 60.0 / float(np.polyfit(index, self.beats[index], 1)[0])

    def wobble_s(self, first: float, last: float) -> float:
        """Largest distance of a beat in this range from that line. Small means safe to beatmatch."""
        index = np.arange(max(0, int(np.floor(first))), min(len(self.beats), int(np.ceil(last)) + 1))
        if len(index) < 4:
            return 0.0
        times = self.beats[index]
        return float(np.abs(times - np.polyval(np.polyfit(index, times, 1), index)).max())
