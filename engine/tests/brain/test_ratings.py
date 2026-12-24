"""Which mixes count as the same one, what the thumbs add up to, and favourites on made-up songs."""

import io
import sqlite3
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, str(Path(__file__).parents[1] / "engine" / "wild"))

from singers import Singer, context, save, singer  # noqa: E402

from dj.analysis.cache import write_model  # noqa: E402
from dj.brain import ratings  # noqa: E402
from dj.brain.db import connect  # noqa: E402
from dj.config import load_config  # noqa: E402
from dj.contracts import MixRecipe  # noqa: E402
from dj.engine import planner  # noqa: E402
from dj.engine.dsp import SR  # noqa: E402
from dj.engine.mixdown import mixdown  # noqa: E402
from dj.engine.tracks import StemStore, cached_analysis, load_song  # noqa: E402
from dj.engine.transitions import REGISTRY  # noqa: E402
from dj.files import track_id  # noqa: E402

A, B = "a" * 16, "b" * 16


def spot(**changes) -> ratings.Spot:
    made = ratings.spot_of(A, B, "beat_repeat", 8, 61.0, 100.0, 19.5, 95.0, {"src": 32.0, "land": 16.0})
    return replace(made, **changes)


def recipe(rid="r1", out_s=61.0, transition="beat_repeat") -> MixRecipe:
    mix = {
        "out_s": out_s, "out_bpm": 100.0, "in_s": 19.5, "in_bpm": 95.0, "leaves_s": out_s,
        "stems_from": [], "stems_to": [],
    }  # fmt: skip
    return MixRecipe(
        id=rid, from_id=A, to_id=B, transition=transition, tier="wild", out_at_s=out_s, in_at_s=19.5,
        lands_at_s=40, bars=8, stretch_ratio=1, seed=1,
        settings={"mix": mix, "move": {"src": 32.0, "land": 16.0}, "clips": []}, clips=[], versions={},
        checks=[], score=0.5, reason="", audio_hash="0" * 32, created_at="2026-12-23T00:00:00+00:00",
    )  # fmt: skip


def db() -> Path:
    return load_config().db_path


def thumbs() -> ratings.Thumbs:
    return ratings.Thumbs.load(db())


# --- the same mix --------------------------------------------------------------------------------


def test_the_same_mix_is_the_same_places_in_the_same_songs():
    base = spot()
    assert base.same(spot(out_s=62.9, in_s=19.52, drop_s=base.drop_s - 1.0))  # a nudged grid, drum lock
    assert not base.same(spot(out_s=61.0 + 19.2))  # the next phrase
    assert not base.same(spot(drop_s=base.drop_s + 20.2))
    assert not base.same(spot(land_s=base.land_s + 4.8))
    assert not base.same(spot(transition="echo_out"))
    assert not base.same(spot(bars=16))  # twice as long
    assert not base.same(spot(to_id="c" * 16))


def test_a_thumbs_down_holds_after_a_replan_gives_the_mix_a_new_id():
    ratings.rate(db(), ratings.recipe_spot(recipe("first")), up=False)
    again = recipe("second", out_s=61.01)
    assert thumbs().blocks(again)  # read afresh, as after a restart
    assert not thumbs().blocks(recipe("elsewhere", out_s=80.2))
    assert not thumbs().blocks(recipe("other", transition="echo_out"))
    asked = []

    def ask(down):
        asked.append(down)
        return next((r for r in (again, recipe("elsewhere", out_s=80.2)) if r.id not in down), None)

    assert ratings.allowed_recipe(ask, thumbs()).id == "elsewhere"
    assert asked == [frozenset(), frozenset({"second"})]
    assert ratings.allowed_recipe(lambda down: again, thumbs()) is None


def test_the_newest_thumb_counts_and_undo_brings_back_the_one_before():
    down, key = ratings.rate(db(), spot(), up=False)
    up, again = ratings.rate(db(), spot(out_s=61.3), up=True)
    assert key == again
    assert not thumbs().blocks_spot(spot())
    assert [r.up for r in thumbs().ratings()] == [True]  # one mix counts once
    ratings.undo(db(), up)
    assert thumbs().blocks_spot(spot())
    ratings.undo(db(), down)
    assert thumbs().rating_of(spot()) is None


def test_an_older_thumbs_down_is_not_unblocked_by_a_thumbs_up_on_another_mix():
    ratings.rate(db(), spot(out_s=60.0), up=False)
    ratings.rate(db(), spot(out_s=62.4), up=False)
    ratings.rate(db(), spot(out_s=64.8), up=True)
    assert thumbs().blocks_spot(spot(out_s=60.0))  # not the same mix as the up
    assert not thumbs().blocks_spot(spot(out_s=62.4))


@pytest.mark.parametrize("factor, bars", [(0.5, 4), (2.0, 16)])
def test_a_thumbs_down_holds_after_a_half_or_double_tempo_analysis(factor, bars):
    ratings.rate(db(), spot(), up=False)
    again = ratings.spot_of(
        A, B, "beat_repeat", bars, 61.0, 100.0 * factor, 19.5, 95.0 * factor,
        {"src": 32.0 * factor, "land": 16.0 * factor},
    )  # fmt: skip
    assert thumbs().blocks_spot(again)


def test_unreadable_rows_are_skipped_and_left_in_place():
    ratings.rate(db(), spot(), up=False)
    with connect(db()) as base:
        base.execute("INSERT INTO ratings(at, mix_key, spot, up) VALUES ('t', 'k', '{', 1)")
        base.execute("INSERT INTO favourites VALUES ('bad', 'k', 'n', '{}', '{}', 't', NULL)")
    assert thumbs().blocks_spot(spot())
    assert thumbs().favourite_pairs() == frozenset()
    assert ratings.favourites(load_config(), lambda tid: None) == []
    ratings.rate(db(), spot(out_s=120.0), up=True)
    with connect(db()) as base:
        assert base.execute("SELECT COUNT(*) FROM ratings").fetchone()[0] == 3
        assert base.execute("SELECT COUNT(*) FROM favourites").fetchone()[0] == 1


def test_thumbs_that_cannot_be_read_leave_the_last_ones_in_force():
    ratings.rate(db(), spot(), up=False)
    last = thumbs()
    db().write_bytes(b"not a database, " * 100)
    assert ratings.Thumbs.load_or(db(), last) is last


def test_one_tap_nudges_a_move_and_never_bans_it():
    ratings.rate(db(), spot(), up=False)
    assert thumbs().likes() == {"beat_repeat": -0.05}
    assert thumbs().nudged("beat_repeat", 0.8) == pytest.approx(0.75)
    assert not thumbs().blocks_spot(spot(out_s=120.0))
    for n in range(1, 20):
        ratings.rate(db(), spot(out_s=61 + 20 * n), up=False)
    assert thumbs().likes()["beat_repeat"] == -0.2  # mixplan's own limit
    assert thumbs().nudged("beat_repeat", 0.1) == 0.01  # still possible
    assert thumbs().nudged("beat_repeat", 0.0) == 0.0  # no fit stays no fit


def test_reading_before_anything_was_rated_makes_no_database():
    assert thumbs().ratings() == []
    assert not db().exists()


def test_the_new_tables_leave_what_is_there_alone():
    with connect(db()) as base:
        base.execute("INSERT INTO plays(track_id, started_at) VALUES ('x', 'then')")
    ratings.rate(db(), spot(), up=True)
    with connect(db()) as base:
        assert [r["track_id"] for r in base.execute("SELECT * FROM plays")] == ["x"]
        assert base.execute("PRAGMA user_version").fetchone()[0] == 1
    with sqlite3.connect(db()) as base:
        assert base.execute("SELECT COUNT(*) FROM ratings").fetchone()[0] == 1


def test_only_a_favourite_pair_gets_the_set_builders_bonus():
    pairs = {(A, B)}
    assert ratings.favourite_bonus(A, B, pairs) == ratings.FAVOURITE_BONUS
    assert ratings.favourite_bonus(B, A, pairs) == 0
    assert ratings.favourite_bonus(None, B, pairs) == 0


# --- favourites, on songs that exist --------------------------------------------------------------


@dataclass
class World:
    data: Path
    library: Path
    old: Singer
    new: Singer

    def track_of(self, tid):
        found = next((s.song.track for s in (self.old, self.new) if s.song.id == tid), None)
        return found if found and Path(found.path).is_file() else None


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    library = tmp_path / "songs"
    library.mkdir()
    monkeypatch.setenv("DJ_LIBRARY", str(library))
    made = []
    for n, one in enumerate(
        (singer(A, 100.0, 0), singer(B, 95.0, 1, first=0.731, prefix="n"))
    ):  # fmt: skip
        path = library / f"song {n}.wav"
        sf.write(path, one.song.audio, SR, subtype="FLOAT")
        tid = track_id(path)
        analysis = one.song.analysis.model_copy(update={"track_id": tid})
        track = one.song.track.model_copy(update={"id": tid, "path": str(path), "title": f"Song {n}"})
        words = one.words.model_copy(update={"track_id": tid})
        ready = Singer(replace(one.song, track=track, analysis=analysis), one.stems, words)
        save(ready)
        write_model(load_config().track_cache(tid) / "analysis.json", analysis)
        made.append(ready)
    return World(load_config().data_dir, library, *made)


def live(world: World, move: str, **changes):
    """A mix made the way the engine makes one: its own songs and stems, and no recipe."""
    ctx = replace(context(world.old, world.new, REGISTRY[move].min_bars), **changes)
    config = load_config()
    old, new = (load_song(s.song.track, cached_analysis(config, s.song.id)) for s in (world.old, world.new))
    stems = StemStore(config)
    stems.gains = {old.id: old.gain, new.id: new.gain}
    made = mixdown(REGISTRY[move].render(ctx), ctx, old.audio, new.audio, stems, [])
    choice = planner.Choice(move, ctx, bool(getattr(REGISTRY[move], "synced", False)), "test")
    return ratings.LiveMix.of(choice, ctx.in_.cue_s, old, new, made), made


def keep(world: World, move: str = "beat_repeat"):
    mix, made = live(world, move)
    found = ratings.rebuild(load_config(), mix)
    assert found is not None
    _, key = ratings.rate(db(), mix.spot(), up=True)
    favourite_id, new = ratings.save_favourite(load_config(), found, key, mix.old, mix.new)
    assert new
    return favourite_id, found, made


def listed(world: World):
    return ratings.favourites(load_config(), world.track_of)


@pytest.mark.parametrize("move", ["filter_fade", "beat_repeat"])
def test_a_favourite_replays_the_same_audio_after_a_restart(world, move):
    favourite_id, saved, made = keep(world, move)
    ratings._hashes.clear()
    config = load_config()
    [found] = listed(world)
    assert (found.id, found.recipe, found.problem) == (favourite_id, saved, None)
    assert found.name == "Song 0 into Song 1"
    old, new = (load_song(s.song.track, cached_analysis(config, s.song.id)) for s in (world.old, world.new))
    stems = StemStore(config)
    stems.gains = {old.id: old.gain, new.id: new.gain}
    again, played = ratings.replay_favourite(config, old, new, stems)
    assert again.id == favourite_id
    assert np.array_equal(played.made.audio, made.audio)
    assert (played.made.a_from, played.made.b_to) == (made.a_from, made.b_to)
    assert ratings.replay_favourite(config, old, new, stems, after_s=1e6) is None
    assert ratings.Thumbs.load(db()).favourite_pairs() == {(old.id, new.id)}


def test_the_rebuilt_recipe_keeps_the_old_drums_the_engine_kept(world):
    mix, _ = live(world, "filter_fade", carry=1)
    assert ratings.rebuild(load_config(), mix).settings["mix"]["carry"] == 1


def test_an_off_phrase_entry_is_not_saved_even_when_the_audio_matches(world):
    mix, _ = live(world, "filter_fade")
    assert ratings.rebuild(load_config(), replace(mix, planned_in_s=mix.planned_in_s + 0.1)) is None


def test_a_mix_that_does_not_come_out_the_same_is_not_saved(world):
    mix, _ = live(world, "filter_fade")
    assert ratings.rebuild(load_config(), replace(mix, audio_hash="0" * 32)) is None


def test_the_listener_hears_it_with_a_little_of_both_songs(world):
    favourite_id, _, made = keep(world)
    audio, rate = sf.read(io.BytesIO(ratings.preview(load_config(), favourite_id, world.track_of)))
    assert rate == SR
    assert len(made.audio) < len(audio) <= len(made.audio) + 2 * ratings.PREVIEW_S * SR


def change_grid(world):
    one = world.new.song
    analysis = one.analysis.model_copy(update={"beats": [b + 0.01 for b in one.analysis.beats]})
    write_model(load_config().track_cache(one.id) / "analysis.json", analysis)


def change_stems(world):
    path = load_config().track_cache(world.old.song.id) / "stems" / "drums.flac"
    sf.write(path, world.old.stems["drums"] * 0.5, SR, subtype="PCM_24")


def change_file(world):
    path = Path(world.old.song.track.path)
    sf.write(path, world.old.song.audio * 0.5, SR, subtype="FLOAT")


def remove_file(world):
    Path(world.old.song.track.path).unlink()


@pytest.mark.parametrize(
    "change, sentence",
    [
        (change_grid, "The beat grid of Song 1 has changed."),
        (change_stems, "The stems of Song 0 have changed."),
        (change_file, "The file for Song 0 has changed."),
        (remove_file, "Song 0 is missing from your music folder."),
    ],
)
def test_a_changed_song_flags_its_favourite_and_leaves_it_alone(world, change, sentence):
    favourite_id, saved, _ = keep(world, "filter_fade")
    change(world)
    [found] = listed(world)
    assert (found.id, found.problem, found.recipe) == (favourite_id, sentence, saved)
    with pytest.raises(ValueError, match="."):
        ratings.preview(load_config(), favourite_id, world.track_of)
    assert [f.id for f in listed(world)] == [favourite_id]


def test_a_mix_that_sounds_different_is_flagged_when_tried(world):
    favourite_id, saved, _ = keep(world, "filter_fade")
    with connect(db()) as base:
        broken = saved.model_copy(update={"audio_hash": "0" * 32})
        base.execute("UPDATE favourites SET recipe = ?", (broken.model_dump_json(),))
    config = load_config()
    old, new = (load_song(s.song.track, cached_analysis(config, s.song.id)) for s in (world.old, world.new))
    stems = StemStore(config)
    stems.gains = {old.id: old.gain, new.id: new.gain}
    assert ratings.replay_favourite(config, old, new, stems) is None
    assert listed(world)[0].problem == ratings.CHANGED_MESSAGE
    assert ratings.Thumbs.load(db()).usable() == []


@pytest.mark.parametrize("error", [PermissionError("locked"), RuntimeError("busy")])
def test_a_passing_error_does_not_flag_a_favourite(world, monkeypatch, caplog, error):
    favourite_id, _, _ = keep(world, "filter_fade")
    config = load_config()
    old, new = (load_song(s.song.track, cached_analysis(config, s.song.id)) for s in (world.old, world.new))
    stems = StemStore(config)
    stems.gains = {old.id: old.gain, new.id: new.gain}

    def fail(*args, **kwargs):
        raise error

    with monkeypatch.context() as patch:
        patch.setattr("dj.mixplan.recipe.render", fail)
        for _ in range(2):
            assert ratings.replay_favourite(config, old, new, stems) is None
        assert caplog.text.count("will try again") == 1
        with pytest.raises(ValueError, match="just now"):
            ratings.preview(config, favourite_id, world.track_of)
        patch.setattr(ratings, "_load_songs", fail)
        with pytest.raises(ValueError, match="just now"):
            ratings.preview(config, favourite_id, world.track_of)
    assert listed(world)[0].problem is None
    again, _ = ratings.replay_favourite(config, old, new, stems)
    assert again.id == favourite_id


def test_a_flagged_favourite_is_not_counted_as_saved(world):
    old_id, saved, _ = keep(world, "filter_fade")
    mix, _ = live(world, "filter_fade")
    _, key = ratings.rate(db(), mix.spot(), up=True)
    config = load_config()
    assert ratings.save_favourite(config, saved, key, mix.old, mix.new) == (old_id, False)
    change_stems(world)
    new_id, new = ratings.save_favourite(config, saved, key, mix.old, mix.new)
    assert new and new_id != old_id
    assert {f.id: f.problem for f in listed(world)} == {
        new_id: None, old_id: "The stems of Song 0 have changed.",
    }  # fmt: skip


def test_a_thumbed_down_favourite_stays_listed_but_is_never_played(world):
    _, saved, _ = keep(world, "filter_fade")
    ratings.rate(db(), ratings.recipe_spot(saved), up=False)
    assert listed(world)[0].problem == ratings.BLOCKED_MESSAGE
    assert ratings.Thumbs.load(db()).usable() == []


def test_the_engines_own_choice_is_recognised_as_the_mix_thumbed_down(world):
    ctx = context(world.old, world.new, REGISTRY["beat_repeat"].min_bars)
    mix, _ = live(world, "beat_repeat")
    ratings.rate(db(), mix.spot(), up=False)
    assert thumbs().blocks_context("beat_repeat", ctx)
    assert thumbs().blocks(ratings.rebuild(load_config(), mix))
    assert not thumbs().blocks_context("filter_fade", ctx)


def test_rename_and_delete(world):
    favourite_id, _, _ = keep(world, "filter_fade")
    ratings.rename(db(), favourite_id, "  The   big one ")
    assert listed(world)[0].name == "The big one"
    with pytest.raises(ValueError):
        ratings.rename(db(), favourite_id, "   ")
    ratings.delete(db(), favourite_id)
    assert listed(world) == []
    for gone in (ratings.delete, lambda *a: ratings.rename(*a, "x")):
        with pytest.raises(LookupError):
            gone(db(), favourite_id)
