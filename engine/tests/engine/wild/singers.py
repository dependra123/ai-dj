"""Synthetic songs with stems and words: clicks for drums, tones for the rest, bursts for syllables.

Every bar pair carries one sung line (beats 0 to 6.4 or 4.8) and a pause. Nothing comes from a real song.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np
import soundfile as sf

from dj.analysis import lyrics
from dj.config import load_config
from dj.contracts import Analysis, MusicalKey, Section, Track
from dj.engine import points
from dj.engine.dsp import SR
from dj.engine.tracks import Song, StemStore, load_song
from dj.engine.transitions import TransitionContext

SECONDS = 130.0
STEMS = ("drums", "bass", "vocals", "other")


@dataclass(frozen=True)
class Singer:
    song: Song
    stems: dict[str, np.ndarray]
    words: lyrics.Lyrics


def singer(tid: str, bpm: float, channel: int, first: float = 0.5, key: str = "8A",
           prefix: str = "w", tune: int = 0,
           early_s: float = 0.0) -> Singer:  # fmt: skip
    beat = 60 / bpm
    beats = np.arange(first, SECONDS - 0.2, beat)
    size = round(SECONDS * SR)
    t = np.arange(size) / SR

    # A steady wash under the clicks, like cymbals and room sound: real drums are never silent between hits.
    drums = (0.12 * np.sin(2 * np.pi * 7000 * t)).astype(np.float32)
    n = np.arange(1200) / SR
    click = (0.5 * np.cos(2 * np.pi * 1500 * n) * np.exp(-n * 200)).astype(np.float32)
    for at in beats:
        i = round((at - early_s) * SR)  # real drums often sit a little ahead of the measured grid
        drums[i : i + len(click)] += click[: size - i]
    bass = (0.18 * np.sin(2 * np.pi * 60 * t)).astype(np.float32)
    up = 2 ** (tune / 12)  # the melody moved away from the voice
    other = (0.08 * np.sin(2 * np.pi * 440 * up * t) + 0.08 * np.sin(2 * np.pi * 523.25 * up * t)).astype(
        np.float32
    )

    vocals = np.zeros(size, np.float32)
    words: list[lyrics.Word] = []
    notes: list[lyrics.Note] = []
    for bar in range(0, len(beats) // 4 - 1, 2):
        begin = beats[bar * 4]
        # Words of 0.8 beats, one a beat. Every other line ends on a held one, the rest a beat earlier.
        spans = [(float(i), i + 0.8) for i in range(5)] + ([(5.0, 6.4)] if bar % 4 == 0 else [])
        for k, (s, e) in enumerate(spans):
            start, end = begin + s * beat, begin + e * beat
            i, j = round(start * SR), min(size, round(end * SR))
            tone = np.arange(j - i) / SR
            ramp = np.minimum(1, np.minimum(tone, tone[::-1]) / 0.01)
            vocals[i:j] += (0.15 * ramp * np.sin(2 * np.pi * 440 * tone)).astype(np.float32)
            words.append(lyrics.Word(start=start, end=end, text=f"{prefix}{bar}x{k}", confidence=0.9))
        held = begin + 5 * beat, begin + 6.4 * beat
        if bar % 4 == 0 and held[1] - held[0] >= 0.5:
            notes.append(lyrics.Note(start=held[0], end=held[1], midi=69.0, wobble=0.05, level=1.0))

    voice = lyrics.voice_level(vocals, SR)
    good, unknown = lyrics.sort_out(words, voice, SECONDS)
    found = lyrics.Lyrics(
        version=lyrics.LYRICS_VERSION, track_id=tid, model="synthetic", duration_s=SECONDS, words=good,
        unknown=unknown, lines=lyrics.make_lines(good, unknown, voice, SECONDS), notes=notes, voice=voice,
    )  # fmt: skip

    def one_side(mono: np.ndarray) -> np.ndarray:
        both = np.zeros((size, 2), np.float32)
        both[:, channel] = mono
        return both

    stems = {name: one_side(x) for name, x in zip(STEMS, (drums, bass, vocals, other), strict=True)}
    analysis = Analysis(
        track_id=tid, version=2, bpm=bpm, bpm_confidence=1, beats=beats.tolist(),
        downbeats=beats[::4].tolist(),
        phrases=list(range(0, len(beats[::4]), 8)), sections=[Section(start=0, end=SECONDS, label="unknown")],
        energy_per_bar=[0.5] * len(beats[::4]), vocal_spans=[], vocal_free=[], vocal_confidence=1,
        key=MusicalKey(camelot=key, name=key, confidence=1), loudness_lufs=-14, gain_db_to_target=0,
    )  # fmt: skip
    track = Track(
        id=tid, path=f"{tid}.wav", title=tid[:2], artist="Test", album="", duration_s=SECONDS, sample_rate=SR,
        added_at="",
    )  # fmt: skip
    return Singer(load_song(track, analysis, sum(stems.values())), stems, found)


def save(one: Singer) -> None:
    """Into the cache DJ_DATA_DIR points at, as the overnight pass would."""
    from dj.analysis.cache import write_model

    folder = load_config().track_cache(one.song.id) / "stems"
    os.makedirs(folder, exist_ok=True)
    for name, audio in one.stems.items():
        sf.write(folder / f"{name}.flac", audio, SR, subtype="PCM_24")
    write_model(lyrics.path_of(one.song.id), one.words)


def context(a: Singer, b: Singer, bars: int, seed: int = 1, phrase: int = 1) -> TransitionContext:
    """Out on a phrase of a, in on phrase 1 of b (so there is music before the cue)."""
    store = StemStore(load_config())
    out_s = points.phrase_starts(a.song.analysis)[phrase]
    in_s = points.phrase_starts(b.song.analysis)[1]
    left = points.side(a.song.id, a.song.analysis, a.song.grid, out_s, bars * 4, store.names(a.song.id))
    fold = points.fold_for(left.bpm, b.song.analysis.bpm)
    right = points.side(
        b.song.id, b.song.analysis, b.song.grid, in_s, bars * 4 * fold, store.names(b.song.id), fold
    )
    return TransitionContext(left, right, bars, seed)


def loader(*singers: Singer):
    held = {one.song.id: one.stems for one in singers}
    return lambda tid, name: held[tid][name]
