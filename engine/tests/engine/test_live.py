"""The whole engine on click songs. A fake device pulls audio as fast as the render thread can make it."""

import threading
import time

import numpy as np
import pytest
from click_songs import click_song, click_times

import dj.engine.live as live
from dj.config import Config
from dj.contracts import Palette, PaletteColor, PlannedTransition, Vibe
from dj.engine.dsp import SR
from dj.engine.output import BLOCK, PLAY, Output, pa_callback
from dj.engine.tracks import shifted
from dj.engine.transitions import REGISTRY
from dj.engine.transitions.clean import DropOnOne

IDS = {bpm: f"{i:016x}" for i, bpm in enumerate((100, 98, 120, 90), start=1)}


class FastDevice(Output):
    """Keeps what it plays. Runs on a clock of its own, so a minute takes a second or so."""

    latency_s = 0.02

    def __init__(self, ring):
        super().__init__(ring)
        self.heard: list[np.ndarray] = []
        self.now = 0.0

    def pull(self, seconds: float) -> None:
        times = np.zeros(3)
        for _ in range(round(seconds * SR / BLOCK)):
            limit = time.monotonic() + 5
            while self.ring.ahead < BLOCK and time.monotonic() < limit:
                time.sleep(0.001)
            block = np.zeros((BLOCK, 2), np.float32)
            times[2] = self.now + self.latency_s
            pa_callback.ctypes(None, block.ctypes.data, BLOCK, times.ctypes.data, 0, self.ring.address)
            self.heard.append(block)
            self.now += BLOCK / SR


class Shelf:
    def __init__(self, songs):
        self.songs = {song.id: song for song in songs}

    def track(self, track_id):
        return self.songs[track_id].track if track_id in self.songs else None

    def tracks(self):
        return [song.track for song in self.songs.values()]


def no_art(track):
    roles = ("core", "edge", "glow", "accent", "shadow")
    colors = [PaletteColor(hex="#ffffff", oklab=[1, 0, 0], weight=0.2, role=role) for role in roles]
    vibe = Vibe(brightness=0, saturation=0, warmth=0, contrast=0, texture=0)
    return Palette(track_id=track.id, version=1, colors=colors, is_monochrome=True), vibe, False


@pytest.fixture
def rig(tmp_path, monkeypatch):
    songs = [click_song(bpm, 150, tid=tid) for bpm, tid in IDS.items()]
    shelf = Shelf(songs)
    monkeypatch.setattr(live, "get_analysis", lambda config, tid, path: shelf.songs[tid].analysis)
    monkeypatch.setattr(live, "load_song", lambda track, found: shelf.songs[track.id].with_analysis(found))
    monkeypatch.setattr(live, "PLAN_WAIT_S", 0.2)
    config = Config(library=None, test_audio=None, data_dir=tmp_path, out_dir=tmp_path)
    engine = live.Engine(config, tracks=shelf, art=no_art, output="null", seed=1)
    device = FastDevice(engine.ring)
    monkeypatch.setattr(live, "NullOutput", lambda ring: device)
    events = []
    engine.subscribe(lambda event: events.append(event.root))
    yield engine, device, events
    engine.stop()


def wait_for(check, seconds=20.0):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError("timed out")


def named(events, kind):
    return [event for event in events if event.type == kind]


def test_a_queued_song_is_mixed_in_on_the_phrase(rig):
    engine, device, events = rig
    engine.queue(IDS[100], "end")
    engine.queue(IDS[120], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "next_up"))
    plan = named(events, "next_up")[0].transition
    assert (plan.from_id, plan.to_id) == (IDS[100], IDS[120])
    assert plan.transition != "bass_swap"  # 20% apart
    assert (plan.out_at_s - 0.5) % (32 * 0.6) == pytest.approx(0, abs=1e-6)
    out = plan.out_at_s
    device.pull(out + 12)
    mix = np.concatenate(device.heard)[:, 0]
    heard = click_times(mix, 0.3)
    first = 0.5 + 0.6 * np.arange(200)
    old = heard[heard < out - 1]
    assert np.abs(old[:, None] - first).min(axis=1).max() < 1.5 / SR
    assert len(old) == round((out - 0.5) / 0.6) - 1
    new = heard[heard > out + 6]
    gaps = np.diff(new)
    assert gaps == pytest.approx(0.5, abs=2 / SR)
    assert engine.stats()["underruns"] == 0


def test_events_arrive_in_order_with_their_frames_time(rig):
    engine, device, events = rig
    engine.queue(IDS[100], "end")
    engine.queue(IDS[120], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "next_up"))
    out = named(events, "next_up")[0].transition.out_at_s
    device.pull(out + 10)
    wait_for(lambda: any(e.type == "transition" and e.phase == "end" for e in events))
    wait_for(lambda: len(named(events, "now_playing")) == 2)
    phases = [e.phase for e in named(events, "transition")]
    assert phases == ["start", "peak", "end"]
    assert [e.track.id for e in named(events, "now_playing")] == [IDS[100], IDS[120]]
    assert [e.deck for e in named(events, "now_playing")] == ["a", "b"]
    wait_for(lambda: named(events, "queue")[-1].items == [])
    assert named(events, "telemetry")


def test_plan_from_the_brain_is_followed(rig):
    engine, device, events = rig
    engine.queue(IDS[100], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "now_playing"))
    engine.plan(
        PlannedTransition(
            from_id=IDS[100], to_id=IDS[90], transition="filter_fade", out_at_s=0.5 + 19.2 * 3 + 0.3,
            in_at_s=0.5, bars=4, stretch_ratio=1, tier="clean", reason="test plan",
        )
    )  # fmt: skip
    wait_for(lambda: any(e.transition.to_id == IDS[90] for e in named(events, "next_up")))
    plan = named(events, "next_up")[-1].transition
    assert plan.transition == "filter_fade" and plan.bars == 4
    assert plan.out_at_s == pytest.approx(0.5 + 19.2 * 3)  # pulled back onto the phrase
    assert "test plan" in plan.reason and "moved to a safe phrase start" in plan.reason


@pytest.mark.slow
def test_a_stale_plan_is_ignored_and_the_engine_picks_for_itself(rig):
    engine, _, events = rig
    engine.queue(IDS[100], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "now_playing"))
    engine.plan(
        PlannedTransition(
            from_id=IDS[120], to_id=IDS[90], transition="drop_on_1", out_at_s=50, in_at_s=0, bars=1,
            stretch_ratio=1, tier="clean", reason="late",
        )
    )  # fmt: skip
    wait_for(lambda: named(events, "next_up"))
    assert any("Ignored a plan" in e.reason for e in named(events, "decision"))


def test_skip_leaves_on_the_next_phrase(rig):
    engine, device, events = rig
    engine.queue(IDS[100], "end")
    engine.queue(IDS[120], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "next_up"))
    device.pull(5)
    engine.skip()
    wait_for(lambda: len(named(events, "next_up")) == 2)
    plan = named(events, "next_up")[-1].transition
    assert plan.out_at_s == pytest.approx(0.5 + 19.2)
    device.pull(20)
    wait_for(lambda: len(named(events, "now_playing")) == 2)


def test_queue_next_replaces_what_was_lined_up(rig):
    engine, _, events = rig
    engine.queue(IDS[100], "end")
    engine.queue(IDS[120], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "next_up"))
    engine.queue(IDS[90], "next")
    wait_for(lambda: named(events, "next_up")[-1].transition.to_id == IDS[90])
    assert [i.track.id for i in engine.state().queue] == [IDS[90], IDS[120]]
    assert len([s for s in engine.mixer.segments if isinstance(s, live.Blend)]) == 1


def test_song_with_no_way_out_is_followed_without_a_dropout(rig):
    engine, device, events = rig
    engine.queue(IDS[100], "end")
    engine.start()
    engine.play()
    wait_for(lambda: engine.ring.head[PLAY])
    device.pull(149)
    engine.queue(IDS[120], "end")
    time.sleep(0.5)
    device.pull(8)
    wait_for(lambda: len(named(events, "now_playing")) >= 2)
    assert sum("No mix out" in e.reason for e in named(events, "decision")) <= 1
    assert engine.stats()["underruns"] == 0


def test_the_brains_opener_starts_the_set_once(rig):
    engine, _, events = rig
    opener = PlannedTransition(
        from_id=IDS[90], to_id=IDS[90], transition="drop_on_1", out_at_s=0, in_at_s=0.5, bars=0,
        stretch_ratio=1, tier="clean", reason="opener",
    )  # fmt: skip
    engine.plan(opener)
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "next_up"))
    assert named(events, "now_playing")[0].track.id == IDS[90]
    assert engine.mixer.segments[0].source == round(0.5 * SR)
    assert named(events, "next_up")[0].transition.to_id != IDS[90]


def test_a_plan_that_arrives_while_another_renders_is_not_lost(rig, monkeypatch):
    engine, _, events = rig
    real, plans = live.mixdown, []

    def plan_for(tid):
        return PlannedTransition(
            from_id=IDS[100], to_id=tid, transition="drop_on_1", out_at_s=57, in_at_s=0.5, bars=1,
            stretch_ratio=1, tier="clean", reason="brain",
        )  # fmt: skip

    def slow(*args):
        if not plans:
            plans.append(1)
            engine.plan(plan_for(IDS[90]))
        return real(*args)

    monkeypatch.setattr(live, "mixdown", slow)
    engine.queue(IDS[100], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "now_playing"))
    engine.plan(plan_for(IDS[120]))
    wait_for(lambda: named(events, "next_up") and named(events, "next_up")[-1].transition.to_id == IDS[90])


def test_unknown_tracks_raise_lookup_error(rig):
    engine, _, _ = rig
    with pytest.raises(LookupError):
        engine.queue("f" * 16, "end")
    with pytest.raises(LookupError):
        engine.nudge_grid("f" * 16, 0.0, 0)


def test_pause_stops_the_clock_and_state_reports_it(rig):
    engine, device, events = rig
    engine.queue(IDS[100], "end")
    engine.start()
    assert engine.state().deck_a.track_id is None
    engine.play()
    wait_for(lambda: engine.ring.head[PLAY])
    device.pull(3)
    engine.pause()
    device.pull(1)
    state = engine.state()
    assert not state.playing and not state.deck_a.playing
    assert state.deck_a.position_s == pytest.approx(3, abs=0.05)
    assert state.library_count == 4


def test_restart_after_stop(rig):
    engine, _, _ = rig
    engine.start()
    engine.stop()
    engine.start()
    assert len(engine._threads) == 3


def test_library_count_follows_a_rescan_without_state_touching_the_library(rig, monkeypatch):
    engine, _, events = rig
    shelf, asked_by = engine.tracks, set()
    songs, real = dict(shelf.songs), shelf.tracks
    shelf.songs.clear()

    def tracks():
        asked_by.add(threading.current_thread().name)
        return real()

    monkeypatch.setattr(shelf, "tracks", tracks)
    monkeypatch.setattr(live, "COUNT_S", 0.05)
    engine.start()
    wait_for(lambda: asked_by)
    assert engine.state().library_count == 0
    shelf.songs.update(songs)
    wait_for(lambda: engine.state().library_count == 4)
    shelf.songs.clear()  # switched to an empty folder
    wait_for(lambda: engine.state().library_count == 0)
    assert asked_by == {"dj-control"}

    monkeypatch.setattr(shelf, "tracks", lambda: 1 / 0)
    wait_for(lambda: named(events, "error"))
    time.sleep(0.4)
    assert len(named(events, "error")) == 1


@pytest.mark.slow
def test_beats_and_onsets_match_the_real_time_clock(tmp_path, monkeypatch):
    """The 120 BPM song on the paced output: telemetry's beats against the moment each click is played."""
    song = click_song(120, 40, tid=IDS[100])
    monkeypatch.setattr(live, "get_analysis", lambda config, tid, path: song.analysis)
    monkeypatch.setattr(live, "load_song", lambda track, found: song)
    config = Config(library=None, test_audio=None, data_dir=tmp_path, out_dir=tmp_path)
    engine = live.Engine(config, tracks=Shelf([song]), art=no_art, output="null")
    seen = []
    engine.subscribe(lambda e: seen.append(e.root) if e.root.type == "telemetry" else None)
    engine.queue(IDS[100], "end")
    engine.start()
    engine.play()
    time.sleep(14)
    frame, heard, _ = engine.ring.anchor()
    latency = engine.output_latency_ms
    zero = (heard - engine._epoch) * 1000 - frame / SR * 1000  # when frame 0 was heard, in engine ms
    engine.stop()
    late = [t for t in seen if t.bpm and t.audible_at_ms - zero > 3000]
    at = np.array([t.audible_at_ms - zero for t in late])
    phase = np.array([t.beat.index + t.beat.phase for t in late])
    assert np.abs((phase * 500 + 500) - at).max() < 5
    assert all(t.audible_at_ms - t.engine_ms == pytest.approx(latency) for t in late)
    phrase_beats = {t.beat.index for t in seen if t.bpm and t.beat.is_phrase}
    assert phrase_beats == {0}  # the next phrase starts at beat 32, after 16 s
    onset = np.array([t.onset for t in late])
    for click in range(3500, 12_500, 500):
        near = np.abs(at - click) < 200
        assert abs(at[near][np.argmax(onset[near])] - click) < 25
    assert engine.stats()["underruns"] == 0


# --- what was asked for has to survive whatever else happens ---

FIRST_PHRASE = 0.5 + 19.2  # of the 100 BPM song


def brain(old, new, out=57.0, move="drop_on_1"):
    return PlannedTransition(
        from_id=IDS[old], to_id=IDS[new], transition=move, out_at_s=out, in_at_s=0.5, bars=1,
        stretch_ratio=1, tier="clean", reason="brain",
    )  # fmt: skip


def on_air(engine, events, *queued):
    for bpm in queued:
        engine.queue(IDS[bpm], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "now_playing"))


def lined_up(events):
    return named(events, "next_up")[-1].transition


def settle(engine):
    """Until the control thread has had time to act on everything it was told."""
    time.sleep(0.3)
    wait_for(lambda: not engine._dirty)
    time.sleep(1)


def hold(monkeypatch, name):
    """Make the first call of live.<name> wait. Returns (it is waiting, let it go)."""
    real, inside, go = getattr(live, name), threading.Event(), threading.Event()

    def held(*args):
        if not inside.is_set():
            inside.set()
            go.wait(15)
        return real(*args)

    monkeypatch.setattr(live, name, held)
    return inside, go


@pytest.fixture
def wild_move(monkeypatch):
    class Wild(DropOnOne):
        name, tier = "test_wild", "wild"

    monkeypatch.setitem(REGISTRY, "test_wild", Wild())


def test_a_skip_pressed_during_a_render_is_kept(rig, monkeypatch):
    engine, _, events = rig
    inside, go = hold(monkeypatch, "mixdown")
    on_air(engine, events, 100, 120)
    assert inside.wait(10)
    engine.skip()
    go.set()
    wait_for(lambda: named(events, "next_up") and lined_up(events).out_at_s == pytest.approx(FIRST_PHRASE))


@pytest.mark.parametrize(
    "change",
    [
        "queue",
        "plan",
        pytest.param("nudge", marks=pytest.mark.slow),
        pytest.param("lock", marks=pytest.mark.slow),
    ],
)
def test_a_lined_up_skip_is_not_undone(rig, monkeypatch, change):
    import dj.analysis

    engine, device, events = rig
    monkeypatch.setattr(
        dj.analysis, "set_grid_override", lambda tid, by, one: shifted(engine._songs[tid].analysis, by, one)
    )
    on_air(engine, events, 100)
    wait_for(lambda: named(events, "next_up"))
    engine.skip()
    wait_for(lambda: lined_up(events).out_at_s == pytest.approx(FIRST_PHRASE))
    if change == "queue":
        engine.queue(IDS[120], "end")
    elif change == "plan":
        engine.plan(brain(100, 90))
    elif change == "nudge":
        engine.nudge_grid(IDS[100], 0.01, 0)
    else:
        engine.lock(True)
    settle(engine)
    assert lined_up(events).out_at_s == pytest.approx(FIRST_PHRASE, abs=0.02)
    device.pull(FIRST_PHRASE + 5)
    wait_for(lambda: len(named(events, "now_playing")) == 2)
    assert not engine._skip


def test_a_late_change_does_not_postpone_a_skip(rig):
    """Too late to render a new mix for this phrase: the lined-up one plays, the queued song comes after."""
    engine, device, events = rig
    on_air(engine, events, 100)
    wait_for(lambda: named(events, "next_up"))
    wait_for(lambda: engine.ring.head[PLAY])
    engine.skip()
    wait_for(lambda: lined_up(events).out_at_s == pytest.approx(FIRST_PHRASE))
    settle(engine)
    first = lined_up(events).to_id
    other = next(bpm for bpm in (120, 90, 98) if IDS[bpm] != first)
    device.pull(FIRST_PHRASE - 5)  # over 3 s to go, but less than a cut needs
    engine.queue(IDS[other], "next")
    settle(engine)
    assert (lined_up(events).to_id, lined_up(events).out_at_s) == (first, pytest.approx(FIRST_PHRASE))
    assert [i.track.id for i in engine.state().queue] == [IDS[other]]


def test_go_crazy_during_a_render_and_before_other_changes_is_kept(rig, monkeypatch, wild_move):
    engine, device, events = rig
    inside, go = hold(monkeypatch, "mixdown")
    on_air(engine, events, 100)
    assert inside.wait(10)
    engine.go_crazy()
    go.set()
    wait_for(lambda: named(events, "next_up") and lined_up(events).transition == "test_wild")
    engine.queue(IDS[120], "end")
    wait_for(lambda: lined_up(events).to_id == IDS[120])
    settle(engine)
    assert lined_up(events).transition == "test_wild"
    device.pull(lined_up(events).out_at_s + 5)
    wait_for(lambda: len(named(events, "now_playing")) == 2)
    assert not engine._force_wild  # answered


def test_go_crazy_does_not_wipe_a_pending_change(rig):
    engine, _, _ = rig  # no control thread to consume the flags
    engine._wild_moves = lambda: []
    engine.lock(True)
    engine.go_crazy()
    assert engine._dirty and engine._redo and not engine._force_wild


def test_a_render_that_comes_too_late_does_not_wipe_a_pending_change(rig, monkeypatch):
    engine, _, events = rig
    on_air(engine, events, 100, 120)
    wait_for(lambda: named(events, "next_up"))
    settle(engine)
    real, calls = engine.mixer.install, []

    def install(blend, instead_of=None):
        calls.append(blend.new.id)
        if len(calls) == 1:
            engine.queue(IDS[98], "next")  # arrives just as the render turns out to be late
            return None
        return real(blend, instead_of)

    monkeypatch.setattr(engine.mixer, "install", install)
    engine.queue(IDS[90], "next")
    wait_for(lambda: lined_up(events).to_id == IDS[98])


def test_lock_beats_the_plans_timing(rig):
    engine, _, events = rig
    engine.lock(True)
    on_air(engine, events, 100)
    wait_for(lambda: named(events, "next_up"))
    engine.plan(brain(100, 90))
    wait_for(lambda: lined_up(events).to_id == IDS[90])
    assert lined_up(events).transition == "drop_on_1"
    assert lined_up(events).out_at_s == pytest.approx(0.5 + 19.2 * 7)  # the last phrase of 150 s


def test_a_plan_for_the_song_on_air_is_ignored(rig):
    engine, _, events = rig
    on_air(engine, events, 100)
    engine.plan(brain(100, 100, out=0))
    wait_for(lambda: named(events, "next_up"))
    settle(engine)
    assert all(e.transition.to_id != IDS[100] for e in named(events, "next_up"))
    assert any("already playing" in e.reason for e in named(events, "decision"))


def test_songs_that_failed_to_load_come_back(rig, monkeypatch):
    engine, _, events = rig
    good, down, tries = live.load_song, [False], []

    def load(track, found):
        tries.append(time.monotonic())
        if down[0]:
            raise OSError("drive gone")
        return good(track, found)

    monkeypatch.setattr(live, "load_song", load)
    monkeypatch.setattr(live, "FAILED_FOR_S", 3.0, raising=False)
    monkeypatch.setattr(live, "BACK_OFF_S", 0.2, raising=False)
    on_air(engine, events, 100)
    down[0] = True
    wait_for(lambda: len(tries) == 4)  # all three others
    engine.plan(brain(100, 90))
    wait_for(lambda: any("wouldn't load. Free" in e.reason for e in named(events, "decision")))
    assert not named(events, "next_up")
    down[0] = False
    engine._on_air_since = 0.0
    wait_for(lambda: named(events, "next_up"))
    assert not engine._failed


def test_failures_in_a_row_make_the_engine_wait(rig, monkeypatch):
    engine, _, events = rig
    good, tries = live.load_song, []

    def load(track, found):
        tries.append(time.monotonic())
        if len(tries) <= 3:
            raise OSError("drive gone")
        return good(track, found)

    monkeypatch.setattr(live, "load_song", load)
    monkeypatch.setattr(live, "BACK_OFF_S", 1.5, raising=False)
    for bpm in (100, 98, 120, 90):
        engine.queue(IDS[bpm], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "now_playing"))
    assert named(events, "now_playing")[0].track.id == IDS[100]  # still the head of the queue
    assert tries[3] - tries[2] > 1.4
    assert any("in a row" in e.reason for e in named(events, "decision"))


def test_restart_during_a_slow_load_leaves_one_control_thread(rig, monkeypatch):
    engine, _, events = rig
    inside, go = hold(monkeypatch, "load_song")
    engine.queue(IDS[100], "end")
    engine.start()
    engine.play()
    assert inside.wait(10)
    old = next(t for t in engine._threads if t.name == "dj-control")
    engine.stop()  # gives up waiting for it after 3 s
    assert old.is_alive()
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "now_playing"))
    go.set()
    old.join(5)
    assert not old.is_alive()
    assert sum(isinstance(s, live.Solo) and s.song.id == IDS[100] for s in engine.mixer.segments) == 1


def test_a_grid_nudge_during_the_mix_survives_it(rig, monkeypatch):
    import dj.analysis

    engine, device, events = rig
    monkeypatch.setattr(
        dj.analysis, "set_grid_override", lambda tid, by, one: shifted(engine._songs[tid].analysis, by, one)
    )
    on_air(engine, events, 100, 120)
    wait_for(lambda: named(events, "next_up"))
    wait_for(lambda: engine.ring.head[PLAY])
    device.pull(lined_up(events).out_at_s - 1)
    before = engine._songs[IDS[120]].grid.time_at(1)
    engine.nudge_grid(IDS[120], 0.1, 0)
    device.pull(8)
    wait_for(lambda: len(named(events, "now_playing")) == 2)
    assert engine._on_air.song.id == IDS[120]
    assert engine._on_air.song.grid.time_at(1) - before == pytest.approx(0.1)


def test_a_move_that_fails_is_only_dropped_for_that_pair(rig, monkeypatch):
    engine, device, events = rig
    real, asked = DropOnOne.render, []

    def render(self, ctx):
        asked.append((ctx.out.track_id, ctx.in_.track_id))
        if len(asked) == 1:
            raise RuntimeError("no good")
        return real(self, ctx)

    monkeypatch.setattr(DropOnOne, "render", render)
    on_air(engine, events, 100)
    engine.plan(brain(100, 120))
    wait_for(lambda: named(events, "next_up") and lined_up(events).to_id == IDS[120])
    assert lined_up(events).transition != "drop_on_1"  # the plan's song, another move
    engine.plan(brain(100, 90))
    wait_for(lambda: lined_up(events).to_id == IDS[90])
    assert lined_up(events).transition == "drop_on_1"


# --- trouble while lining up, lost drives and restarts ---


def fail_for(monkeypatch, tid, times=99):
    """live.lock_drums raises for this incoming song, as anything job H plugs in might."""
    real, calls = live.lock_drums, []

    def lock_drums(ctx, a, b):
        if ctx.in_.track_id == tid and len(calls) < times:
            calls.append(1)
            raise ValueError("pair trouble")
        return real(ctx, a, b)

    monkeypatch.setattr(live, "lock_drums", lock_drums)
    return calls


def test_a_pair_that_keeps_raising_gets_a_plain_cut(rig, monkeypatch):
    engine, _, events = rig
    calls = fail_for(monkeypatch, IDS[98])
    on_air(engine, events, 100, 98, 90)
    wait_for(lambda: named(events, "next_up"))
    assert len(calls) == 2
    assert lined_up(events).to_id == IDS[98] and lined_up(events).transition in live.SAFE_MOVES


def test_a_broken_dial_does_not_block_the_set(rig, monkeypatch, wild_move):
    engine, _, events = rig

    class Dial:
        def decide(self, ctx):
            raise RuntimeError("dial")

    engine._chaos = Dial()
    on_air(engine, events, 100, 120)
    wait_for(lambda: named(events, "next_up"))
    assert lined_up(events).to_id == IDS[120]
    assert len(named(events, "error")) == 2


def test_a_song_that_cannot_be_lined_up_at_all_is_skipped(rig, monkeypatch):
    engine, _, events = rig
    real = live.planner.plan_transition

    def plan_transition(old, new, **settings):
        if new.id == IDS[98]:
            raise ValueError("bad song")
        return real(old, new, **settings)

    monkeypatch.setattr(live.planner, "plan_transition", plan_transition)
    on_air(engine, events, 100, 98, 90)
    wait_for(lambda: named(events, "next_up"))
    assert lined_up(events).to_id == IDS[90]
    assert [i.track.id for i in engine.state().queue] == [IDS[90]]


def test_a_ready_mix_stays_when_rendering_it_again_raises(rig, monkeypatch):
    engine, _, events = rig
    on_air(engine, events, 100, 120)
    wait_for(lambda: named(events, "next_up"))
    settle(engine)
    monkeypatch.setattr(live.planner, "plan_transition", lambda *a, **k: 1 / 0)
    engine.lock(True)
    wait_for(lambda: any("keeping the mix" in e.message for e in named(events, "error")))
    settle(engine)
    assert len(named(events, "error")) == 3 and engine._next is not None
    assert [i.track.id for i in engine.state().queue] == [IDS[120]]


def test_a_bad_fx_cue_does_not_stop_the_song_change(rig):
    engine, _, _ = rig
    got = []
    engine.subscribe(lambda event: got.append(event.root))
    engine._at(0, None, lambda: 1 / 0)
    engine._at(0, None, lambda: named_event)
    named_event = live.DecisionEvent(type="decision", kind="x", reason="after")
    engine._flush(0)
    assert got == [named_event]


def outage(monkeypatch):
    good, down, tries = live.load_song, [True], []

    def load(track, found):
        tries.append(track.id)
        if down[0]:
            raise OSError("drive gone")
        return good(track, found)

    monkeypatch.setattr(live, "load_song", load)
    return down, tries


@pytest.mark.parametrize("silent", [True, False])
def test_the_queue_survives_a_drive_outage(rig, monkeypatch, silent):
    engine, _, events = rig
    monkeypatch.setattr(live, "BACK_OFF_S", 1.0, raising=False)
    if not silent:
        on_air(engine, events, 100)
    down, tries = outage(monkeypatch)
    waiting = [IDS[bpm] for bpm in (120, 98, 90)]
    with engine._state:
        for tid in waiting:
            engine.queue(tid, "end")
    engine.start()
    engine.play()
    wait_for(lambda: len(tries) >= 3)
    time.sleep(0.3)
    assert [i.track.id for i in engine.state().queue] == waiting and len(tries) == 3
    down[0] = False
    wait_for(lambda: len(tries) > 3, 3)
    if silent:
        wait_for(lambda: named(events, "now_playing"))
        assert named(events, "now_playing")[0].track.id == waiting[0]
        assert [i.track.id for i in engine.state().queue] == waiting[1:]
    else:
        wait_for(lambda: named(events, "next_up"), 5)
        assert lined_up(events).to_id == waiting[0]
        assert [i.track.id for i in engine.state().queue] == waiting


def test_play_does_not_wait_for_the_back_off(rig, monkeypatch):
    engine, _, events = rig
    monkeypatch.setattr(live, "BACK_OFF_S", 50.0, raising=False)
    monkeypatch.setattr(live, "BACK_OFF_MAX_S", 50.0, raising=False)
    down, tries = outage(monkeypatch)
    for bpm in (100, 98, 120):
        engine.queue(IDS[bpm], "end")
    engine.start()
    engine.play()
    wait_for(lambda: len(tries) == 3)
    time.sleep(0.3)
    down[0] = False
    engine.play()
    wait_for(lambda: named(events, "now_playing"), 3)


def test_bad_files_at_the_head_of_the_queue_do_not_block_it(rig, monkeypatch):
    """Three bad files look like a lost drive at first. They get one more go, then they are out."""
    engine, _, events = rig
    good, bad = live.load_song, {IDS[bpm] for bpm in (98, 120, 90)}

    def load(track, found):
        if track.id in bad:
            raise OSError("corrupt")
        return good(track, found)

    monkeypatch.setattr(live, "load_song", load)
    monkeypatch.setattr(live, "BACK_OFF_S", 0.1)
    for bpm in (98, 120, 90, 100):
        engine.queue(IDS[bpm], "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "now_playing"))
    assert named(events, "now_playing")[0].track.id == IDS[100]
    wait_for(lambda: not engine.state().queue)


def test_an_old_control_thread_leaves_the_new_output_alone(rig):
    engine, _, _ = rig
    engine.start()
    old = engine._stop
    engine.stop()
    engine.start()
    now = engine._output
    engine._open_output(old)
    assert engine._output is now and engine._output is not None and type(now) is FastDevice


@pytest.mark.parametrize("silent", [True, False])
@pytest.mark.parametrize("planned", [True, False])
@pytest.mark.parametrize("count", [3, 5, 7])
def test_a_queue_of_only_bad_files_does_not_stop_the_music(rig, monkeypatch, count, planned, silent):
    engine, _, events = rig
    good, shelf = live.load_song, engine.tracks
    bad = [f"{i:016x}" for i in range(100, 100 + count)]
    shelf.songs.update({tid: click_song(100, 60, tid=tid) for tid in bad})

    def load(track, found):
        if track.id in bad:
            raise OSError("corrupt")
        return good(track, found)

    monkeypatch.setattr(live, "load_song", load)
    monkeypatch.setattr(live, "BACK_OFF_S", 0.2)
    if not silent:
        on_air(engine, events, 100)
    with engine._state:
        for tid in bad:
            engine.queue(tid, "end")
        if planned:
            engine.plan(brain(120 if silent else 100, 120))
    engine.start()
    engine.play()
    if silent:
        wait_for(lambda: named(events, "now_playing"))
        playing = named(events, "now_playing")[0].track.id
    else:
        wait_for(lambda: named(events, "next_up"))
        playing = lined_up(events).to_id
    assert playing not in bad
    if planned:
        assert playing == IDS[120]
    if count < 6:
        assert not engine.state().queue


@pytest.mark.parametrize("fails", [6, 7])  # back for a queued song, or for one from outside
@pytest.mark.parametrize("planned", [True, False])
def test_the_queue_goes_first_once_the_drive_is_back(rig, monkeypatch, planned, fails):
    """The song tried from outside the queue only tests the drive. It doesn't jump the queue."""
    engine, _, events = rig
    monkeypatch.setattr(live, "BACK_OFF_S", 0.3)
    waiting = [f"{i:016x}" for i in (100, 101, 102)]
    engine.tracks.songs.update({tid: click_song(120, 60, tid=tid) for tid in waiting})
    on_air(engine, events, 100)
    down, tries = outage(monkeypatch)
    with engine._state:
        for tid in waiting:
            engine.queue(tid, "end")
        if planned:
            engine.plan(brain(100, 90))
    wait_for(lambda: len(tries) >= fails)  # the three, one from outside, a queued one, another from outside
    assert tries[:3] == waiting and tries[3] not in waiting and tries[4] == waiting[0]
    assert tries[5] not in waiting
    if planned:
        assert tries[3] == IDS[90]
    assert [i.track.id for i in engine.state().queue] == waiting
    down[0] = False
    wait_for(lambda: named(events, "next_up"))
    assert lined_up(events).to_id == waiting[0]
    assert [i.track.id for i in engine.state().queue] == waiting


@pytest.mark.parametrize(("bpms", "fold"), [((134.0, 97.0), 0.5), ((100.0, 95.0), 1), ((75.0, 148.0), 2)])
def test_transition_events_come_in_order_at_any_fold(rig, bpms, fold):
    engine, device, events = rig
    old = click_song(bpms[0], 60, tid="c" * 16)
    # 0.95 beats before the 1: a pickup, so drop_on_4 is what the planner wants
    new = click_song(bpms[1], 60, first=5.0, tid="d" * 16, vocals=[(5.0 - 0.95 * 60 / bpms[1], 8.0)])
    engine.tracks.songs.update({song.id: song for song in (old, new)})
    engine._moves.append("bass_swap")  # not twice in a row
    engine.queue(old.id, "end")
    engine.queue(new.id, "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "next_up"))
    assert lined_up(events).transition == "drop_on_4"
    made = engine._next.blend.made
    assert live.points.fold_for(*bpms) == fold
    assert 0 <= made.start <= made.peak < made.end
    device.pull(lined_up(events).out_at_s + 6)
    wait_for(lambda: any(e.type == "transition" and e.phase == "end" for e in events))
    assert [e.phase for e in named(events, "transition")] == ["start", "peak", "end"]


def test_a_queued_song_already_in_memory_plays_during_an_outage(rig, monkeypatch):
    engine, _, events = rig
    monkeypatch.setattr(live, "BACK_OFF_S", 0.2)
    monkeypatch.setattr(live, "PLAN_WAIT_S", 60)  # nothing is lined up yet
    on_air(engine, events, 100)
    outage(monkeypatch)
    with engine._state:
        engine._songs[IDS[90]] = engine.tracks.songs[IDS[90]]  # played a moment ago
        engine._streak = 1  # one failed before these
        for bpm in (98, 120, 90):
            engine.queue(IDS[bpm], "end")
    wait_for(lambda: named(events, "next_up"), 10)
    assert lined_up(events).to_id == IDS[90]
    assert IDS[90] in [i.track.id for i in engine.state().queue]
