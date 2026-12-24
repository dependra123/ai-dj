"""Pre-planned mixes in the live engine. Real recipes and replays, only no night run."""

import numpy as np
import pytest
from click_songs import click_times
from test_live import (  # noqa: F401 (rig and wild_move are fixtures)
    IDS,
    lined_up,
    named,
    on_air,
    rig,
    single_step,
    wait_for,
    wild_move,
)

import dj.engine.live as live
from dj.brain import ratings
from dj.contracts import Favourite, WildDecision
from dj.engine.dsp import SR
from dj.engine.transitions import REGISTRY
from dj.mixplan import best, recipe

A, B = IDS[100], IDS[120]
FIRST = 0.5  # both songs' first beat


class Dial:
    """Says yes to the best trick it is offered, even at 0: the engine shouldn't offer one then."""

    def __init__(self):
        self.asked = []

    def decide(self, ctx):
        self.asked.append(ctx)
        fits = sorted(ctx.candidates, key=lambda c: -c.fit)
        go = bool(fits)
        return WildDecision(go=go, move=fits[0].move if go else None, reason="the dial's reason")


@pytest.fixture
def shelve(rig, monkeypatch):  # noqa: F811
    """Plan mixes from A into B and put them in the snapshot the engine asks."""
    engine, _, _ = rig
    a, b = (engine.tracks.songs[tid] for tid in (A, B))
    engine._stems.gains.update({A: a.gain, B: b.gain})
    book = best.Book(engine.config)
    monkeypatch.setattr(best, "_book", book)

    def plan(name, phrase=3, score=0.8, *, publish=True):
        out_s = live.points.phrase_starts(a.analysis)[phrase]
        ctx = live.planner.context_for(a, b, out_s, FIRST, REGISTRY[name].min_bars, (frozenset(),) * 2, 1)
        choice = live.planner.Choice(name, ctx, False, f"Out at {out_s:.1f}s")
        settings = recipe.settings_of(choice, a, b, ctx.in_.cue_s, [])
        played = recipe.render(name, settings, a, b, engine._stems)
        one = recipe.to_recipe(choice, settings, played, {}).model_copy(update={"score": score})
        if publish:
            mixes = *book._pairs.get((A, B), ()), best.Entry.of(one, one.model_dump_json().encode())
            book._pairs = {(A, B): mixes}
        return one

    return plan


def step(engine):
    """Line up A into B on the test thread."""
    engine.queue(A, "end")
    engine.queue(B, "end")
    engine.play()
    engine._step(engine._stop)
    engine._step(engine._stop)
    engine._flush(0)


def sound(engine):
    return recipe.audio_hash(engine._next.blend.made)


def spoil(one):
    """The files changed since: it would sound different now."""
    book = best._book
    bad = one.model_copy(update={"audio_hash": "0" * 32})
    book._pairs = {(A, B): tuple(
        best.Entry.of(bad, bad.model_dump_json().encode()) if entry.id == one.id else entry
        for entry in book._pairs[A, B]
    )}  # fmt: skip


def test_a_planned_mix_plays_to_the_sample_and_on_the_beat(rig, shelve):  # noqa: F811
    engine, device, events = rig
    one = shelve("echo_out")
    on_air(engine, events, 100, 120)
    wait_for(lambda: named(events, "next_up"))
    plan = lined_up(events)
    assert (plan.transition, plan.out_at_s, plan.to_id) == ("echo_out", one.out_at_s, B)
    assert "Planned ahead" in plan.reason and one.reason in plan.reason
    assert sound(engine) == one.audio_hash
    blend = engine._next.blend
    assert blend.at == blend.made.a_from  # A started at its first sample
    device.pull(one.out_at_s + 14)
    mix = np.concatenate(device.heard)
    got = mix[blend.at : blend.at + len(blend.made.audio)]
    assert np.abs(got - blend.made.audio).max() < 1e-3
    heard = click_times(mix[:, 0], 0.3)
    old, new = heard[heard < one.out_at_s - 1], heard[heard > one.out_at_s + 8]
    grid = FIRST + 0.6 * np.arange(200)
    assert len(old) > 90 and np.abs(old[:, None] - grid).min(axis=1).max() < 1.5 / SR
    assert len(new) > 5 and np.diff(new) == pytest.approx(0.5, abs=2 / SR)
    assert engine.stats()["underruns"] == 0


def test_a_planned_mix_is_not_lined_up_or_rendered_again(rig, shelve, monkeypatch):  # noqa: F811
    engine, _, _ = rig
    one = shelve("echo_out")
    timed = engine._sync_prep_s, engine._wild_prep_s
    for part in ("lock_drums", "mixdown"):
        monkeypatch.setattr(live, part, lambda *_: pytest.fail("made it again"))
    step(engine)
    assert sound(engine) == one.audio_hash and (engine._sync_prep_s, engine._wild_prep_s) == timed


def test_one_that_no_longer_fits_gives_way_to_the_next_and_then_to_a_live_mix(rig, shelve):  # noqa: F811
    engine, _, events = rig
    first, second = shelve("echo_out", 4, 0.9), shelve("echo_out", 3, 0.5)
    spoil(first)
    step(engine)
    assert engine._unfit == {first.id} and sound(engine) == second.audio_hash
    spoil(second)
    engine._redo = engine._dirty = True
    engine._step(engine._stop)
    engine._flush(0)
    assert engine._unfit == {first.id, second.id}
    assert "Planned ahead" not in lined_up(events).reason and engine._next.blend.tier == "clean"
    # Not the pair's fault, nor the move's.
    assert not engine._errors and not engine._broken and not named(events, "error")
    engine.mixes_changed()
    assert not engine._unfit


@pytest.mark.parametrize("asked", ["skip", "lock", "late", "tired", "too early"])
def test_when_a_planned_mix_stays_on_the_shelf(rig, shelve, asked):  # noqa: F811
    engine, _, events = rig
    # Phrase 6 is at 115.7 s, past the limit; phrase 2 is at 38.9 s, before the song has had its time.
    shelve("echo_out", {"late": 6, "too early": 2}.get(asked, 3))
    if asked == "tired":
        engine._moves = ["echo_out", "last_line"] * 2
    if asked == "lock":
        engine.lock(True)
    engine.queue(A, "end")
    engine.queue(B, "end")
    engine.play()
    engine._step(engine._stop)
    if asked == "skip":
        engine.skip()
    engine._step(engine._stop)
    engine._flush(0)
    assert "Planned ahead" not in lined_up(events).reason


def test_a_weak_line_end_waits_for_a_measured_one(rig, shelve, monkeypatch):  # noqa: F811
    """Only when the live mix would leave on a weak one as well does the planned one play."""
    engine, _, events = rig
    shelve("echo_out")
    live_too = []
    monkeypatch.setattr(engine, "_on_weak_end", lambda choice, made=None: made is not None or bool(live_too))
    step(engine)
    assert "Planned ahead" not in lined_up(events).reason
    live_too.append(True)
    engine._redo = engine._dirty = True
    engine._step(engine._stop)
    engine._flush(0)
    assert "Planned ahead" in lined_up(events).reason


@pytest.mark.parametrize(
    ("level", "go_crazy", "plays"), [(0, False, False), (0, True, True), (3, False, True)]
)
def test_a_planned_trick_plays_only_when_the_dial_says_so(
    rig, shelve, wild_move, level, go_crazy, plays  # noqa: F811
):
    engine, _, events = rig
    engine._chaos = Dial()
    engine.set_chaos(level)
    clean, trick = shelve("echo_out"), shelve("test_wild", 4)
    if go_crazy:
        engine.go_crazy()
    step(engine)
    now = lined_up(events)
    assert sound(engine) == (trick if plays else clean).audio_hash
    assert (now.transition, now.tier) == (("test_wild", "wild") if plays else ("echo_out", "clean"))
    assert ("the dial's reason" in now.reason) == plays
    if plays:  # the clean one was ready first, and the ready trick stood in for the live one
        assert [e.transition.transition for e in named(events, "next_up")] == ["echo_out", "test_wild"]
        assert [(c.move, c.fit) for c in engine._chaos.asked[-1].candidates] == [("test_wild", 0.8)]
    assert engine._next.forced == go_crazy


def test_a_planned_trick_is_never_the_last_one_again(rig, shelve, wild_move):  # noqa: F811
    """Also with clean mixes in between, and with Go crazy."""
    engine, _, events = rig
    engine._chaos = Dial()
    engine.set_chaos(3)
    clean = shelve("echo_out")
    shelve("test_wild", 4)
    engine._moves = ["test_wild", "last_line"]
    single_step(engine)  # presses Go crazy too
    assert lined_up(events).tier == "clean" and sound(engine) == clean.audio_hash


def test_a_trick_that_cannot_be_replayed_leaves_room_for_a_live_one(rig, shelve, wild_move):  # noqa: F811
    engine, _, events = rig
    engine._chaos = Dial()
    engine.set_chaos(3)
    shelve("echo_out")
    trick = shelve("test_wild", 4)
    spoil(trick)
    step(engine)
    now = lined_up(events)
    assert now.transition == "test_wild" and "Planned ahead" not in now.reason
    assert engine._unfit == {trick.id} and not engine._broken and not engine._errors


def test_a_planned_trick_never_keeps_the_song_on_past_its_limit(rig, shelve, wild_move):  # noqa: F811
    engine, _, _ = rig
    engine._chaos = Dial()
    engine.set_chaos(3)
    shelve("echo_out")
    late = shelve("test_wild", 6)
    step(engine)
    assert sound(engine) != late.audio_hash


def test_resuming_never_lands_a_planned_trick_later(rig, shelve, wild_move):  # noqa: F811
    engine, _, _ = rig
    clean = shelve("echo_out")
    shelve("test_wild", 4)
    step(engine)
    ready = engine._next.blend
    assert sound(engine) == clean.audio_hash
    engine.pause()
    engine.go_crazy()
    engine.play()
    engine._step(engine._stop)
    now = engine._next.blend
    assert now.at + now.made.land <= ready.at + ready.made.land + 0.1 * SR


def test_a_change_during_a_replay_keeps_the_clean_mix_and_the_change(rig, shelve, monkeypatch):  # noqa: F811
    engine, _, _ = rig
    one = shelve("echo_out")
    real = live.mixplan.replay

    def replay(*args):
        made = real(*args)
        engine.lock(True)
        return made

    monkeypatch.setattr(live.mixplan, "replay", replay)
    engine.queue(A, "end")
    engine.queue(B, "end")
    engine.play()
    engine._step(engine._stop)
    engine._step(engine._stop)
    assert sound(engine) == one.audio_hash and engine._dirty and engine._redo


def test_a_planned_trick_that_comes_too_late_leaves_the_clean_mix(rig, shelve, wild_move, monkeypatch):  # noqa: F811
    engine, _, events = rig
    engine._chaos = Dial()
    engine.set_chaos(3)
    clean, trick = shelve("echo_out", 4), shelve("test_wild", 3)
    real = live.mixplan.replay

    def slow(one, *args):
        made = real(one, *args)
        if one.id == trick.id:
            engine.mixer.cursor = made.made.a_from + SR
        return made

    monkeypatch.setattr(live.mixplan, "replay", slow)
    step(engine)
    assert sound(engine) == clean.audio_hash
    assert any(e.kind == "late" for e in named(events, "decision"))


def reasons(events, kind="planned"):
    return [e.reason for e in named(events, "decision") if e.kind == kind]


def again(engine):
    engine._redo = engine._dirty = True
    engine._step(engine._stop)
    engine._flush(0)


@pytest.mark.parametrize("planned_weak", [False, True])
def test_a_sound_planned_trick_goes_before_any_live_one(
    rig, shelve, wild_move, monkeypatch, planned_weak  # noqa: F811
):
    """Its score is on another scale than their fit. On a weak line end it waits for a live one that isn't."""
    engine, _, events = rig
    monkeypatch.setitem(REGISTRY, "other", type(REGISTRY["test_wild"])())
    monkeypatch.setattr(REGISTRY["other"], "fit", lambda ctx: 1.0, raising=False)
    monkeypatch.setattr(
        engine, "_on_weak_end", lambda c, made=None: planned_weak and bool(made) and c.name != "echo_out"
    )
    engine._chaos = Dial()
    engine.set_chaos(3)
    shelve("echo_out")
    trick = shelve("test_wild", 4, score=0.1)
    step(engine)
    if planned_weak:
        assert lined_up(events).transition == "other"
        monkeypatch.setattr(engine, "_on_weak_end", lambda c, made=None: c.name != "echo_out")
        again(engine)  # no live one ends on a measured line end either
    assert sound(engine) == trick.audio_hash


def test_a_mix_gets_the_time_that_preparing_one_takes_here(rig, shelve, wild_move):  # noqa: F811
    engine, _, events = rig
    engine._chaos = Dial()
    engine.set_chaos(3)
    clean, trick = shelve("echo_out", 3), shelve("test_wild", 4)  # at 58 and 77 s
    engine._sync_prep_s, engine._wild_prep_s = 60.0, 80.0
    step(engine)
    assert sound(engine) not in (clean.audio_hash, trick.audio_hash)
    assert any("begins too soon" in why for why in reasons(events))
    engine._sync_prep_s, engine._wild_prep_s = 12.0, 12.0
    again(engine)
    assert sound(engine) == trick.audio_hash


def test_a_pair_that_keeps_failing_gets_no_planned_mix(rig, shelve):  # noqa: F811
    engine, _, events = rig
    one = shelve("echo_out")
    engine._errors[A, B] = 2
    step(engine)
    assert "Planned ahead" not in lined_up(events).reason
    engine._errors.clear()
    again(engine)
    assert sound(engine) == one.audio_hash


def test_looking_for_a_trick_again_leaves_the_clean_mix_alone(rig, shelve, wild_move, monkeypatch):  # noqa: F811
    engine, _, _ = rig
    engine._chaos = Dial()
    step(engine)  # a live mix
    ready = engine._next.blend
    shelve("echo_out")
    engine.set_chaos(3)
    monkeypatch.setattr(live.mixplan, "replay", lambda *_: pytest.fail("replayed a clean mix"))
    monkeypatch.setattr(engine, "_roll", lambda *_: None)
    engine._relook = True
    engine._step(engine._stop)
    assert engine._next.blend is ready and not engine._relook


@pytest.mark.parametrize("name", ["echo_out", "test_wild"])
def test_a_move_that_broke_in_this_pair_is_not_replayed(rig, shelve, wild_move, name):  # noqa: F811
    engine, _, events = rig
    engine._chaos = Dial()
    engine.set_chaos(3)
    mixes = {one: shelve(one, at) for one, at in (("echo_out", 3), ("test_wild", 4))}
    engine._broken.add((name, A, B))
    asked = []
    real = live.mixplan.replay
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(live.mixplan, "replay", lambda one, *rest: asked.append(one.id) or real(one, *rest))
        step(engine)
    assert mixes[name].id not in asked and len(asked) == 1
    assert [why for why in reasons(events) if "broke in this pair" in why and name in why]


def test_why_a_planned_mix_is_passed_over_is_said_once(rig, shelve, wild_move):  # noqa: F811
    engine, _, events = rig
    engine._chaos = Dial()
    engine.set_chaos(3)
    shelve("echo_out", 6)
    shelve("test_wild", 6)
    step(engine)
    said = reasons(events)
    assert len(said) == len(set(said)) == 2 and all("lands at" in why for why in said)


def test_a_checked_mix_on_a_weak_end_goes_before_a_live_one_that_breaks_a_rule(
    rig, shelve, monkeypatch  # noqa: F811
):
    engine, _, events = rig
    one = shelve("echo_out")
    monkeypatch.setattr(engine, "_on_weak_end", lambda choice, made=None: made is not None)
    fault = live.rules.Fault("a hole", 5)
    real = engine._heard
    monkeypatch.setattr(engine, "_heard", lambda *args: (real(*args)[0], fault))
    step(engine)
    assert sound(engine) == one.audio_hash and not reasons(events, "last_resort")


# --- chaos 0 is safe, every time ---


@pytest.fixture
def tricky(rig, shelve, wild_move):  # noqa: F811
    """A planned trick is lined up at chaos 3, with the clean mix it replaced known."""
    engine, _, _ = rig
    engine._chaos = Dial()
    engine.set_chaos(3)
    clean, trick = shelve("echo_out", 4), shelve("test_wild", 3)
    step(engine)
    assert sound(engine) == trick.audio_hash
    return engine, clean, trick


def test_skip_survives_restoring_the_clean_mix_during_load(tricky, monkeypatch):
    engine, clean, _ = tricky
    load = engine._load

    def turn_down(item):
        engine.set_chaos(0)
        return load(item)

    engine.skip()
    with monkeypatch.context() as patch:
        patch.setattr(engine, "_load", turn_down)
        engine._step(engine._stop)
    assert sound(engine) == clean.audio_hash
    original = engine._next.blend.at
    engine._step(engine._stop)
    assert engine._next.blend.at < original


def test_placement_schedules_under_the_state_lock(rig, monkeypatch):  # noqa: F811
    engine, _, _ = rig
    schedule, held = engine._schedule, []

    def record(upcoming):
        held.append(engine._state._is_owned())
        schedule(upcoming)

    monkeypatch.setattr(engine, "_schedule", record)
    step(engine)
    assert held and all(held)


def starts(engine):
    return [entry[2] for entry in engine._timed]


def test_turning_the_dial_to_0_puts_the_clean_mix_back_at_once(rig, tricky):  # noqa: F811
    engine, clean, _ = tricky
    trick, events = engine._next.blend, rig[2]
    engine.set_chaos(0)  # no control thread here, so nothing was rendered
    assert sound(engine) == clean.audio_hash and engine._next.after is engine.mixer.last_solo
    assert trick not in engine.mixer.segments and trick not in starts(engine)
    engine._flush(0)
    assert lined_up(events).transition == "echo_out"
    engine._step(engine._stop)
    assert sound(engine) == clean.audio_hash and not engine._dirty
    blend = engine._next.blend
    engine._flush(blend.at + blend.made.peak)
    assert engine._on_air.song.id == B and engine._moves == ["echo_out"]


@pytest.mark.parametrize("why", ["gone by", "new grid"])
def test_without_a_clean_mix_to_go_back_to_a_new_one_is_made(tricky, why):
    engine, _, _ = tricky
    trick = engine._next.blend
    if why == "gone by":
        first = engine._next.clean.blend
        engine._next.clean = live.replace(engine._next.clean, blend=live.replace(first, at=0))
    else:
        engine._songs[B] = engine._songs[B].with_analysis(engine._songs[B].analysis)
    engine.set_chaos(0)
    assert engine._next is None and trick not in engine.mixer.segments
    engine._step(engine._stop)
    assert engine._next.blend.tier == "clean" and engine._next.blend is engine.mixer.segments[-2]


def test_a_trick_that_has_begun_is_not_torn_out(tricky):
    engine, _, trick = tricky
    engine.mixer.cursor = engine._next.blend.at + 1
    engine.set_chaos(0)
    assert sound(engine) == trick.audio_hash and not engine._dirty


def test_go_crazy_keeps_its_trick_at_0(rig, shelve, wild_move):  # noqa: F811
    engine, _, _ = rig
    engine._chaos = Dial()
    engine.set_chaos(1)
    shelve("echo_out", 4)
    trick = shelve("test_wild", 3)
    engine.go_crazy()
    step(engine)
    engine.set_chaos(0)
    assert sound(engine) == trick.audio_hash


@pytest.mark.parametrize("planned", [True, False])
def test_the_dial_turned_to_0_while_a_trick_renders(rig, shelve, wild_move, monkeypatch, planned):  # noqa: F811
    engine, _, _ = rig
    engine._chaos = Dial()
    engine.set_chaos(3)
    clean = shelve("echo_out")
    seen = []
    if planned:
        shelve("test_wild", 4)
        real = live.mixplan.replay

        def replay(one, *args):
            made = real(one, *args)
            if one.tier != "clean":
                seen.append(1)
                engine.set_chaos(0)
            return made

        monkeypatch.setattr(live.mixplan, "replay", replay)
    else:
        mix = engine._mixdown

        def render(choice, *args):
            made = mix(choice, *args)
            seen.append(1)
            engine.set_chaos(0)
            return made

        monkeypatch.setattr(engine, "_mixdown", render)
    step(engine)
    assert seen and sound(engine) == clean.audio_hash


def test_a_trick_the_brain_planned_is_no_exception_at_0(rig, wild_move):  # noqa: F811
    from test_live import brain

    engine, _, _ = rig
    engine._chaos = Dial()
    engine.queue(A, "end")
    engine.play()
    engine._step(engine._stop)
    engine.plan(brain(100, 120, out=58.1, move="test_wild"))
    engine._step(engine._stop)
    assert engine._next.blend.tier == "clean"


@pytest.mark.parametrize(
    "level, late, fault", [(0, False, False), (3, False, False), (0, True, False), (0, False, True)]
)
def test_resume_checks_a_clean_favourite_without_delaying_the_backup(
    rig,  # noqa: F811
    shelve,
    monkeypatch,
    level,
    late,
    fault,
):
    engine, _, _ = rig
    engine.set_chaos(level)
    backup = shelve("echo_out", 3 if late else 4)
    one = shelve("echo_out", 4 if late else 3, publish=False)
    saved = Favourite(id="f", name="Mine", recipe=one, created_at="today", problem=None)
    thumbs = ratings.Thumbs([], [(saved, "key")])
    monkeypatch.setattr(ratings.Thumbs, "load", staticmethod(lambda path: thumbs))
    checked = []

    def check(*args):
        checked.append(recipe.audio_hash(args[4]))
        return live.rules.Fault("a hole", 5) if fault else None

    monkeypatch.setattr(engine, "_check_render", check)
    engine.queue(A, "end")
    engine.queue(B, "end")
    engine.play()
    engine._step(engine._stop)
    engine.pause()
    engine._step(engine._stop)
    assert sound(engine) == backup.audio_hash
    assert not checked
    engine.play()
    engine._step(engine._stop)
    assert checked == ([] if late else [one.audio_hash])
    assert sound(engine) == (backup if late or fault else one).audio_hash


@pytest.mark.parametrize("level, down", [(0, False), (3, False), (3, True)])
def test_favourite_only_upgrades_a_clean_backup(
    rig,  # noqa: F811
    shelve,
    wild_move,  # noqa: F811
    monkeypatch,
    level,
    down,
):
    engine, _, _ = rig
    engine.set_chaos(level)
    clean, trick = shelve("echo_out", 4), shelve("test_wild", 3)
    saved = Favourite(id="f", name="Mine", recipe=trick, created_at="today", problem=None)
    monkeypatch.setattr(engine, "_check_render", lambda *args: None)
    votes = [ratings._Thumb("key", ratings.recipe_spot(trick), False, 1)] if down else []
    thumbs = ratings.Thumbs(votes, [(saved, "key")])
    monkeypatch.setattr(ratings.Thumbs, "load", staticmethod(lambda path: thumbs))
    installed = []
    engine.on_mix = installed.append
    replay = live.mixplan.replay

    backups = []

    def checked(one, *args, **kwargs):
        if one.id == trick.id:
            backups.append(sound(engine))
        return replay(one, *args, **kwargs)

    monkeypatch.setattr(live.mixplan, "replay", checked)
    step(engine)
    expected = [clean, trick] if level and not down else [clean]
    assert backups == ([clean.audio_hash] if level and not down else [])
    assert [mix.recipe for mix in installed] == expected
    assert sound(engine) == expected[-1].audio_hash
    if len(expected) == 2:
        assert "your favourite" in installed[-1].reason


def test_down_skips_the_same_spot_in_plans_settle_and_roll(
    rig,  # noqa: F811
    shelve,
    wild_move,  # noqa: F811
    monkeypatch,
):
    engine, _, _ = rig
    clean, trick = shelve("echo_out", 4), shelve("test_wild", 3)
    a, b = (engine.tracks.songs[tid] for tid in (A, B))

    def choice(one):
        ratings.rate(engine.config.db_path, ratings.recipe_spot(one), False)
        return live.planner.Choice(one.transition, recipe.context_of(one.settings, a, b), False, "blocked")

    plain, wild = choice(clean), choice(trick)
    calls = []

    def blocked(*args, **kwargs):
        calls.append(len(kwargs["spent"]))
        return plain if not kwargs["spent"] else "no other spot"

    monkeypatch.setattr(live.planner, "plan_transition", blocked)
    installed = []
    engine.on_mix = installed.append
    step(engine)
    assert calls == [0, 1]
    assert not installed and engine._next is None
    engine._chaos = Dial()
    engine.set_chaos(3)
    engine._roll(wild.ctx, lambda: {wild.name: wild}, False, live._Item(b.track), (frozenset(),) * 2, 1)
    assert engine._chaos.asked
    assert not any(c.move == wild.name for ask in engine._chaos.asked for c in ask.candidates)
