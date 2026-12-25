"""Spicy and wild transitions. Job H.

base.py says how a move is chosen, stored and replayed; rules.py checks any plan against docs/MIX-FEEDBACK.md.
`enable(name, False)` switches a move off: it stays registered, but its fit is 0, so the chaos dial skips it.
New ideas start that way (`enabled = False`) until the listener says yes.
"""

from dj.engine.transitions import REGISTRY, register
from dj.engine.transitions.wild.base import WildMove
from dj.engine.transitions.wild.blends import (
    AcapellaOverBeat,
    DoubleDrop,
    IntroLoop,
    LineTrade,
    MelodyJoin,
    SameSongSwitch,
    VocalHandover,
)
from dj.engine.transitions.wild.flips import DembowFlip, HouseFlip, JerseyFlip
from dj.engine.transitions.wild.hand import Argument, CallAndResponse, TempoPivot
from dj.engine.transitions.wild.sample16 import BeatJuggle, GearShift, SpokenTag, VoiceBridge
from dj.engine.transitions.wild.tricks import (
    BackspinMove,
    BeatRepeat,
    FakeDrop,
    ReverseSwellMove,
    Stutter,
    TempoJump,
    TitleEcho,
    TonePlay,
    VinylBrake,
)

PORTS: tuple[WildMove, ...] = (
    CallAndResponse(), TempoPivot(), BeatJuggle(), VoiceBridge(), SpokenTag(), GearShift(), Argument(),
)

MOVES: tuple[WildMove, ...] = (
    # approved by ear
    AcapellaOverBeat(), VocalHandover(), LineTrade(), MelodyJoin(), TitleEcho(), BeatRepeat(), FakeDrop(),
    ReverseSwellMove(), TonePlay(), JerseyFlip(), DembowFlip(), HouseFlip(),
    # from the job's spec, not heard yet
    IntroLoop(), BackspinMove(), VinylBrake(), Stutter(), SameSongSwitch(), DoubleDrop(), TempoJump(),
    *PORTS,
)  # fmt: skip
for _move in MOVES:
    register(_move)


def enable(name: str, on: bool = True) -> None:
    """Let the chaos dial pick this move, or not."""
    move = REGISTRY[name]
    if not isinstance(move, WildMove):
        raise ValueError(f"{name} is not a wild move")
    move.enabled = on
