"""Pick the next track and how to get into it."""

from __future__ import annotations

import logging
import random
from bisect import bisect_left
from dataclasses import dataclass

from dj.brain import music
from dj.brain.db import connect
from dj.brain.library import Library, Ranking
from dj.brain.ratings import Thumbs, favourite_bonus
from dj.brain.text import song_key
from dj.contracts import Analysis, PlannedTransition, RequestItem, SetState, Track

log = logging.getLogger(__name__)

WARMUP_S = 20 * 60
COOLDOWN_S = 10 * 60
LEAD_S = 10.0  # shortest notice for a mix-out when nothing is known about the track
BLIND_PLAY_S = 90.0  # quick-mix length for a track with no analysis
WEIGHTS = {"playlist": 0.25, "order": 0.15, "bpm": 0.25, "key": 0.15, "energy": 0.2}


@dataclass(frozen=True)
class _Pick:
    track: Track
    analysis: Analysis | None
    why: list[str]


def energy_target(elapsed_s: float, length_s: float | None) -> tuple[float, str]:
    """The arc: warm up for 20 minutes, hold the peak, cool down at the end."""
    warmup = min(WARMUP_S, length_s / 3) if length_s else WARMUP_S
    cooldown = min(COOLDOWN_S, length_s * 0.2) if length_s else 0.0
    if length_s and elapsed_s >= length_s - cooldown:
        done = min(1.0, (elapsed_s - (length_s - cooldown)) / cooldown)
        return 0.8 - 0.45 * done, "cool-down"
    if elapsed_s < warmup:
        return 0.3 + 0.5 * elapsed_s / warmup, "warm-up"
    return 0.8, "peak"


def _energy_levels(rankings: dict[str, Ranking]) -> dict[str, float]:
    ordered = sorted(r.energy for r in rankings.values())
    if len(ordered) < 2:
        return dict.fromkeys(rankings, 0.5)
    return {k: bisect_left(ordered, r.energy) / (len(ordered) - 1) for k, r in rankings.items()}


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


class SetBuilder:
    def __init__(self, library: Library, playlist_id: str | None = None) -> None:
        self.library = library
        self.playlist_id = playlist_id
        self._thumbs = Thumbs([], [])  # the last ones that could be read

    def playlist_positions(self) -> dict[str, list[int]]:
        """track id -> places in the playlist (the latest imported one unless told otherwise)."""
        with connect(self.library.db_path) as db:
            playlist = self.playlist_id
            if playlist is None:
                row = db.execute("SELECT id FROM playlists ORDER BY imported_at DESC LIMIT 1").fetchone()
                playlist = row["id"] if row else None
            rows = db.execute(
                """SELECT track_id, position FROM playlist_items
                   WHERE playlist_id = ? AND track_id IS NOT NULL ORDER BY position""",
                (playlist,),
            ).fetchall()
        places: dict[str, list[int]] = {}
        for row in rows:
            places.setdefault(row["track_id"], []).append(row["position"])
        return places

    def _rankings(self, tracks: list[Track]) -> dict[str, Ranking]:
        return {t.id: r for t in tracks if (r := self.library.ranking(t.id))}

    def energy_levels(self, tracks: list[Track]) -> dict[str, float]:
        """Each analysed track's energy as a 0..1 rank within the library."""
        return _energy_levels(self._rankings(tracks))

    def next(self, state: SetState) -> PlannedTransition:
        """Your queue first, then requests by votes, then the best-scoring track.

        With no current track the result is the opener: from_id equals to_id and bars is 0.
        Raises LookupError when there is nothing else to play.
        """
        tracks = self.library.tracks()
        by_id = {t.id: t for t in tracks}
        rankings = self._rankings(tracks)
        levels = _energy_levels(rankings)
        current_id = state.current_id.root if state.current_id else None
        pick = self._queued(state, by_id, current_id)
        pick = pick or self._scored(state, tracks, by_id, levels, current_id, rankings)
        current = by_id.get(current_id) if current_id else None
        plan, how = self._plan(state, current, current_id, pick, levels)
        reason = "; ".join([*pick.why, *how])
        plan = plan.model_copy(update={"reason": reason})
        name = f"{pick.track.artist} - {pick.track.title}"
        log.info("next: %s (%s): %s", name, plan.transition, reason)
        self.library.log_decision(
            "set", {"reason": reason, "seed": state.seed}, from_track=current_id, to_track=pick.track.id,
            transition=plan.transition, tier=plan.tier,
        )
        return plan

    def _recent_songs(self, state: SetState, by_id: dict[str, Track]) -> set[str]:
        keys = list(state.recent_ids)
        if state.current_id:
            keys.append(state.current_id.root)
        return {song_key(t.artist, t.title) for k in keys if (t := by_id.get(k))}

    def _queued(self, state: SetState, by_id: dict[str, Track], current_id: str | None) -> _Pick | None:
        for key in state.queue_ids:
            if key != current_id and key in by_id:
                return _Pick(by_id[key], self.library.analysis(key), ["next in your queue"])
        recent_ids = set(state.recent_ids)
        recent = self._recent_songs(state, by_id)
        waiting: list[RequestItem] = sorted(
            (r for r in state.requests if r.status == "queued"), key=lambda r: (-r.votes, r.created_at)
        )
        for request in waiting:
            track = by_id.get(request.track_id)
            if track is None or track.id == current_id or track.id in recent_ids:
                continue
            if song_key(track.artist, track.title) in recent:
                continue
            return self._requested(request, track)
        if any(song_key(t.artist, t.title) not in recent for t in by_id.values()):
            return None
        # Everything has played lately and something must repeat, so make it a request.
        current = by_id.get(current_id) if current_id else None
        playing = song_key(current.artist, current.title) if current else None
        for request in waiting:
            track = by_id.get(request.track_id)
            if track and song_key(track.artist, track.title) != playing:
                return self._requested(request, track, "everything has played in the last 2 hours")
        return None

    def _requested(self, request: RequestItem, track: Track, *more: str) -> _Pick:
        why = f"requested by {request.requested_by or 'a guest'} ({request.votes} vote(s))"
        return _Pick(track, self.library.analysis(track.id), [why, *more])

    def _scored(
        self, state: SetState, tracks: list[Track], by_id: dict[str, Track], levels: dict[str, float],
        current_id: str | None, rankings: dict[str, Ranking],
    ) -> _Pick:
        others = [t for t in tracks if t.id != current_id]
        if not others:
            raise LookupError("The library has no other track to play.")
        recent_ids = list(state.recent_ids)
        songs = {t.id: song_key(t.artist, t.title) for t in tracks}
        current_song = songs.get(current_id) if current_id else None
        age: dict[str, int] = {}
        for n, key in enumerate(recent_ids):
            if key in songs:
                age.setdefault(songs[key], n)  # newest play of any copy
        different = [t for t in others if songs[t.id] != current_song]
        pool = [t for t in different if songs[t.id] not in age]
        note = []
        if not pool:
            # Count distinct songs so extra copies don't widen the repeat window.
            choices = {songs[t.id] for t in different}
            oldest = set(sorted(choices, key=age.__getitem__, reverse=True)[: max(1, len(choices) // 3)])
            pool = [t for t in different if songs[t.id] in oldest] or others
            note = ["everything has played in the last 2 hours, so reusing an older one"]

        places = self.playlist_positions()
        size = 1 + max((p for found in places.values() for p in found), default=0)
        # Where we are in the playlist: the current track, or the last one played that is on it.
        on_list = [places[k][0] for k in [current_id, *recent_ids] if k is not None and k in places]
        here = on_list[0] if on_list else -1
        now = rankings.get(current_id) if current_id else None
        target, stage = energy_target(state.elapsed_s, state.target_length_s)
        artists = {by_id[k].artist for k in [current_id, *recent_ids[:2]] if k and k in by_id}
        rng = random.Random(f"{state.seed}:{current_id}:{len(recent_ids)}:{state.elapsed_s:.0f}")
        self._thumbs = Thumbs.load_or(self.library.db_path, self._thumbs)
        favoured = self._thumbs.favourite_pairs()

        def score(track: Track) -> tuple[float, list[str]]:
            parts = {"playlist": 0.0, "order": 0.0, "bpm": 0.5, "key": 0.5, "energy": 0.5}
            why: list[str] = []
            if track.id in places:
                parts["playlist"] = 1.0
                ahead = min((p - here - 1) % size for p in places[track.id])
                parts["order"] = 1 / (1 + ahead / 5)
                why.append(f"playlist #{places[track.id][0] + 1}")
            elif places:
                why.append("not on the playlist")
            analysis = rankings.get(track.id)
            if analysis is None:
                why.append("not analysed yet, so BPM, key and energy are unknown")
            else:
                if now is not None:
                    gap, _ = music.tempo(now.bpm, analysis.bpm)
                    parts["bpm"] = (
                        1 - 0.4 * gap / music.MAX_BLEND_GAP
                        if gap <= music.MAX_BLEND_GAP
                        else max(0.0, 0.3 - (gap - music.MAX_BLEND_GAP))
                    )
                    parts["key"] = music.key_fit(now.camelot, analysis.camelot)
                    why.append(f"{now.bpm:.0f}->{analysis.bpm:.0f} BPM ({gap:.1%} apart)")
                    why.append(f"key {now.camelot}->{analysis.camelot}")
                level = levels.get(track.id, 0.5)
                parts["energy"] = 1 - abs(level - target)
                why.append(f"energy {level:.2f} for a {stage} target of {target:.2f}")
            total = sum(WEIGHTS[name] * value for name, value in parts.items())
            if track.artist and track.artist in artists:  # spread one artist out
                total -= 0.1
            # Only ranks the songs in the pool, so the no-repeat rules stand.
            if bonus := favourite_bonus(current_id, track.id, favoured):
                total += bonus
                why.append("you have a favourite mix for this pair")
            return total + rng.random() * 0.03, why

        total, why, best = max(((*score(t), t) for t in pool), key=lambda s: s[0])
        why = [*note, f"best of {len(pool)} (score {total:.2f})", *why]
        return _Pick(best, self.library.analysis(best.id), why)

    def _plan(
        self, state: SetState, current: Track | None, current_id: str | None, pick: _Pick,
        levels: dict[str, float],
    ) -> tuple[PlannedTransition, list[str]]:
        incoming = pick.analysis
        in_at = music.mix_in_point(incoming) if incoming else 0.0
        how: list[str] = []
        if incoming and (not music.phrase_times(incoming) or music.cuts_vocal(incoming, in_at)):
            how.append("no clear incoming phrase, using the first available start")

        def plan(transition: str, out_at: float, bars: int, rate: float) -> PlannedTransition:
            return PlannedTransition(
                from_id=current_id or pick.track.id, to_id=pick.track.id, transition=transition,
                out_at_s=max(0.0, out_at), in_at_s=max(0.0, in_at), bars=bars, stretch_ratio=rate,
                tier="clean", reason="",
            )

        if current_id is None:
            return plan("drop_on_1", 0.0, 0, 1.0), ["opening the set", *how]

        outgoing = self.library.analysis(current_id)
        duration = current.duration_s if current else 0.0
        if outgoing is None:
            out_at = max(state.position_s + LEAD_S, BLIND_PLAY_S)
            if current and current.duration_s:
                out_at = min(out_at, max(state.position_s, current.duration_s - LEAD_S))
            how.append(f"current track not analysed, leaving at {_clock(out_at)}")
        else:
            banger = levels.get(current_id, 0.0) >= 0.8 or any(
                r.hype and r.track_id == current_id for r in state.requests
            )
            out_at, point = music.mix_out_point(outgoing, state.position_s, banger, duration)
            if outgoing.vocal_confidence < music.TRUSTED_VOCALS:
                how.append("the outgoing vocal map is a guess")
            how.append(f"out at {_clock(out_at)}, {point}")
            if duration and out_at >= duration:
                return plan("drop_on_1", out_at, 0, 1.0), how

        if outgoing is None or incoming is None:
            how.append("echo out, the safe choice without both beat grids")
            return plan("echo_out", out_at, 1, 1.0), how

        gap, rate = music.tempo(outgoing.bpm, incoming.bpm)
        if gap > music.MAX_BLEND_GAP:
            how.append(f"echo out: a {gap:.0%} BPM jump is too big to blend")
            return plan("echo_out", out_at, 1, 1.0), how
        if music.has_pickup(incoming, in_at):
            early = out_at - 60 / outgoing.bpm
            if early < state.position_s or any(music.cuts_vocal(outgoing, t) for t in (early, out_at)):
                how.append("drop on the 1: the previous beat isn't clear for a pickup")
                return plan("drop_on_1", out_at, 0, rate), how
            how.append("drop on the 4: the new vocal picks up before the bar")
            return plan("drop_on_4", out_at, 0, rate), how
        if music.key_fit(outgoing.key.camelot, incoming.key.camelot) < 0.6:
            how.append("drop on the 1: the keys clash")
            return plan("drop_on_1", out_at, 0, rate), how
        fade = music.free_bars_after(incoming, in_at) < 4
        bars, why_not = music.blend_bars(outgoing, out_at, duration)
        if not bars and fade and outgoing.vocal_confidence < music.TRUSTED_VOCALS:
            # Try a later phrase with a clear ending.
            latest = music.heard_from(outgoing, state.position_s) + music.MAX_HEARD_S
            for later in music.phrase_times(outgoing):
                if later <= out_at or later > latest or music.cuts_vocal(outgoing, later):
                    continue
                bars, _ = music.blend_bars(outgoing, later, duration)
                if bars:
                    out_at = later
                    how[-1] = f"out at {_clock(later)}, waiting a phrase to end the fade between lines"
                    break
        rough = outgoing.vocal_confidence < music.TRUSTED_VOCALS
        if not bars and rough and why_not == music.VOCAL_IN_THE_WAY:
            # The vocal is only a guess, and a bare cut sounds worse than fading one (docs/MIX-FEEDBACK.md).
            # Only swap over a long open intro, or the two vocals could overlap.
            bars, fade = 8, music.free_bars_after(incoming, in_at) < 8
            how.append("the end of the blend may be mid-line")
        if not bars:
            how.append(f"drop on the 1: {why_not}")
            return plan("drop_on_1", out_at, 0, rate), how
        if fade:
            how.append("8-bar filter fade: tempo fits but the new vocal comes in early")
            return plan("filter_fade", out_at, bars, rate), how
        how.append(f"{bars}-bar bass swap: tempo and key fit and the intro is open")
        return plan("bass_swap", out_at, bars, rate), how
