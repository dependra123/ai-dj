"""Camelot arithmetic: which keys sit together. Nothing here shifts one to fit: forced pairs sound forced."""

from __future__ import annotations

MINOR = (0, 2, 3, 5, 7, 8, 10)
MAJOR = (0, 2, 4, 5, 7, 9, 11)


def _split(camelot: str) -> tuple[int, str]:
    return int(camelot[:-1]), camelot[-1].upper()


def root(camelot: str) -> int:
    """Pitch class of the tonic, 0 = C."""
    number, letter = _split(camelot)
    return ((9 if letter == "A" else 0) + 7 * (number - 8)) % 12


def scale(camelot: str) -> frozenset[int]:
    steps = MINOR if camelot[-1].upper() == "A" else MAJOR
    return frozenset((root(camelot) + step) % 12 for step in steps)


def clash(first: str, second: str) -> int:
    """0 the same or relative key, 1 a neighbour, 2 a neighbour that also changes mode, 3 clashing."""
    (a, x), (b, y) = _split(first), _split(second)
    steps = min((a - b) % 12, (b - a) % 12)
    return 0 if steps == 0 else 3 if steps > 1 else 1 if x == y else 2


def kick_hz(camelot: str) -> float:
    """The tonic in the octave a club kick lives in, 46 to 87 Hz."""
    return float(46.25 * 2 ** (((root(camelot) - 6) % 12) / 12))
