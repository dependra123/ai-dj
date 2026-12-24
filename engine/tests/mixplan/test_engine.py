"""Compare replay with a live render made without going through recipe settings."""

import threading
from dataclasses import replace

import numpy as np
import pytest
from singers import context, loader

from dj.config import load_config
from dj.contracts import MixRecipe, RecipeCheck
from dj.engine import planner
from dj.engine.mixdown import mixdown
from dj.engine.transitions import REGISTRY
from dj.mixplan import best, checks, recipe, spots, versions


def live(world, name, **changes):
    a, b = world.old, world.new
    move = REGISTRY[name]
    ctx = replace(context(a, b, move.min_bars), **changes)
    choice = planner.Choice(name, ctx, False, "test")
    settings = recipe.settings_of(choice, a.song, b.song, ctx.in_.cue_s, [])
    outgoing = []
    made = mixdown(move.render(ctx), ctx, a.song.audio, b.song.audio, loader(a, b), outgoing)
    played = recipe.Replayed(ctx, made, outgoing[0])
    saved = recipe.to_recipe(choice, settings, played, {})
    return MixRecipe.model_validate_json(saved.model_dump_json()), made


def test_clean_replay_waits_for_both_lines(world):
    one, made = live(world, "filter_fade", exit_beat=13.25, voice_beat=7.8, carry=1)
    assert made.plan.land == 16
    assert one.settings["mix"]["voice_beat"] == 7.8
    best.Settings.model_validate(one.settings)
    again = recipe.replay(one, world.old.song, world.new.song, loader(world.old, world.new))
    assert (again.ctx.exit_beat, again.ctx.voice_beat, again.ctx.carry) == (13.25, 7.8, 1)
    assert np.array_equal(made.audio, again.made.audio)
    del one.settings["mix"]["voice_beat"]
    with pytest.raises(recipe.DoesNotFit):
        recipe.replay(one, world.old.song, world.new.song, loader(world.old, world.new))


def test_repeat_defaults_bed_but_needs_last_word_before_calling_engine(world, monkeypatch):
    one, made = live(world, "beat_repeat")
    move = one.settings["move"]
    assert move["move"] == "beat_repeat" and move.pop("bed") == 1
    args = world.old.song, world.new.song, loader(world.old, world.new)
    assert np.array_equal(recipe.replay(one, *args).made.audio, made.audio)
    del move["last"]
    monkeypatch.setattr(recipe, "render", lambda *_: pytest.fail("replayed a pre-last roll"))
    with pytest.raises(recipe.DoesNotFit):
        recipe.replay(one, *args)


def test_snapshot_excludes_pre_last_repeat_even_with_matching_hashes(world):
    one, _ = live(world, "beat_repeat")
    pair = one.from_id, one.to_id
    phrases = {one.from_id: {one.out_at_s}, one.to_id: {one.in_at_s}}
    one.checks = [RecipeCheck(name=n, ok=True, value=0, note="") for n in checks.NAMES]
    one.versions = versions.recipe_versions(one.transition, {}, {}, None)
    args = pair, lambda *_: {}, phrases, load_config().fxbank_dir, "none"
    best._validate(one, *args)
    del one.settings["move"]["last"]
    one.id = recipe.recipe_id(*pair, one.transition, one.settings, one.audio_hash)
    with pytest.raises(ValueError, match="obsolete beat repeat"):
        best._validate(one, *args)


def test_filter_requests_two_bars_on_a_phrase(world, monkeypatch):
    def ask(*args, **kw):
        assert kw["plan"].bars == 2
        assert kw["any_bar"] is False
        return "asked"

    monkeypatch.setattr(planner, "plan_transition", ask)
    a, b = world.old.song, world.new.song
    assert spots._ask("filter_fade", a, b, (frozenset(), frozenset()), 1, 80, 1, set()) == "asked"


def test_custom_loader_is_safe_for_parallel_clips(world):
    one, _ = live(world, "beat_repeat")
    owner, seen = threading.get_ident(), set()
    source = loader(world.old, world.new)

    def load(tid, name):
        assert threading.get_ident() == owner
        assert (tid, name) not in seen
        seen.add((tid, name))
        return source(tid, name)

    recipe.replay(one, world.old.song, world.new.song, load)
    assert (world.old.song.id, "drums") in seen


def test_full_quality_render(world, monkeypatch):
    one, _ = live(world, "filter_fade")

    def full(*args, **kwargs):
        assert kwargs["draft"] is False
        return mixdown(*args, **kwargs)

    monkeypatch.setattr(recipe, "mixdown", full)
    recipe.render(one.transition, one.settings, world.old.song, world.new.song,
                  loader(world.old, world.new), load_config().fxbank_dir)


def test_new_voice_fault_is_a_cut():
    assert checks._veto_name("b starts inside a line at 0.52s") == "cut_word"
