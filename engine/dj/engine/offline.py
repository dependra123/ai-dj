"""Phase 2: render one transition to a WAV through the same mixdown the live engine uses."""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import soundfile as sf

from dj.analysis.voices import pin
from dj.config import load_config
from dj.contracts import Track
from dj.engine import points
from dj.engine.align import lock_drums
from dj.engine.dsp import SR, Limiter
from dj.engine.grid import BAR
from dj.engine.mixdown import Rendered, mixdown
from dj.engine.stretch import slice_padded
from dj.engine.tracks import Song, StemStore, get_analysis, load_song
from dj.engine.transitions import REGISTRY, TransitionContext
from dj.files import os_path, track_id

BEFORE_S, AFTER_S = 20.0, 25.0


def open_song(path: Path) -> Song:
    tid = track_id(path)
    analysis = get_analysis(load_config(), tid, path)
    track = Track(
        id=tid,
        path=str(path),
        title=path.stem,
        artist="",
        album="",
        duration_s=0,
        sample_rate=SR,
        added_at="",
    )
    return load_song(track, analysis)


def context(
    a: Song, b: Song, name: str, bars: int, stems: StemStore | None = None
) -> tuple[TransitionContext, str]:
    """Pick both cue points for this move. Leaves a after its first hook, 60 to 90 s in when it can."""
    move = REGISTRY[name]
    latest = a.duration_s - (bars + 1) * BAR * 60 / a.analysis.bpm
    options = points.out_points(a.analysis, 0.0, 0.0, latest, getattr(move, "cut_beat", 0.0))
    options = [p for p in options if 58 <= p.at_s <= 92] or options
    if not options:
        raise ValueError(f"{a.track.title} has no phrase start with {bars} bars after it")
    out = options[0]
    in_s, in_why = points.mix_in(b.analysis, blend=getattr(move, "synced", False))
    has = (stems.names(a.id), stems.names(b.id)) if stems else (frozenset[str](), frozenset[str]())
    left = points.side(a.id, a.analysis, a.grid, out.at_s, bars * BAR, has[0])
    fold = points.fold_for(left.bpm, b.analysis.bpm)
    right = points.side(b.id, b.analysis, b.grid, in_s, bars * BAR * fold, has[1], fold)
    return TransitionContext(left, right, bars), f"out: {out.reason}; in: {in_why} at {in_s:.1f}s"


def join(
    a: Song, b: Song, made: Rendered, before_s: float = BEFORE_S, after_s: float = AFTER_S
) -> np.ndarray:
    """The end of a, the transition, and the start of b as one limited signal."""
    lead = min(round(before_s * SR), made.a_from)
    parts = (
        a.audio[made.a_from - lead : made.a_from],
        made.audio,
        slice_padded(b.audio, made.b_to, min(round(after_s * SR), max(0, len(b.audio) - made.b_to))),
    )
    return Limiter().run(np.concatenate(parts))


def render_offline(a: Path, b: Path, transition: str, out_wav: Path, bars: int = 8) -> None:
    if transition not in REGISTRY:
        raise SystemExit(f"No transition called {transition}. There are: {', '.join(sorted(REGISTRY))}")
    first, second = open_song(a), open_song(b)
    with pin(first.id, second.id):
        _render(first, second, transition, out_wav, bars)


def _render(first: Song, second: Song, transition: str, out_wav: Path, bars: int) -> None:
    stems = StemStore(load_config())
    stems.gains = {first.id: first.gain, second.id: second.gain}
    ctx, why = context(first, second, transition, max(bars, REGISTRY[transition].min_bars), stems)
    if getattr(REGISTRY[transition], "synced", False) and (problem := points.why_not_synced(ctx)):
        logging.getLogger("dj.engine").warning("Blending anyway because you asked for it: %s.", problem)
    if getattr(REGISTRY[transition], "synced", False):
        ctx, note = lock_drums(ctx, first.audio, second.audio)
        why += f", {note}" if note else ""
    made = mixdown(REGISTRY[transition].render(ctx), ctx, first.audio, second.audio, stems)
    mix = join(first, second, made)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(os_path(out_wav), mix, SR, subtype="PCM_24")

    lead = min(BEFORE_S, made.a_from / SR)
    print(f"A  {first.track.title}: {ctx.out.bpm:.2f} BPM, {first.analysis.loudness_lufs:.1f} LUFS")
    print(f"B  {second.track.title}: {ctx.in_.bpm:.2f} BPM, {second.analysis.loudness_lufs:.1f} LUFS")
    print(f"{transition}, {ctx.bars} bars, B matches A at {ctx.out.bpm / ctx.in_bpm:.4f}x. {why}")
    for label, at in (
        ("start", made.start),
        ("peak", made.peak),
        ("end", made.end),
        ("B alone", len(made.audio)),
    ):
        print(f"  {label:<8} {lead + at / SR:7.2f}s in {out_wav.name}")
    print(f"  peak level {20 * np.log10(np.abs(mix).max() + 1e-9):.1f} dBFS -> {out_wav}")
