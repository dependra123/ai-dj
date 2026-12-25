"""`python -m dj render-moves <a> <b>`: every wild move between two songs, as WAVs to listen to.

Each file comes with the settings that made it (moves.json) and what the rule checks measured. Moves that are
switched off are rendered too, in "not approved yet". A move with no good spot between these two songs is
skipped and says so, because its fallback would only be another covered cut.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from dj.analysis.voices import pin
from dj.config import load_config
from dj.engine.dsp import SR
from dj.engine.grid import BAR
from dj.engine.tracks import Song, StemStore
from dj.engine.transitions import TransitionContext
from dj.files import os_path

LEAST_FREE_GB = 30
BEFORE_S, AFTER_S = 12.0, 12.0
TRY_OUT = 8  # exits to try per move


def keep_stems(store: Callable[[str, str], np.ndarray]) -> Callable[[str, str], np.ndarray]:
    """Decode every stem once instead of once per clip."""
    held: dict[tuple[str, str], np.ndarray] = {}

    def load(tid: str, name: str) -> np.ndarray:
        if (tid, name) not in held:
            held[tid, name] = store(tid, name)
        return held[tid, name]

    return load


def contexts(a: Song, b: Song, move: Any, stems: StemStore, seed: int = 0) -> list[TransitionContext]:
    """The spots the live planner would consider for this move, best first."""
    from dj.engine import points

    bars = move.min_bars
    latest = a.duration_s - (bars + 1) * BAR * 60 / a.analysis.bpm
    outs = points.out_points(a.analysis, 0.0, 0.0, latest, getattr(move, "cut_beat", 0.0))
    made = []
    for blend in (move.synced, not move.synced):
        in_s, _ = points.mix_in(b.analysis, blend=blend)
        for out in outs[:TRY_OUT]:
            left = points.side(a.id, a.analysis, a.grid, out.at_s, bars * BAR, stems.names(a.id))
            fold = points.fold_for(left.bpm, b.analysis.bpm)
            right = points.side(b.id, b.analysis, b.grid, in_s, bars * BAR * fold, stems.names(b.id), fold)
            made.append(TransitionContext(left, right, bars, seed))
    return made


def disk_room(folder: Path) -> None:
    """Stop before a render when the disk it goes to is nearly full. Asked again before every file."""
    there = next(p for p in (folder.absolute(), *folder.absolute().parents) if p.exists())
    free = shutil.disk_usage(there).free / 1e9
    if free < LEAST_FREE_GB:
        raise SystemExit(f"Only {free:.0f} GB free on {there.anchor} Renders stop under {LEAST_FREE_GB} GB.")


def render_moves(a: Path, b: Path, out_dir: Path) -> list[Path]:
    from dj.engine.offline import open_song

    disk_room(out_dir)
    first, second = open_song(a), open_song(b)
    with pin(first.id, second.id):
        return _render_moves(first, second, out_dir)


def _render_moves(first: Song, second: Song, out_dir: Path) -> list[Path]:
    import soundfile as sf

    from dj.analysis.lyrics import load as load_words
    from dj.engine.align import lock_drums
    from dj.engine.offline import join
    from dj.engine.transitions.wild import MOVES
    from dj.engine.transitions.wild.rules import check, layers, off_grid_ms

    store = StemStore(load_config())
    store.gains = {first.id: first.gain, second.id: second.gain}
    for song in (first, second):
        if len(store.names(song.id)) < 4 or load_words(song.id) is None:
            raise SystemExit(f"{song.track.title} has no stems or words. Run: python -m dj stems <folder>")
    stems = keep_stems(store)
    pair = f"{_short(first.track.title)} into {_short(second.track.title)}"
    print(f"{pair}: {first.analysis.bpm:.1f} to {second.analysis.bpm:.1f} BPM, "
          f"{first.analysis.key.camelot} to {second.analysis.key.camelot}")  # fmt: skip

    written: list[Path] = []
    log: dict[str, Any] = {}
    for move in MOVES:
        disk_room(out_dir)
        begun = time.perf_counter()
        was_on = move.enabled
        move.enabled = True
        try:
            rated = [(move.fit(ctx), -i, ctx) for i, ctx in enumerate(contexts(first, second, move, store))]
        finally:
            move.enabled = was_on
        fit, _, ctx = max(rated, key=lambda x: x[:2], default=(0.0, 0, None))
        if ctx is None or fit == 0:
            print(f"  {move.name:<19} no good spot in this pair")
            continue
        if move.synced:
            ctx, _ = lock_drums(ctx, first.audio, second.audio)
        settings = move.settings(ctx)
        plan = move.replay(ctx, settings)
        chosen = time.perf_counter()
        heard = layers(plan, ctx, first.audio, second.audio, stems)
        made = heard.both
        spent = time.perf_counter() - chosen
        folder = out_dir if was_on else out_dir / "not approved yet"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{move.name} - {pair}.wav"
        sf.write(os_path(path), join(first, second, made, BEFORE_S, AFTER_S), SR, subtype="PCM_24")
        written.append(path)
        problems = check(plan, ctx, heard, move.name)
        lead = min(BEFORE_S, made.a_from / SR)
        grid = {
            deck: off_grid_ms(heard, plan, deck, *span)  # type: ignore[arg-type]
            for deck, span in (("a", (plan.start, plan.land)), ("b", (plan.land, plan.tail_end)))
        }
        log[path.name] = {
            "fit": round(fit, 3), "settings": settings, "seed": ctx.seed, "bars": ctx.bars,
            "out": [ctx.out.track_id, ctx.out.cue_s, ctx.out.bpm],
            "in": [ctx.in_.track_id, ctx.in_.cue_s, ctx.in_.bpm],
            "grid_ms": grid, "problems": [vars(p) for p in problems],
            "plan_s": round(chosen - begun, 2), "render_s": round(spent, 2),
        }  # fmt: skip
        print(f"  {move.name:<19} fit {fit:.2f}  starts {lead + made.start / SR:5.1f}s  lands "
              f"{lead + made.land / SR:5.1f}s  grid {grid['a']} / {grid['b']} ms  {plan.notes}")  # fmt: skip
        for problem in problems:
            print(f"      rule {problem.rule} at beat {problem.beat:.1f}: {problem.what}")
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(os_path(out_dir / f"moves - {pair}.json"), "w", encoding="utf-8") as file:
        json.dump(log, file, indent=1)
    return written


def _short(title: str) -> str:
    """The song's name without its number, artists and features, safe for a file name."""
    name = re.split(r"\s*[(\[]", title.split(" - ")[-1])[0]
    return re.sub(r'[<>:"/\\|?*]', "", name).strip() or "song"



