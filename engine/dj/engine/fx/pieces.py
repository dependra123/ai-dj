"""Recorded sounds laid over a transition: DJ tags and effects-bank clips. No air horns, ever."""

from __future__ import annotations

from typing import Any

from dj.engine.transitions import FxName, Overlay

TAG_DB = -4.0  # in front of the beat but under a voice
GLUE_DB = -12.0  # AI effects sit behind the music


def sound(
    m: Any, name: FxName, hit_beat: float, path: str, hit_at_s: float = 0.0, start_offset_s: float = 0.0,
    gain_db: float = GLUE_DB, seconds: float = 0.0,
) -> None:  # fmt: skip
    """Add a sound to a Builder so that its hit lands on a beat, and say so with an `fx` event."""
    if "horn" in path.lower():
        raise ValueError("air horns are banned (docs/MIX-FEEDBACK.md)")
    m.overlays.append(Overlay(path, hit_beat, hit_at_s, start_offset_s, gain_db))
    begin = m.map.beat(m.map.seconds(hit_beat) - (hit_at_s - start_offset_s))
    lasts = max(seconds, hit_at_s - start_offset_s)
    m.cue(name, begin, m.map.beat(m.map.seconds(begin) + lasts) - begin, {"hit_beat": hit_beat})


def tag_drop(m: Any, path: str, beat: float, seconds: float) -> bool:
    """A recorded DJ tag starting on a beat. Refused (False) where either song has a voice."""
    end = m.map.beat(m.map.seconds(beat) + seconds)
    for clip in m.clips:
        if clip.source not in ("mix", "vocals") or clip.fn is not None:
            continue
        first, last = max(beat, clip.at), min(end, clip.at + clip.beats)
        part = m.part(clip.deck)
        if last > first and part.sings(
            clip.src + (first - clip.at) * part.side.fold, clip.src + (last - clip.at) * part.side.fold
        ):
            return False
    sound(m, "tag", beat, path, gain_db=TAG_DB, seconds=seconds)
    return True
