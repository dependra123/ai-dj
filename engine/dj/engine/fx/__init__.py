"""Audio functions for transitions: `fn(audio, FxContext) -> audio`, used as Clip.fn.

They are frozen dataclasses with plain fields, so a move can be written down as settings and replayed. None of
them keeps state, and any noise comes from FxContext.seed: the same input always gives the same samples.
pieces.py wraps the common ones as ready-made clips with their `fx` events.
"""

from dj.engine.fx.beats import ChopBeats, Pump
from dj.engine.fx.drums import Groove, SnareBuild
from dj.engine.fx.space import ReverseSwell
from dj.engine.fx.tone import HeldNote, ToneLead
from dj.engine.fx.turntable import Backspin, Brake

__all__ = [
    "Backspin", "Brake", "ChopBeats", "Groove", "HeldNote", "Pump", "ReverseSwell", "SnareBuild",
    "ToneLead",
]  # fmt: skip
