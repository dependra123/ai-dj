"""Silent live endurance check. Run from engine with DJ_LIBRARY and DJ_DATA_DIR set."""

import argparse
import time
from collections import Counter
from dataclasses import replace
from unittest.mock import patch

import numpy as np

from dj.analysis import lyrics
from dj.analysis.stems import hit_times_ms, usual_offset_ms
from dj.brain.chaos import ChaosDial
from dj.config import load_config
from dj.engine import live
from dj.engine.dsp import SR
from dj.engine.output import BLOCK, PLAY, READ, Output, pa_callback
from dj.engine.tracks import FolderTracks, cached_analysis
from dj.engine.transitions.wild.rules import HEARD_DB, carry_db, holes


def offset(blend):
    """Typical hit offset in the first 24 beats from the actual drop, including the solo continuation."""
    made = blend.made
    beat = 60 / made.tempo.bpm_after(made.plan.land)
    size = round(24 * beat * SR)
    audio = np.concatenate((made.audio[made.land :], blend.new.audio[made.b_to : made.b_to + size]))
    hits = np.array(hit_times_ms(audio[:size], SR)) / 1000
    return usual_offset_ms((hits - np.round(hits / beat) * beat) * 1000, least=4)


class Session(live.Engine):
    busy = False
    force = False

    def _mixdown(self, choice, old, new, *rest):
        made = super()._mixdown(choice, old, new, *rest)
        if made is None:
            return None
        # Rule 2. Is either song audible on the other side of the drop?
        plan = made.plan
        left = replace(plan, clips=tuple(c for c in plan.clips if c.deck == "a"), overlays=())
        before = live.mixdown(left, choice.ctx, old.audio, new.audio, self._stems).audio
        self.cover[id(made)] = carry_db(made, before), holes(made, old.audio, new.audio)
        return made

    def _prepare(self, *args):
        self.busy = True
        try:
            if self.force:
                self.go_crazy()
            super()._prepare(*args)
        finally:
            self.busy = False


def landed(hits):
    return sum(value is not None and abs(value) <= 20 for value in hits)


def run(force=False, extend=False):
    config = load_config()
    shelf = FolderTracks(config.library)
    tracks = shelf.tracks()
    assert len(tracks) == 32
    assert all(cached_analysis(config, t.id) and lyrics.load(t.id) for t in tracks)
    tracks.sort(key=lambda t: (cached_analysis(config, t.id).bpm, t.id))
    engine = Session(config, tracks=shelf, output="null", chaos=ChaosDial(), seed=3)
    engine.cover = {}
    engine.force = force
    engine.set_chaos(3)
    for track in tracks * 3:
        engine.queue(track.id, "end")
    counts = Counter()
    problems = Counter()
    hits = []
    ring = engine.ring
    sink = np.zeros(BLOCK * 2, np.float32)
    times = np.zeros(3)
    call = pa_callback.ctypes

    def observe(envelope):
        event = envelope.root
        if event.type == "error":
            problems[event.code] += 1
            print(event)
        elif event.type == "decision":
            if event.kind == "reject":
                print("rejected", event.reason)
            if event.kind == "chaos":
                print("dial", event.reason)
            trouble = event.kind in ("late", "fallback", "start", "last_resort")
            if trouble or event.reason.startswith("No mix"):
                problems[event.kind] += 1
                print(event)

    engine.subscribe(observe)
    started = time.perf_counter()
    last = None
    pending = None
    finish = 0
    extra = False
    with patch.object(live, "NullOutput", Output):
        try:
            engine.start()
            engine.play()
            due = time.perf_counter()
            while time.perf_counter() - started < 1200:
                frame = int(ring.head[READ])
                if not extra and frame >= 2700 * SR:
                    print("45 minutes", counts, hits, problems, engine.stats(), time.perf_counter() - started)
                    if force or not extend:
                        break
                    extra = True
                if extra and ((landed(hits) >= 10 and frame >= finish) or frame >= 5400 * SR):
                    break
                if not ring.head[PLAY]:
                    time.sleep(0.005)
                    due = time.perf_counter()
                    continue
                upcoming = engine._next
                if upcoming and frame >= upcoming.blend.at and last != upcoming.blend.at:
                    pending = upcoming
                    last = upcoming.blend.at
                    if extra:
                        engine.go_crazy()
                if pending and frame >= pending.blend.at + pending.blend.made.land:
                    blend = pending.blend
                    counts[blend.name] += 1
                    plan = blend.made.plan
                    if "covered cut" in plan.notes:
                        problems["covered fallback"] += 1
                    if blend.tier != "clean":
                        hits.append(offset(blend))
                        finish = frame + round(24 * 60 / blend.made.tempo.bpm_after(plan.land) * SR)
                    cover, gaps = engine.cover.pop(id(blend.made))
                    problems["holes"] += len(gaps)
                    if cover < HEARD_DB:
                        problems["bare"] += 1
                    print(round(frame / SR, 1), blend.old.track.title[:15], blend.name, blend.tier,
                          blend.new.track.title[:15], round(pending.planned.in_at_s, 2), cover,
                          hits[-1:] if blend.tier != "clean" else "", plan.notes, problems)
                    pending = None
                fast = upcoming and not engine.busy
                speed = 55 if fast else 1
                due += BLOCK / SR / speed
                wait = due - time.perf_counter()
                if wait > 0.002:
                    time.sleep(wait)
                if wait < -0.025:
                    due = time.perf_counter()
                times[2] = time.perf_counter()
                call(None, sink.ctypes.data, BLOCK, times.ctypes.data, 0, ring.address)
            print("landings", landed(hits), "of", len(hits), "missing", hits.count(None))
            print("end", counts, hits, problems, engine.stats(), time.perf_counter() - started)
        finally:
            engine.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go-crazy", action="store_true", help="request a trick for each pair")
    parser.add_argument("--extend", action="store_true", help="continue to ten measured landings")
    args = parser.parse_args()
    run(args.go_crazy, args.extend)
