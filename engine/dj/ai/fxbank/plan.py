"""What the bank holds: kinds, prompts and seeds."""

from __future__ import annotations

from typing import Literal

from dj.contracts import FxBankPlan, FxBankPlanItem, FxKind

# Bump to redo every clip: detection rules, loudness or file layout changed.
BANK_VERSION = 2

# Where each kind's hit is. The engine puts that point on the target downbeat.
#   end        the sound leads into the downbeat and stops there
#   transient  the biggest attack
#   fall       the first attack, then the sound drops away
#   peak       the top of a swell
#   beat       the first downbeat of a drum clip
Anchor = Literal["end", "transient", "fall", "peak", "beat"]
ANCHORS: dict[str, Anchor] = {
    "riser": "end",
    "reverse_cymbal": "end",
    "tape_stop": "end",
    "rewind": "end",
    "glitch": "end",
    "impact": "transient",
    "vinyl": "transient",
    "downlifter": "fall",
    "sweep": "peak",
    "drum_bridge": "beat",
    "melodic_bridge": "beat",
}
MUST_BUILD = frozenset({"riser", "reverse_cymbal"})
MUSICAL = frozenset({"drum_bridge", "melodic_bridge"})


SFX_PROMPTS: dict[FxKind, tuple[str, float]] = {
    "downlifter": ("downlifter sweep, falling white noise whoosh with deep sub drop, "
                   "club music transition", 5),
    "impact": ("huge cinematic sub bass boom impact, deep 808 drop hit with long tail", 5),
    "sweep": ("white noise filter sweep whoosh, swelling up and away, DJ transition effect, no melody", 5),
    "reverse_cymbal": ("reverse cymbal swell into sudden stop, build up", 4),
    "tape_stop": ("tape stop effect, record slowing down to a halt, pitch falling, dry", 3),
    "vinyl": ("vinyl record scratch, hip hop DJ turntablist scratching, fast baby scratch, dry", 3),
    "rewind": ("vinyl record fast rewind spinback, DJ pull up, dry", 3),
    "glitch": ("digital glitch stutter fill, chopped electronic percussion burst, dry", 3),
}
RISER_PROMPT = "build up riser, rising white noise sweep, tension, accelerating, stops suddenly, no melody"
RISER_SECONDS = (8, 12, 16)
DRUM_BARS = (2, 4, 8)
DRUM_BPMS = (90, 100, 140)


def _drum_item(bars: int, bpm: int, seeds: list[int]) -> FxBankPlanItem:
    style = "trap drum break, hard kick, clap, rolling hi-hats" if bpm >= 130 else (
        "boom bap hip hop drum break, punchy kick and snare, hi-hats")
    # Two bars more than asked: the beat tracker needs room, and pick() trims to the grid.
    seconds = round((bars + 2) * 240 / bpm, 2)
    return FxBankPlanItem(
        kind="drum_bridge", model="sa3-small-music", seconds=seconds, seeds=seeds, bpm_hint=float(bpm),
        prompt=f"{style}, drum fill, drums only, {bpm} BPM",
    )


def _sfx_item(kind: FxKind, prompt: str, seconds: float, seeds: list[int]) -> FxBankPlanItem:
    return FxBankPlanItem(kind=kind, model="sa3-small-sfx", prompt=prompt, seconds=seconds, seeds=seeds,
                    bpm_hint=None)


def _plan(sfx_seeds: list[int], drum_seeds: list[int], drum_bars: tuple[int, ...]) -> FxBankPlan:
    items: list[FxBankPlanItem] = [
        _sfx_item("riser", RISER_PROMPT, seconds, sfx_seeds) for seconds in RISER_SECONDS
    ]
    items += [_sfx_item(kind, prompt, sec, sfx_seeds) for kind, (prompt, sec) in SFX_PROMPTS.items()]
    items += [_drum_item(bars, bpm, drum_seeds) for bpm in DRUM_BPMS for bars in drum_bars]
    return FxBankPlan(items=items)


def default_plan() -> FxBankPlan:
    """The overnight bank: 12 seeds per effect, 8 per drum length and tempo."""
    return _plan(list(range(1, 13)), list(range(1, 9)), DRUM_BARS)


def small_plan() -> FxBankPlan:
    """2 seeds of each kind, for trying things out (28 clips)."""
    return _plan([1, 2], [1, 2], (4,))
