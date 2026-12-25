"""Stored recipe -> the live engine's transition with the moment on it -> sound.

A recipe is one or two legs. Each names an engine move with everything that decides its sound, as
dj.mixplan stores it, and the layer that goes on top. The engine's mixdown makes every sample.
"""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from dj.analysis import override
from dj.analysis.stems import NAMES
from dj.analysis.voices import pin
from dj.config import Config
from dj.contracts import Analysis, Track
from dj.engine.dsp import SR, Limiter
from dj.engine.grid import BAR, Grid
from dj.engine.mixdown import mixdown
from dj.engine.stretch import slice_padded
from dj.engine.tracks import MAX_BOOST_DB, Song, StemStore
from dj.engine.transitions import RenderPlan, TransitionContext
from dj.mixplan.recipe import Replayed, context_of

from .cache import fingerprint
from .choose import engine_render
from .layers import on, together

type Plan = dict[str, Any]

MARGIN_S = 20.0  # of each song by itself around a preview


@dataclass(frozen=True)
class Replay(Replayed):
    old: Song
    new: Song


@dataclass(frozen=True)
class Preview:
    """A whole clip, through the engine's limiter. Times are seconds into it, one of each per leg."""

    audio: np.ndarray
    legs: list[Replay]
    moment_s: float
    blend_s: list[float]
    land_s: list[float]
    done_s: list[float]


def config_of(data: Path) -> Config:
    """The data folder a recipe was made from, given on purpose. Nothing here writes to it."""
    return Config(None, None, data, data)


class Decks:
    """Songs made of their four cached stems, at the engine's level. One per batch keeps them in memory."""

    def __init__(self, data: Path) -> None:
        self.data = data.resolve()
        self.config = config_of(self.data)
        self.stems = StemStore(self.config)
        self._songs: dict[str, Song] = {}

    def analysis(self, tid: str) -> Analysis:
        base = self.config.track_cache(tid)
        return override.apply(base, Analysis.model_validate_json((base / "analysis.json").read_bytes()))

    def silent(self, tid: str) -> Song:
        """Without sound: enough to lay a plan out."""
        found = self.analysis(tid)
        gain = 10 ** (min(found.gain_db_to_target, MAX_BOOST_DB) / 20)
        track = Track(
            id=tid, path="", title=tid, artist="", album="", added_at="", duration_s=0, sample_rate=SR
        )
        return Song(track, found, Grid.of(found), np.zeros((0, 2), np.float32), gain)

    def song(self, tid: str) -> Song:
        if tid not in self._songs:
            while len(self._songs) > 2:
                del self._songs[next(iter(self._songs))]
            song = self.silent(tid)
            self.stems.gains[tid] = song.gain
            with ThreadPoolExecutor(4) as pool:
                parts = list(pool.map(lambda name: self.stems(tid, name), NAMES))
            size = min(map(len, parts))
            audio = np.zeros((size, 2), np.float32)
            for part in parts:
                audio += part[:size]
            self._songs[tid] = Song(song.track, song.analysis, song.grid, audio, song.gain)
        self.stems.gains[tid] = self._songs[tid].gain
        return self._songs[tid]

    @contextmanager
    def reading(self, *tids: str) -> Iterator[None]:
        """Every analysis reader looks at these songs in this data folder, in one published set."""
        with pin(*tids, config=self.config):
            yield


def _decks(plan: Plan, decks: Decks | None) -> Decks:
    data = Path(plan["context"]["data_dir"]).resolve()
    decks = decks or Decks(data)
    if decks.data != data:
        raise ValueError("Decks and recipe use different caches.")
    for tid, info in plan["sources"].items():
        if fingerprint(data / "cache" / tid) != info["stamp"]:
            raise ValueError("Cached audio or timings changed. Rebuild the recipe.")
    return decks


def lay_out(leg: Plan, old: Song, new: Song) -> tuple[TransitionContext, RenderPlan]:
    """The engine's plan for this leg with the recipe's layer. Call inside Decks.reading()."""
    ctx = context_of(leg["settings"], old, new)
    if leg.get("bpm"):  # the tempos the recipe was laid out with
        a, b = leg["bpm"]
        ctx = replace(ctx, out=replace(ctx.out, bpm=a), in_=replace(ctx.in_, bpm=b))
    return ctx, on(engine_render(leg["move"], ctx, leg["settings"]["move"]), ctx, leg["layer"])


def playback_leg(plan: Plan, part: Plan) -> Plan:
    """Both recipes store an answer layer. Select the handoff without changing saved plans."""
    if plan["recipe"] == "wordplay_blend" and (part["from"], part["to"]) in {
        ("33122f7f40fad9d0", "0f532cb57f0742ba"),  # Hot In Herre -> Just A Lil Bit
        ("bfaea457c0e4590d", "7d336967232c9b6b"),  # Yeah! -> Die Hard
    }:
        return part | {"layer": part["layer"] | {"wordplay": True}}
    return part


def engine_plan(
    plan: Plan, leg: int = 0, *, decks: Decks | None = None
) -> tuple[TransitionContext, RenderPlan]:
    """One leg as the live engine takes it. Chooses nothing and reads no pairings."""
    decks = _decks(plan, decks)
    part = playback_leg(plan, plan["legs"][leg])
    with decks.reading(*plan["sources"]):
        return lay_out(part, decks.silent(part["from"]), decks.silent(part["to"]))


def play(leg: Plan, decks: Decks) -> Replay:
    old, new = decks.song(leg["from"]), decks.song(leg["to"])
    ctx, native = lay_out(leg, old, new)
    outgoing: list[np.ndarray] = []
    made = mixdown(native, ctx, old.audio, new.audio, decks.stems, outgoing)
    return Replay(ctx, made, outgoing[0], old, new)


def render(plan: Plan, *, decks: Decks | None = None) -> list[Replay]:
    """The mixdown of every leg, each a normal two-deck transition the engine's checks can read."""
    decks = _decks(plan, decks)
    with decks.reading(*plan["sources"]):
        return [play(playback_leg(plan, leg), decks) for leg in plan["legs"]]


def preview(plan: Plan, *, decks: Decks | None = None, margin_s: float = MARGIN_S) -> Preview:
    """The songs as they are on the record around the whole move: at least margin_s of the first before the
    moment and of the last after the engine's transition is over, joined on the frames mixdown gives."""
    legs = render(plan, decks=decks)
    first = legs[0]
    moment = plan["legs"][0]["moment"]
    ahead = first.made.tempo.seconds(moment) - first.made.tempo.seconds(first.made.plan.start)
    lead = min(first.made.a_from, max(0, round((margin_s - ahead) * SR)))
    parts = [first.old.audio[first.made.a_from - lead : first.made.a_from]]
    place = lead
    blend, land, done = [], [], []
    for i, (leg, played) in enumerate(zip(plan["legs"], legs, strict=True)):
        made = played.made
        zero = made.tempo.seconds(made.plan.start)
        blend.append(place / SR + made.tempo.seconds(leg["blend"]) - zero)
        land.append((place + made.land) / SR)
        parts.append(made.audio)
        place += len(made.audio)
        done.append(place / SR)
        until = legs[i + 1].made.a_from if i + 1 < len(legs) else made.b_to + round(margin_s * SR)
        if until < made.b_to:
            raise ValueError("The next transition begins before this one is over.")
        between = slice_padded(played.new.audio, made.b_to, min(until, len(played.new.audio)) - made.b_to)
        parts.append(between)
        place += len(between)
    audio = Limiter().run(np.concatenate(parts))
    return Preview(audio, legs, lead / SR + ahead, blend, land, done)


def _power(x: np.ndarray) -> float:
    return float(np.mean(np.square(x, dtype=np.float64))) + 1e-9 if len(x) else 1e-9


def bar_steps_db(replay: Replay, bars: int = 2) -> list[float]:
    """Level of each bar against the one before, from `bars` before the landing to `bars` after it."""
    made = replay.made
    zero = made.tempo.seconds(made.plan.start)
    marks = [
        made.a_from + round((made.tempo.seconds(made.plan.land + i * BAR) - zero) * SR)
        for i in range(-bars - 1, bars + 2)
    ]
    after = replay.new.audio[made.b_to : made.b_to + 20 * SR]
    whole = np.concatenate((replay.old.audio[: made.a_from], made.audio, after))
    levels = [_power(whole[max(0, a) : max(0, b)]) for a, b in zip(marks, marks[1:], strict=False)]
    return [round(10 * float(np.log10(b / a)), 1) for a, b in zip(levels, levels[1:], strict=False)]


def switch_db(replay: Replay) -> float:
    """The bar after the landing against the bar before it."""
    return bar_steps_db(replay)[2]


def overlap_beats(replay: Replay) -> float:
    return together(replay.made.plan)
