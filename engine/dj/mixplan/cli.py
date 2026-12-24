"""`python -m dj plan-mixes`. Also `python -m dj.mixplan.cli`, which takes the same arguments."""

from __future__ import annotations

import argparse
import multiprocessing
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path

from dj.config import Config, load_config
from dj.contracts import Analysis, MixRecipe, Track
from dj.mixplan import store
from dj.mixplan.store import PairPlan

SET_SONGS = 25


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--top", type=int, help="only this many likely next songs for each song")
    parser.add_argument("--limit", type=int, help="only the first so many pairs")
    parser.add_argument("--workers", type=int, choices=(1, 2, 3, 4), default=2)
    parser.add_argument("--report", action="store_true", help="only show what is planned already")
    parser.add_argument("--verify", action="store_true",
                        help="play every kept mix again in new processes and compare the sound")  # fmt: skip
    parser.add_argument("--wav", type=Path, metavar="FOLDER", help="write the best mixes there as WAV files")
    parser.add_argument("--wavs", type=int, default=10, help="how many (default 10)")


def run(args: argparse.Namespace, ratings: Iterable[object] = ()) -> int:
    from dj.brain.setbuilder import SetBuilder
    from dj.engine.tracks import FolderTracks
    from dj.files import library_info
    from dj.mixplan import plan
    from dj.mixplan.pairs import likely
    from dj.mixplan.score import Rating

    config = load_config()
    info = library_info(config.library)
    if info.status != "ok":
        print(info.message, file=sys.stderr)
        return 1
    tracks = FolderTracks(config.library).tracks()
    analyses, waiting = plan.measured_songs(config, tracks)
    if waiting:
        print(f"{len(waiting)} song(s) left out until `dj analyze` and `dj stems` have measured them.")
    places = _playlist(config, SetBuilder)
    pairs = likely(analyses, places, args.top)[: args.limit]
    if not pairs:
        print("Fewer than two measured songs, so there is nothing to plan.")
        return 1
    thumbs = [rating for rating in ratings if isinstance(rating, Rating)]

    code = 0
    if not (args.report or args.verify or args.wav):
        try:
            done = plan.run(config, tracks, pairs, workers=args.workers, ratings=thumbs, say=_say)
        except TimeoutError:
            print("Another planner is already running.", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            print("Stopped. Run it again to carry on.")
            return 130
        print(f"{done.done} pairs planned in {done.seconds:.0f}s, {done.ready} were ready, "
              f"{done.left} left over.")  # fmt: skip
        if done.done:
            each = done.work_s / done.done
            total = len(analyses) * (len(analyses) - 1)
            hours = total * each / args.workers / 3600
            print(f"{each:.1f}s of work a pair; all {total} pairs take about {hours:.1f} hours "
                  f"with {args.workers} worker(s).")  # fmt: skip
        code = 1 if done.problems else 0

    wanted = set(pairs)
    plans = [p for p in store.load_all(config) if (p.from_id, p.to_id) in wanted]
    if args.report or args.verify or args.wav:
        current = plan.current_plans(config, tracks, plans)
        if len(current) < len(plans):
            print(f"{len(plans) - len(current)} of {len(plans)} plans are out of date and skipped. "
                  "Run it without options to make them again.")  # fmt: skip
        plans = current
    if args.verify:
        return _verify(config, tracks, plans, args.workers)
    if args.wav:
        _write_wavs(config, tracks, plans, args.wav, args.wavs)
        return 0
    _show(plans, {t.id: t for t in tracks}, analyses)
    return code


def _say(text: str) -> None:
    print(text, flush=True)


def _playlist(config: Config, builder: type) -> dict[str, list[int]]:
    """Places in the latest imported playlist. A library that was never scanned has none."""
    from dj.brain import Library

    if not config.db_path.exists():
        return {}
    places: dict[str, list[int]] = builder(Library(config.db_path)).playlist_positions()
    return places


# --- report ---


def shares(moves: Iterable[str]) -> str:
    counted = Counter(moves)
    total = max(1, sum(counted.values()))
    return ", ".join(f"{name} {n} ({n / total:.0%})" for name, n in counted.most_common()) or "none"


def simulate(
    plans: Sequence[PairPlan], analyses: dict[str, Analysis], songs: int, chaos: int, seed: int
) -> list[MixRecipe | None]:
    """A set through the planned pairs: the likeliest unplayed song each time, dice as the live dial rolls."""
    from dj.brain.chaos import ChaosDial
    from dj.contracts import ChaosContext, WildCandidate
    from dj.engine.points import MIN_PLAY_S
    from dj.mixplan.best import choose
    from dj.mixplan.pairs import likely

    kept = {(p.from_id, p.to_id): p.kept for p in plans}
    after: dict[str, list[str]] = {}
    for a, b in likely(analyses):
        if (a, b) in kept:
            after.setdefault(a, []).append(b)
    if not after:
        return []
    now = sorted(after)[seed % len(after)]
    played, since, entered = [now], 0, 0.0
    recent: list[str] = []
    made: list[MixRecipe | None] = []
    dial = ChaosDial()
    while len(made) < songs - 1:
        options = [b for b in after.get(now, []) if b not in played[-20:]]
        if not options:
            break
        to = options[0]
        recipes = [r for r in kept[now, to] if r.settings["mix"]["leaves_s"] >= entered + MIN_PLAY_S]
        tricks = {r.transition: r.score for r in recipes if r.tier != "clean"}
        decision = dial.decide(ChaosContext(
            level=chaos, transitions_since_wild=since, both_analysed=True, stems_ready=True, bars_to_phrase=0,
            cuts_vocal=False, energy_trend="flat",
            candidates=[WildCandidate(move=m, fit=s) for m, s in tricks.items()],
            last_move=recent[-1] if recent else None, go_crazy=False, hype_request=False,
            seed=seed * 1000 + len(made),
        ))  # fmt: skip
        # The song came in where the last mix put it, and gets to play for a while first.
        if decision.go:
            recipes = [r for r in recipes if r.transition == decision.move]
        found = choose(recipes, chaos if decision.go else 0, recent)
        made.append(found)
        entered = found.settings["mix"]["entry_s"] if found else 0.0
        if found:
            recent.append(found.transition)
            since = 0 if found.tier != "clean" else since + 1
        now = to
        played.append(to)
    return made


def _show(plans: list[PairPlan], tracks: dict[str, Track], analyses: dict[str, Analysis]) -> None:
    kept = [recipe for plan in plans for recipe in plan.kept]
    print(f"\n{len(plans)} pairs planned, {len(kept)} mixes kept.")
    print(f"First choice of each pair: {shares(p.kept[0].transition for p in plans if p.kept)}")
    print(f"All kept:                  {shares(r.transition for r in kept)}")
    calm = [next((r for r in p.kept if r.tier == "clean"), None) for p in plans]
    print(f"Best calm mix of each pair: {shares(r.transition for r in calm if r)}")
    for chaos in (0, 1, 3):
        made = simulate(plans, analyses, SET_SONGS, chaos, seed=3)
        moves = [r.transition if r else "live choice" for r in made]
        print(f"A set of {len(made) + 1} songs at chaos {chaos}: {shares(moves)}")
    empty = [plan for plan in plans if not plan.kept]
    print(f"{len(empty)} pairs have no mix that passes every check:")
    for plan in empty:
        print(f"  {tracks[plan.from_id].title} into {tracks[plan.to_id].title}")
    no_calm = sum(1 for plan, best in zip(plans, calm, strict=True) if best is None and plan.kept)
    print(f"{no_calm} more have a trick but no calm mix.")


# --- proof and listening ---


def _again(job: tuple[Config, dict[str, Track], list[MixRecipe]]) -> list[tuple[str, str]]:
    """In a process of its own: (recipe id, what is different) for every recipe that isn't the same."""
    from dj.mixplan.plan import Shelf, step_aside
    from dj.mixplan.recipe import audio_hash, replay

    config, tracks, recipes = job
    step_aside()
    shelf = Shelf(config, tracks)
    wrong = []
    for recipe in recipes:
        try:
            old, new = shelf.song(recipe.from_id), shelf.song(recipe.to_id)
            now = audio_hash(replay(recipe, old, new, shelf.stems, shelf.bank).made)
            if now != recipe.audio_hash:
                wrong.append((recipe.id, f"{recipe.transition} sounds different: {now}"))
        except Exception as error:
            wrong.append((recipe.id, f"{recipe.transition}: {type(error).__name__}: {error}"))
    return wrong


def _verify(config: Config, tracks: list[Track], plans: list[PairPlan], workers: int) -> int:
    recipes = [recipe for plan in plans for recipe in plan.kept]
    if not recipes:
        print("Nothing was verified: there are no up-to-date mixes to play again.", file=sys.stderr)
        return 1
    shelf = {track.id: track for track in tracks}
    parts = [recipes[i * len(recipes) // workers : (i + 1) * len(recipes) // workers] for i in range(workers)]
    context = multiprocessing.get_context("spawn")
    with context.Pool(workers) as pool:
        found = pool.map(_again, [(config, shelf, part) for part in parts], chunksize=1)
    wrong = [one for part in found for one in part]
    print(f"{len(recipes) - len(wrong)} of {len(recipes)} kept mixes replay to the same sound.")
    for key, what in wrong:
        print(f"  {key}: {what}")
    return 1 if wrong else 0


def _write_wavs(
    config: Config, tracks: list[Track], plans: list[PairPlan], folder: Path, count: int
) -> None:
    """The best mixes, as many different moves as possible, with 12 s of music around each."""
    import soundfile as sf

    from dj.engine.dsp import SR
    from dj.engine.offline import join
    from dj.files import os_path
    from dj.mixplan.plan import Shelf
    from dj.mixplan.recipe import replay

    shelf = Shelf(config, {track.id: track for track in tracks})
    ranked = sorted((r for plan in plans for r in plan.kept), key=lambda r: (-r.score, r.id))
    used: Counter[str] = Counter()
    heard: Counter[str] = Counter()
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(1, min(count, len(ranked)) + 1):
        best = min(ranked, key=lambda r: (used[r.transition], heard[r.from_id] + heard[r.to_id], -r.score))
        ranked.remove(best)
        used[best.transition] += 1
        heard.update((best.from_id, best.to_id))
        old, new = shelf.song(best.from_id), shelf.song(best.to_id)
        made = replay(best, old, new, shelf.stems, shelf.bank).made
        names = " into ".join(_plain(shelf.tracks[tid].title) for tid in (best.from_id, best.to_id))
        path = folder / f"{number:02d} {best.transition} - {names}.wav"
        sf.write(os_path(path), join(old, new, made, 12, 12), SR, subtype="PCM_16")
        print(f"{path.name}: {best.reason}")


def _plain(title: str) -> str:
    return "".join(c for c in title.split("(")[0] if c.isalnum() or c in " -_").strip()[:40] or "song"


def main() -> int:
    parser = argparse.ArgumentParser(prog="plan-mixes", description=__doc__)
    add_arguments(parser)
    return run(parser.parse_args())


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
