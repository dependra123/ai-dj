"""Creative DJ moments as layers on the live engine's transitions, offline and from the cache only.

Call REGISTRY[name](outgoing_id, incoming_id, context, choices=None, decks=None). Context(tempo, earliest_s,
latest_s, data_dir, played=(), pairings_path=DEFAULT_PAIRS) gives the window, in seconds of the outgoing song,
for the landing of the new song: a phrase start, or a bar when a rewind's window holds no phrase start. For
wordplay_blend and theme_callback the window is where the old line ends. choices are zero-based indices:
'phrase' (outgoing), 'entry' (incoming phrase), 'hook' (teaser) and 'line' (verified pair, best first).

The answer is NotPossible(reason), or a JSON dict. Its legs (one, or two for a callback) each name:
  move, settings   the engine's transition, exactly as dj.mixplan stores one
  layer            the moment on top of it, in plan beats (layers.py); None for the engine's move alone
  moment, blend    plan beats where the moment and the engine's change begin
engine_plan(plan, leg) gives (TransitionContext, RenderPlan) for the live mixdown. render(plan) gives one
Replayed per leg, for judge(plan["recipe"], leg, leg.old, leg.new). preview(plan) gives the whole clip with
20 s of each song around it. Share a Decks(data_dir) between calls to keep the songs in memory. Rebuild a
recipe when the cache has changed.
"""

from .offline import Decks, Preview, Replay, engine_plan, preview, render
from .planner import REGISTRY, Context, NotPossible, Plan

__all__ = [
    "REGISTRY", "Context", "Decks", "NotPossible", "Plan", "Preview", "Replay",
    "engine_plan", "preview", "render",
]  # fmt: skip
