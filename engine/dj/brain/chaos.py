"""The chaos dial: when to pull a wild move and which one (docs/PLAN.md "When it goes wild")."""

from __future__ import annotations

import logging
import random

from dj.brain.library import Library
from dj.contracts import ChaosContext, WildDecision

log = logging.getLogger(__name__)

ODDS = {0: 0.0, 1: 0.08, 2: 0.15}
MIN_TRANSITIONS_SINCE_WILD = 4  # up to level 2
# Level 3: by the number of normal mixes since the last trick. Just over half when a trick fits every pair,
# so that a real set, where many pairs have none, still gets close to every second mix.
WILDEST = (0.35, 0.75, 1.0)
MAX_BARS_TO_PHRASE = 8
HYPE_FACTOR = 2.0
TOP_PICKS = 3


class ChaosDial:
    def __init__(self, library: Library | None = None) -> None:
        self.library = library  # given one, decisions also go to its decisions table

    def decide(self, ctx: ChaosContext) -> WildDecision:
        """Pass a different ctx.seed for every decision: the same context gives the same answer."""
        decision = self._decide(ctx)
        log.info("chaos: %s", decision.reason)
        if self.library:
            self.library.log_decision(
                "chaos",
                {"reason": decision.reason, "context": ctx.model_dump()},
                transition=decision.move,
                tier="wild" if decision.go else "clean",
            )
        return decision

    def _decide(self, ctx: ChaosContext) -> WildDecision:
        # Safety gates: these hold even for Go crazy.
        blocked = []
        if not ctx.both_analysed:
            blocked.append("a track is not analysed")
        if not ctx.stems_ready:
            blocked.append("stems are not ready")
        if ctx.bars_to_phrase > MAX_BARS_TO_PHRASE:
            blocked.append(f"next phrase is {ctx.bars_to_phrase} bars away")
        if ctx.cuts_vocal:
            blocked.append("it would cut a vocal line")
        # Taste gates: Go crazy skips these.
        if not ctx.go_crazy:
            if ctx.level == 0:
                blocked.append("chaos is 0")
            if ctx.level < 3 and ctx.transitions_since_wild < MIN_TRANSITIONS_SINCE_WILD:
                blocked.append(
                    f"only {ctx.transitions_since_wild} of {MIN_TRANSITIONS_SINCE_WILD} "
                    "transitions since the last wild one"
                )
            if ctx.level < 3 and ctx.energy_trend == "falling":
                blocked.append("energy is falling")
        if blocked:
            return _clean(("Go crazy waits: " if ctx.go_crazy else "clean: ") + ", ".join(blocked))

        rng = random.Random(ctx.seed)
        if ctx.go_crazy:
            why = "Go crazy"
        else:
            since = min(ctx.transitions_since_wild, len(WILDEST) - 1)
            odds = WILDEST[since] if ctx.level == 3 else ODDS[ctx.level]
            if ctx.hype_request:
                odds = min(1.0, odds * HYPE_FACTOR)
            roll = rng.random()
            why = f"rolled {roll:.2f} against {odds:.2f}" + (" (hype request)" if ctx.hype_request else "")
            if roll >= odds:
                return _clean(f"clean: {why}")

        usable = [c for c in ctx.candidates if c.fit > 0 and c.move != ctx.last_move]
        top = sorted(usable, key=lambda c: (-c.fit, c.move))[:TOP_PICKS]
        if not top:
            return _clean(f"clean: {why}, but no wild move fits (last was {ctx.last_move})")
        move = rng.choice(top).move
        names = ", ".join(f"{c.move} {c.fit:.2f}" for c in top)
        return WildDecision(go=True, move=move, reason=f"wild: {why}; picked {move} from {names}")


def _clean(reason: str) -> WildDecision:
    return WildDecision(go=False, move=None, reason=reason)
