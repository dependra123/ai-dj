"""Run the set builder and chaos dial with no audio, to read what a night would look like."""

from __future__ import annotations

from dataclasses import dataclass

from dj.brain import music
from dj.brain.chaos import ChaosDial
from dj.brain.library import Library
from dj.brain.setbuilder import SetBuilder
from dj.brain.text import song_key
from dj.contracts import ChaosContext, PlannedTransition, SetState, TrackId, WildDecision

REPEAT_WINDOW_S = 2 * 60 * 60


@dataclass(frozen=True)
class Step:
    at_s: float
    track_id: str
    title: str
    plan: PlannedTransition
    wild: WildDecision | None


def simulate(
    library: Library, length_s: float = 3600, *, seed: int = 1, chaos: int = 1,
    playlist_id: str | None = None,
) -> list[Step]:
    """A set of about length_s. Logs its decisions like a real one, but records no plays."""
    builder = SetBuilder(library, playlist_id)
    dial = ChaosDial(library)
    tracks = {t.id: t for t in library.tracks()}
    levels = builder.energy_levels(list(tracks.values()))
    steps: list[Step] = []
    started: list[tuple[float, str]] = []
    current: str | None = None
    elapsed = position = 0.0
    since_wild = 0
    last_move: str | None = None
    while elapsed < length_s:
        state = SetState(
            current_id=TrackId(current) if current else None,
            position_s=position,
            elapsed_s=elapsed,
            target_length_s=length_s,
            recent_ids=[k for at, k in reversed(started) if elapsed - at < REPEAT_WINDOW_S],
            queue_ids=[],
            requests=[],
            locked=False,
            seed=seed,
        )
        plan = builder.next(state)
        wild = None
        if current:
            elapsed += max(plan.out_at_s - position, 1.0)
            a, b = library.analysis(current), library.analysis(plan.to_id)
            old, new = tracks[current], tracks[plan.to_id]
            change = levels.get(plan.to_id, 0.5) - levels.get(current, 0.5)
            candidates = []
            if a and b:
                # Same title and artist in two versions (original and remix).
                same = song_key(old.artist, old.title).rsplit("|", 1)[0] == song_key(
                    new.artist, new.title
                ).rsplit("|", 1)[0]
                candidates = music.wild_candidates(a, b, same_song=same)
            wild = dial.decide(
                ChaosContext(
                    level=chaos,
                    transitions_since_wild=since_wild,
                    both_analysed=bool(a and b),
                    stems_ready=library.stems_ready(current) and library.stems_ready(plan.to_id),
                    bars_to_phrase=0,
                    cuts_vocal=bool(a and music.cuts_vocal(a, plan.out_at_s)),
                    energy_trend="falling" if change < -0.15 else "rising" if change > 0.15 else "flat",
                    candidates=candidates,
                    last_move=last_move,
                    go_crazy=False,
                    hype_request=False,
                    seed=seed * 1000 + len(steps),
                )
            )
            since_wild = 0 if wild.go else since_wild + 1
            last_move = wild.move if wild.go else last_move
        track = tracks[plan.to_id]
        steps.append(Step(elapsed, plan.to_id, f"{track.artist} - {track.title}", plan, wild))
        started.append((elapsed, plan.to_id))
        current, position = plan.to_id, plan.in_at_s
    return steps


def format_set(steps: list[Step]) -> str:
    lines = []
    for number, step in enumerate(steps, start=1):
        move = step.wild.move if step.wild and step.wild.go else step.plan.transition
        at = f"{int(step.at_s // 3600)}:{int(step.at_s % 3600 // 60):02d}:{int(step.at_s % 60):02d}"
        lines.append(f"{number:2d}. {at}  {step.title}  [{move}]")
        lines.append(f"      {step.plan.reason}")
        if step.wild:
            lines.append(f"      {step.wild.reason}")
    return "\n".join(lines)
