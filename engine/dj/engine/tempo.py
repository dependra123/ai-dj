"""Plan time: beats <-> seconds under a tempo that is constant or ramps."""

from __future__ import annotations

import math


class TempoMap:
    """BPM given at some beats, linear in between, constant outside. Beat 0 is 0 seconds."""

    def __init__(self, points: list[tuple[float, float]]) -> None:
        self.points = sorted(points, key=lambda point: point[0])
        self._seconds = [0.0]
        for (b0, t0), (b1, t1) in zip(self.points, self.points[1:], strict=False):
            self._seconds.append(self._seconds[-1] + self._span(b0, t0, b1, t1, b1))
        self._zero = 0.0
        self._zero = self.seconds(0.0)

    @staticmethod
    def _span(b0: float, t0: float, b1: float, t1: float, beat: float) -> float:
        slope = (t1 - t0) / (b1 - b0) if b1 > b0 else 0.0
        if abs(slope) < 1e-12:
            return (beat - b0) * 60 / t0
        return 60 / slope * math.log((t0 + slope * (beat - b0)) / t0)

    def _segment(self, beat: float) -> int:
        i = 0
        while i + 2 < len(self.points) and beat >= self.points[i + 1][0]:
            i += 1
        return i

    def bpm(self, beat: float) -> float:
        points = self.points
        if beat <= points[0][0]:
            return points[0][1]
        if beat >= points[-1][0]:
            return points[-1][1]
        (b0, t0), (b1, t1) = points[(i := self._segment(beat))], points[i + 1]
        return t0 + (t1 - t0) * (beat - b0) / (b1 - b0) if b1 > b0 else t1

    def bpm_after(self, beat: float) -> float:
        """The tempo just after `beat`. Differs from bpm_before where the tempo steps."""
        i = sum(at <= beat for at, _ in self.points) - 1
        return self.points[0][1] if i < 0 else self._between(i, beat)

    def bpm_before(self, beat: float) -> float:
        i = sum(at < beat for at, _ in self.points) - 1
        return self.points[0][1] if i < 0 else self._between(i, beat)

    def _between(self, i: int, beat: float) -> float:
        (b0, t0), (b1, t1) = self.points[i], self.points[min(i + 1, len(self.points) - 1)]
        return t0 + (t1 - t0) * (beat - b0) / (b1 - b0) if b1 > b0 else t0

    def seconds(self, beat: float) -> float:
        points = self.points
        if beat <= points[0][0]:
            return (beat - points[0][0]) * 60 / points[0][1] - self._zero
        if beat >= points[-1][0]:
            return self._seconds[-1] + (beat - points[-1][0]) * 60 / points[-1][1] - self._zero
        i = self._segment(beat)
        (b0, t0), (b1, t1) = points[i], points[i + 1]
        return self._seconds[i] + self._span(b0, t0, b1, t1, beat) - self._zero

    def beat(self, seconds: float) -> float:
        points = self.points
        at = seconds + self._zero
        if at <= 0:
            return points[0][0] + at * points[0][1] / 60
        if at >= self._seconds[-1]:
            return points[-1][0] + (at - self._seconds[-1]) * points[-1][1] / 60
        i = 0
        while at >= self._seconds[i + 1]:
            i += 1
        (b0, t0), (b1, t1) = points[i], points[i + 1]
        slope = (t1 - t0) / (b1 - b0)
        left = at - self._seconds[i]
        if abs(slope) < 1e-12:
            return b0 + left * t0 / 60
        return b0 + t0 * (math.exp(slope * left / 60) - 1) / slope
