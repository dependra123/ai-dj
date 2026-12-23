"""The transition registry and the small language transitions are written in.

A transition is a pure function: `render(ctx)` looks at two songs and returns a RenderPlan that says what
each deck plays, in beats. It never touches audio. The mixdown (dj.engine.mixdown) turns the plan into
samples on a worker thread well before it is needed, so live and offline mixes are the same samples.

Beats are counted from the phrase boundary the transition was placed on: beat 0 is ctx.out.cue_s in the
outgoing song, negative beats come before it. "a" is the outgoing deck and "b" the incoming one, whichever
physical decks they are on.

Adding a move (job H):
  1. put audio functions in dj/engine/fx/ as `fn(audio, FxContext) -> audio`,
  2. write a class with name, tier, min_bars and render(ctx) in transitions/wild/,
  3. call register(...) at import time from transitions/wild/__init__.py.
FxCue entries in the plan become `fx` events on the exact frame. Nothing else needs wiring.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import numpy as np

from dj.contracts import Analysis, Tier
from dj.engine.grid import Grid

Deck = Literal["a", "b"]
FxName = Literal[
    "backspin", "brake", "stutter", "echo", "filter", "drop", "tag", "riser", "impact", "ai_bridge",
    "go_crazy",
]  # fmt: skip
Lane = tuple[tuple[float, float], ...]  # (beat, value) points, straight lines between, flat outside
Params = dict[str, float | str | bool]


def fade(start: float, end: float, low: float, high: float) -> Lane:
    """Equal-power move from low to high between two beats."""
    steps = 12
    if high >= low:
        shape = [math.sin(i / steps * math.pi / 2) for i in range(steps + 1)]
    else:
        shape = [1 - math.cos(i / steps * math.pi / 2) for i in range(steps + 1)]
    return tuple((start + (end - start) * i / steps, low + (high - low) * v) for i, v in enumerate(shape))


@dataclass(frozen=True)
class FxContext:
    """What an audio function gets besides its audio: (frames, 2) float32 at 48 kHz."""

    sample_rate: int
    frames_out: int  # the function must return exactly this many frames
    beat_frames: float  # one plan beat, at the clip's start
    bpm: float
    seed: int


AudioFn = Callable[[np.ndarray, FxContext], np.ndarray]


@dataclass(frozen=True)
class Echo:
    beats: float  # delay
    send: Lane  # how much of the clip (before its gain lane) goes in
    feedback: Lane
    wet: Lane
    damp: float = 0.35  # 0 = every repeat as bright as the last


@dataclass(frozen=True)
class Sweep:
    kind: Literal["hpf", "lpf"]
    hz: Lane  # moves on a log scale
    wet: Lane = ((0.0, 1.0),)
    q: float = 1.2


@dataclass(frozen=True)
class Clip:
    """A piece of one deck: play from `src` (beats from that deck's cue) at plan beat `at`.

    Audio follows the plan's tempo. When that equals the song's own tempo the samples are copied untouched.
    With `fn`, the function is handed `src_beats` of the song and must fill the clip itself.
    """

    deck: Deck
    at: float
    beats: float
    src: float
    source: Literal["mix", "vocals", "drums", "bass", "other"] = "mix"
    gain: Lane = ((0.0, 1.0),)
    low_db: Lane | None = None
    mid_db: Lane | None = None
    high_db: Lane | None = None
    sweeps: tuple[Sweep, ...] = ()
    echo: Echo | None = None
    semitones: float = 0.0
    fn: AudioFn | None = None
    src_beats: float | None = None
    follow: bool = True  # False: play at the song's own speed whatever the plan's tempo does


@dataclass(frozen=True)
class Overlay:
    """A sound on top, e.g. an FxRender from the effects bank. `hit_at_s` in the file lands on `hit_beat`."""

    path: str
    hit_beat: float
    hit_at_s: float = 0.0
    start_offset_s: float = 0.0
    gain_db: float = 0.0


@dataclass(frozen=True)
class FxCue:
    """Becomes an `fx` event."""

    name: FxName
    at: float
    beats: float
    params: Params = field(default_factory=dict)


@dataclass(frozen=True)
class RenderPlan:
    """Everything between the last untouched sample of the old song and the first of the new one.

    Deck a must be playing normally at `start`, and deck b at `tail_end`; the mixer joins on there.
    """

    clips: tuple[Clip, ...]
    tempo: tuple[tuple[float, float], ...]  # (beat, bpm), ramps between points
    start: float  # <= 0
    land: float  # the incoming song is the main one from here
    peak: float  # the moment people notice: the swap or the drop
    end: float  # the `transition` event ends and progress reaches 1
    tail_end: float  # audio returns to deck b untouched (>= end)
    overlays: tuple[Overlay, ...] = ()
    cues: tuple[FxCue, ...] = ()
    notes: str = ""


@dataclass(frozen=True)
class Side:
    """One song as a transition sees it."""

    track_id: str
    analysis: Analysis
    grid: Grid
    cue_s: float
    cue_beat: float  # beat number of cue_s in grid
    bpm: float  # around the cue
    fold: float = 1.0  # song beats per plan beat: 0.5 or 2 when mixing half and double time
    stems: frozenset[str] = frozenset()
    weak: tuple[float, ...] = ()  # seconds of the phrases that open thin or stop by themselves
    marks: tuple[float, ...] = ()  # seconds where a hook or a line with the title begins

    def next_vocal(self, after: float = 0.0) -> float | None:
        """Plan beat where the next vocal line starts, at or after plan beat `after`."""
        for span in self.analysis.vocal_spans:
            beat = (self.grid.beat_at(span.start) - self.cue_beat) / self.fold
            if beat >= after:
                return beat
        return None


@dataclass(frozen=True)
class TransitionContext:
    out: Side
    in_: Side
    bars: int  # requested length; at least the transition's min_bars
    seed: int = 0
    exit_beat: float = 0.0  # where the old voice stops, when that isn't where the move would stop it
    carry: int = 0  # bars of old drums over the drop needed at least, found once it was rendered
    voice_beat: float = 0.0  # song beats from the incoming cue that play without its voice

    @property
    def in_bpm(self) -> float:
        """Incoming tempo counted in plan beats."""
        return self.in_.bpm / self.in_.fold

    @property
    def gap(self) -> float:
        """Speed change the incoming song needs to match: 0.05 is 5%."""
        return abs(self.out.bpm / self.in_bpm - 1)


class Transition(Protocol):
    """Optional extras the engine looks for: `synced: bool` (beatmatches, so needs a small BPM gap),
    `cut_beat: float` (where the outgoing song stops, for the vocal check; default 0),
    `old_until(ctx) -> float` (for fades and blends: the plan beat the outgoing song is gone by. The engine
    then keeps trusted vocal lines out of everything from beat 0 to there) and
    `fit(ctx) -> float` (0..1, how well it suits this pair; used for chaos-dial candidates).
    """

    name: str
    tier: Tier
    min_bars: int

    def render(self, ctx: TransitionContext) -> RenderPlan: ...


REGISTRY: dict[str, Transition] = {}


def register(transition: Any) -> None:
    REGISTRY[transition.name] = transition


# Both add themselves to REGISTRY, so they import after it exists.
from dj.engine.transitions import clean, wild  # noqa: E402, F401
