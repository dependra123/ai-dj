"""One number for how well a transition should sound to the listener, learned from the ones he judged by
ear.

Everyone who has to choose between finished transitions calls ear_score: the mix planner, the AI bridges,
the set brain. It is a ranking, not a gate. rules.veto() still decides what may play at all. How far to
trust it is in docs/handoff/rules.md ("Ear score"): 24 approved and 7 rejected transitions taught it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from dj.engine.transitions import REGISTRY
from dj.engine.transitions.wild import cuts, limits, rules
from dj.engine.transitions.wild.rules import Facts

FLOOR = 0.6  # an approved move at its weakest. Rejected ones end under 0.5
FAULT = 0.75  # what one full fault takes off
MID_LINE = 0.25  # of a fault, for every cut in the middle of a line in a normal move. My number: no sample
# has a normal move he approved or rejected for this alone, so it only has to be clearly less than a fault
DEAD_S = 0.15  # a stop this long is a full fault. Today's value (rules.check calls it silence)


@dataclass(frozen=True)
class Taste:
    """The most any approved transition did, and how his praise grew with the energy. P, F:
    docs/handoff/rules.md"""

    stretch: float = 0.167  # P20b, P20c
    bare_s: float = 0.97  # P2
    apart: float = 1.01  # P12: beats between the old voice, bass and melody leaving
    echo_db: float = -16.4  # F3: an echo this loud didn't save a song that stopped at once
    voices_s: float = 0.36  # P3, P9
    basslines_s: float = 0.5  # P20a
    off_key_s: float = 18.0  # P1
    loudest_lufs: float = -8.0  # P13
    weak_db: float = -2.0  # P18, the largest drop in loudness he still liked
    strong_db: float = 1.5  # P20a, "loved"


TASTE = Taste()


def energy_db(audio: np.ndarray, begin: int, land: int, beat_s: float) -> float | None:
    """Loudness of the two bars from the landing against the two before the move begins. begin, land:
    frames."""
    size = round(8 * beat_s * rules.SR)
    before, after = audio[max(0, begin - size) : max(0, begin)], audio[land : land + size]
    if min(len(before), len(after)) < size // 2:
        return None
    return round(rules.lufs(rules.loudness(after)) - rules.lufs(rules.loudness(before)), 1)


def _faults(f: Facts, taste: Taste) -> list[tuple[float, str]]:
    """(how bad, 0..1; what). Nothing up to the approved most, a full fault at twice that."""
    found = []

    def over(value: float, most: float, full: float, what: str) -> None:
        if value > most:
            found.append((min(1.0, (value - most) / max(full, 1e-6)), what))

    over(f.dead_s, 0.0, DEAD_S, f"the music stops for {f.dead_s:.2f} s")
    over(f.stretch, taste.stretch, taste.stretch, f"stretched {f.stretch:.0%}")
    over(f.bare_s, taste.bare_s, taste.bare_s, f"no bass and no voice for {f.bare_s:.1f} s")
    over(f.voices_s, taste.voices_s, taste.voices_s, f"two voices at once for {f.voices_s:.1f} s")
    over(f.basslines_s, taste.basslines_s, taste.basslines_s, f"two basslines for {f.basslines_s:.1f} s")
    over(f.off_key_s, taste.off_key_s, taste.off_key_s, f"a voice off key for {f.off_key_s:.0f} s")
    if not f.bridged:
        over(abs(f.groove - 1), limits.JUMP, limits.JUMP, f"an unbridged {f.groove - 1:+.0%} tempo jump")
    if f.land_beats_off is not None and f.land_beats_off > limits.OFF_BAR:
        found.append((1.0, f"lands {f.land_beats_off:.1f} beats off the bar"))
    if f.peak_db is not None:
        over(f.peak_db, limits.CEILING_DB + 0.01, limits.OVER_DB, f"peaks at {f.peak_db:.1f} dB")
    if f.loudest_lufs is not None:
        over(f.loudest_lufs, taste.loudest_lufs, limits.OVER_DB, f"{f.loudest_lufs:.1f} LUFS")
    if f.carry_db is not None and f.carry_db < limits.CARRY_DB:
        found.append((1.0, "nothing carries across the change"))
    elif f.carry_db is not None and f.leaves_apart is not None and f.carry_db <= taste.echo_db:
        over(taste.apart - f.leaves_apart, 0.0, taste.apart, "the whole old song stops at once")
    if f.energy_db is not None:
        over(taste.weak_db - f.energy_db, 0.0, taste.strong_db - taste.weak_db,
             f"{f.energy_db:+.1f} dB after it")  # fmt: skip
    awkward = cuts.Worst(f.mid_word_s, f.over_gap_db, f.off_grid, f.fragment_s, f.fade_s, f.hanging_s,
                         f.spike_db)  # fmt: skip
    found += [(1.0, what) for _, what in cuts.awkward(awkward)]
    if f.mid_line and _normal(f.move):
        found.append((min(1.0, MID_LINE * f.mid_line), f"{f.mid_line} cuts in the middle of a line"))
    return sorted(found, reverse=True)


def _normal(move: str) -> bool:
    """A normal move should change songs between two lines. Tricks may cut one, if it isn't awkward."""
    known = REGISTRY.get(move)
    return move not in limits.HYPE and (known is None or known.tier == "clean")


def ear_score(
    audio: np.ndarray | None = None,
    known: Facts | None = None,
    *,
    begin: int | None = None,
    land: int | None = None,
    beat_s: float | None = None,
    taste: Taste = TASTE,
) -> tuple[float, str]:
    """(0..1, why): how good a rendered transition should sound to the listener. Higher is better.

    audio: the finished stereo mix at 48 kHz, float32, after the limiter, with two bars of the old song
    before the move and two of the new one after it. begin, land: the frames where the move starts and
    where the new song takes over. beat_s: one beat after the landing, in seconds. known: what the caller
    knows about it. rules.facts() measures all of it for a plan the app rendered itself; for other audio
    (an AI bridge) fill in what you can, and the audio is searched for gaps, peak, loudness and energy.
    With complete facts leave the audio out: rules.facts() knows which stops are the songs' own.

    0.6 to 1 without a fault: nothing about it is worse than in the transitions he approved, and more
    energy after the landing puts it higher. Every fault takes up to three quarters off and is named in the
    reason; all he rejected end under 0.5. What isn't measured costs nothing, so compare scores only
    between transitions that were measured alike.
    """
    if audio is None and known is None:
        raise ValueError("ear_score needs the audio or its facts")
    f = known or Facts("")
    if audio is not None:
        f = replace(f, dead_s=max(f.dead_s, rules.dead_s(audio)))
        if f.loudest_lufs is None:
            f = replace(f, loudest_lufs=round(rules.loudest_lufs(rules.loudness(audio)), 1))
        if f.peak_db is None and f.over_db is None:
            peak = max(float(np.abs(audio).max(initial=0.0)), 1e-6)
            f = replace(f, peak_db=round(20 * float(np.log10(peak)), 2))
        if f.energy_db is None and begin is not None and land is not None and beat_s:
            f = replace(f, energy_db=energy_db(audio, begin, land, beat_s))
    lift = 0.5
    if f.energy_db is not None:
        span = taste.strong_db - taste.weak_db
        lift = min(1.0, max(0.0, (f.energy_db - taste.weak_db) / span))
    score = FLOOR + (1 - FLOOR) * lift
    faults = _faults(f, taste)
    for bad, _ in faults:
        score *= 1 - FAULT * bad
    notes = [what for _, what in faults[:3]] or ["nothing worse than in an approved move"]
    if f.energy_db is None:
        notes.append("energy not measured")
    elif not any("dB after it" in note for note in notes):
        notes.append(f"{f.energy_db:+.1f} dB after the landing")
    if known is None:
        notes.append("stretch, tempo, voices, bass and landing not measured")
    return round(score, 3), ", ".join(notes)
