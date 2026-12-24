"""Recipes replay to the sample, and a run that is stopped or repeated redoes nothing."""

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from dj.config import load_config
from dj.contracts import MixRecipe
from dj.engine.dsp import SR
from dj.engine.tracks import FolderTracks
from dj.files import track_id
from dj.mixplan import best, plan, recipe, store, versions
from dj.mixplan.plan import Shelf, plan_pair
from dj.mixplan.score import Rating

# The synthetic melody has no high notes to carry a filter fade past the drop.
FEW = ["echo_out", "last_line", "vocal_handover"]


@pytest.fixture
def shelf(world, monkeypatch, tmp_path):
    """Same songs, an empty planner folder, and only three moves so it stays quick."""
    config = load_config()
    monkeypatch.setattr(store, "folder", lambda _: tmp_path / "mixplan")
    monkeypatch.setattr(plan, "moves", lambda: FEW)
    monkeypatch.setattr(plan, "CLEAN_TRIES", 2)
    return Shelf(config, {t.id: t for t in FolderTracks(config.library).tracks()})


@pytest.fixture(scope="module")
def made(_world):
    """One planned pair, shared by the tests that only read it."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DJ_DATA_DIR", str(_world.data))
        patch.setenv("DJ_LIBRARY", str(_world.library))
        patch.setattr(plan, "moves", lambda: [*FEW, "bass_swap"])
        config = load_config()
        shelf = Shelf(config, {t.id: t for t in FolderTracks(config.library).tracks()})
        found, redone = plan_pair(shelf, _world.old.song.id, _world.new.song.id)
    assert found and redone == 4
    return shelf, found


def test_kept_recipes_pass_every_check_and_replay_to_the_sample(made):
    shelf, found = made
    assert len(found.kept) >= 2 and len({r.transition for r in found.kept}) >= 2
    fresh = Shelf(shelf.config, shelf.tracks)  # decoded and measured from the files again
    for one in found.kept:
        assert len(one.checks) == 7 and all(check.ok for check in one.checks)
        again = MixRecipe.model_validate_json(one.model_dump_json())
        played = recipe.replay(again, fresh.song(one.from_id), fresh.song(one.to_id), fresh.stems)
        assert recipe.audio_hash(played.made) == one.audio_hash
        assert one.lands_at_s == played.made.b_to / SR
        if one.transition == "vocal_handover":
            assert np.any(played.outgoing[played.made.land:])
            assert one.lands_at_s > one.in_at_s
    with pytest.raises(recipe.DoesNotFit):
        recipe.replay(again.model_copy(update={"audio_hash": "0" * 32}),
                      fresh.song(one.from_id), fresh.song(one.to_id), fresh.stems)


def test_settings_hold_what_decides_the_sound(made):
    _, found = made
    kept = {r.transition: r for r in found.kept}
    for one in found.kept:
        mix = one.settings["mix"]
        assert {"out_s", "in_s", "planned_in_s", "entry_s", "out_bpm", "in_bpm", "bars", "fold", "seed",
                "exit_beat", "carry", "voice_beat"} <= set(mix)  # fmt: skip
        assert json.loads(json.dumps(one.settings)) == one.settings
    assert "mute_from" in kept["vocal_handover"].settings["move"]


def test_the_id_is_about_the_sound_only(made):
    _, found = made
    one = found.kept[0]
    same = recipe.recipe_id(one.from_id, one.to_id, one.transition, one.settings, one.audio_hash)
    assert same == one.id
    other = json.loads(json.dumps(one.settings))
    other["mix"]["exit_beat"] += 1
    assert recipe.recipe_id(one.from_id, one.to_id, one.transition, other, one.audio_hash) != one.id


def test_a_recipe_refuses_other_songs_and_levels(made):
    shelf, found = made
    one = found.kept[0]
    old, new = shelf.song(one.from_id), shelf.song(one.to_id)
    with pytest.raises(recipe.DoesNotFit):
        recipe.replay(one, new, old, shelf.stems)
    with pytest.raises(recipe.DoesNotFit):
        recipe.replay(one, replace(old, gain=old.gain * 1.1), new, shelf.stems)


@pytest.mark.parametrize("which", ["old", "new"])
@pytest.mark.parametrize("ms", [40, 200])
def test_a_moved_beat_grid_refuses_replay(made, which, ms):
    """The recipe has its own beats and tempos, so its sound would still match, on the old grid."""
    from dj.engine.grid import Grid
    from dj.engine.tracks import shifted

    shelf, found = made
    for one in found.kept:
        songs = {"old": shelf.song(one.from_id), "new": shelf.song(one.to_id)}
        assert recipe.replay(one, *songs.values(), shelf.stems)
        analysis = shifted(songs[which].analysis, ms / 1000, 0)
        songs[which] = replace(songs[which], analysis=analysis, grid=Grid.of(analysis))
        with pytest.raises(recipe.DoesNotFit, match="phrase start"):
            recipe.replay(one, *songs.values(), shelf.stems)


def test_the_live_mixer_plays_the_same_samples(made):
    """A replayed recipe on the live timeline against the offline render of it."""
    from dj.engine.dsp import LOOKAHEAD
    from dj.engine.mixdown import mixdown
    from dj.engine.mixer import Blend, Mixer
    from dj.engine.offline import join
    from dj.engine.transitions import REGISTRY
    from dj.mixplan.spots import spots

    shelf, found = made
    one = found.kept[0]
    old, new = shelf.song(one.from_id), shelf.song(one.to_id)
    stems = shelf.stems.names(old.id), shelf.stems.names(new.id)
    choice = next(s.choice for s in spots(one.transition, old, new, stems, shelf.bank)
                  if not isinstance(s, str) and s.choice.ctx.out.cue_s == one.out_at_s)
    live_ctx = replace(choice.ctx, carry=one.settings["mix"]["carry"])
    live_plan = REGISTRY[choice.name].render(live_ctx)
    ready = mixdown(live_plan, live_ctx, old.audio, new.audio, shelf.stems)
    mixer = Mixer()
    mixer.start(old, "a", ready.a_from - 2 * SR)
    assert mixer.install(Blend(ready, old, new, "a", 2 * SR, one.transition, one.tier))
    offline = join(old, new, recipe.replay(one, old, new, shelf.stems).made, 2, 2)
    live = np.concatenate([mixer.render(4096) for _ in range(len(offline) // 4096 + 1)])
    size = min(len(live), len(offline)) - LOOKAHEAD
    assert np.array_equal(live[:size], offline[:size])


def test_a_thumb_changes_the_choice_without_rendering(made, monkeypatch):
    shelf, found = made
    monkeypatch.setattr(plan, "moves", lambda: [*FEW, "bass_swap"])
    monkeypatch.setattr(plan, "try_move", None)  # would raise
    first = found.kept[0]
    after, redone = plan_pair(shelf, first.from_id, first.to_id, [Rating(first.id, first.transition, False)])
    assert redone == 0 and first.id not in {r.id for r in after.kept}
    assert "thumbs down" in after.dropped[first.id]
    again, _ = plan_pair(shelf, first.from_id, first.to_id)
    assert again.kept == found.kept


def test_a_clip_is_asked_for_again_or_refused(tmp_path):
    from dj.ai.fxbank import store as bank_store
    from dj.ai.fxbank.plan import BANK_VERSION

    rate = 44_100
    noise = np.random.default_rng(1).normal(0, 0.1, (2, 6 * rate)).astype(np.float32)
    noise *= np.linspace(0, 1, noise.shape[1], dtype=np.float32)
    clip = {
        "version": BANK_VERSION, "id": "riser-x", "kind": "riser", "model": "sa3-small-sfx", "prompt": "p",
        "seed": 1, "duration_s": 6.0, "sample_rate": rate, "hit_at_s": 6.0, "pitched": False, "camelot": None,
        "bpm": None, "lufs": -14.0, "path": "elsewhere.wav",
    }  # fmt: skip
    bank_store.write_wav(tmp_path / "riser" / "riser-x.wav", noise, rate)
    bank_store.write_json(tmp_path / "index.json", {"version": BANK_VERSION, "clips": [clip]})
    asked = recipe.bank_clip("bridge", "riser", 2, 101.23456, 7, tmp_path)
    assert asked and asked["id"] == "riser-x" and "path" not in asked
    settings = {"move": {"bridge": None}, "clips": [asked]}
    slot = recipe._with_clips(settings, tmp_path)["bridge"]
    assert slot["path"].endswith(".wav") and slot["hit_at_s"] > 1
    before = versions.bank_version(tmp_path)
    for path in (tmp_path / "riser" / "riser-x.wav", Path(slot["path"])):
        data = path.read_bytes()
        bank_store.write_wav(path, noise * 0.5, rate)
        assert versions.bank_version(tmp_path) == before
        assert not recipe.clips_current([asked], tmp_path)
        with pytest.raises(recipe.DoesNotFit):
            recipe._with_clips(settings, tmp_path)
        path.write_bytes(data)
        assert recipe.clips_current([asked], tmp_path)
    bank_store.write_json(tmp_path / "index.json", {"version": BANK_VERSION, "clips": []})
    assert versions.bank_version(tmp_path) != before
    with pytest.raises(recipe.DoesNotFit):
        recipe._with_clips(settings, tmp_path)


def test_a_second_run_does_nothing_and_a_change_redoes_only_what_it_touches(shelf, world, monkeypatch):
    pair = world.old.song.id, world.new.song.id
    tried = []
    monkeypatch.setattr(plan, "try_move", lambda name, key, *_: tried.append(name) or nothing(name, key))
    assert plan_pair(shelf, *pair)[1] == 3
    path = store.pair_path(shelf.config, *pair)
    written = path.stat().st_mtime_ns
    assert plan_pair(shelf, *pair)[1] == 0 and path.stat().st_mtime_ns == written

    real = versions.move_code
    monkeypatch.setattr(versions, "move_code", lambda name: "new" if name == "last_line" else real(name))
    tried.clear()
    assert plan_pair(shelf, *pair)[1] == 1 and tried == ["last_line"]


def nothing(name, key):
    return store.Tried(move=name, key=key, passed=[], failed=["no spot"])


def test_new_lyrics_make_the_song_new(shelf, world):
    from dj.analysis import lyrics

    path = lyrics.path_of(world.clash.song.id)
    text = path.read_text(encoding="utf-8")
    before = shelf.measured(world.clash.song.id)
    try:
        stat = path.stat()
        path.write_text(text.replace("synthetic", "SYNTHETIC"), encoding="utf-8")
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert path.stat().st_size == stat.st_size
        after = shelf.measured(world.clash.song.id)
        assert after["lyrics"] != before["lyrics"] and after["stems"] == before["stems"]
    finally:
        path.write_text(text, encoding="utf-8")


def test_killed_worker_leaves_complete_pair_and_next_run_cleans_temp(world, monkeypatch):
    config = load_config()
    pair = world.new.song.id, world.old.song.id
    monkeypatch.setattr(plan, "moves", lambda: [])
    tracks = FolderTracks(config.library).tracks()
    shelf = Shelf(config, {t.id: t for t in tracks})
    previous = plan_pair(shelf, *pair)[0]
    child = """
import os, sys
from dj.config import load_config
from dj.mixplan import store
config = load_config()
pair = store.load(config, *sys.argv[1:])
pair.seconds = 999
os.replace = lambda *_: os._exit(37)
store.save(config, pair)
"""
    worker = subprocess.run([sys.executable, "-c", child, *pair], timeout=20)
    assert worker.returncode == 37
    assert list(store.folder(config).glob("pairs/*.tmp"))
    assert store.load(config, *pair) == previous
    assert plan.run(config, tracks, [pair], workers=1).ready == 1
    assert not list(store.folder(config).glob("pairs/*.tmp"))


@pytest.fixture
def crew(tmp_path, monkeypatch):
    """Share out pairs a, b, c... to workers that die on some: -> (report, what was said, attempts)."""
    from types import SimpleNamespace

    monkeypatch.syspath_prepend(Path(__file__).parent)  # new processes get the same path
    from crew import fragile

    monkeypatch.setattr(plan, "_work", fragile)

    def share(names, dies, workers=1, raises=""):
        log = tmp_path / "attempts"
        log.write_text("")
        monkeypatch.setenv("CREW_LOG", str(log))
        monkeypatch.setenv("CREW_DIES", json.dumps(dies))
        monkeypatch.setenv("CREW_RAISES", raises)
        tracks = {name: SimpleNamespace(title=name.upper()) for name in [*names, "z"]}
        shelf = SimpleNamespace(config=None, tracks=tracks, hashes={})
        report, said = plan.Report(pairs=len(names)), []
        plan._share_out(shelf, [(name, "z") for name in names], workers, [], report, said.append)
        return report, said, log.read_text().split()

    return share


def test_a_dead_worker_is_replaced_and_its_pair_tried_again_last(crew):
    report, said, attempts = crew("abc", {"a": 1})
    assert attempts == ["a", "b", "c", "a"]
    assert (report.done, report.left, report.problems) == (3, 0, [])
    assert "A into Z: its worker died (exit code 3)" in said[0]


def test_a_pair_that_kills_two_workers_is_put_aside(crew):
    report, _, attempts = crew("abc", {"a": 99}, workers=2)
    assert attempts.count("a") == 2 and sorted(set(attempts)) == ["a", "b", "c"]
    assert (report.done, report.left) == (2, 1)
    assert len(report.problems) == 1 and "Put aside" in report.problems[0]


def test_workers_are_not_replaced_for_ever_and_what_is_left_is_said(crew):
    names = "abcdefghij"
    report, said, attempts = crew(names, dict.fromkeys(names, 99))
    assert len(attempts) == plan.MAX_HIRES + 1  # the first worker and its replacements
    assert report.done == 0 and report.left == len(names)
    assert said[-1] == report.problems[-1] == "No worker left for 10 pairs. Run it again to carry on."


def test_left_counts_pairs_that_failed_or_could_not_be_read(shelf, world, crew, monkeypatch):
    report, _, _ = crew("abc", {}, raises="b")
    assert (report.done, report.left) == (2, 1) and "b broke" in report.problems[0]

    a, b, c = (one.song.id for one in world.singers)
    monkeypatch.setattr(plan, "moves", lambda: [])
    plan_pair(shelf, a, b)
    real = Shelf.measured
    monkeypatch.setattr(Shelf, "measured", lambda self, tid: None if tid == c else real(self, tid))
    report = plan.run(shelf.config, list(shelf.tracks.values()), [(a, b), (a, c)], workers=1)
    assert (report.ready, report.done, report.left) == (1, 0, 1)


def test_a_lost_drive_is_not_a_verdict(shelf, world, monkeypatch):
    def gone(*_):
        raise OSError("the drive went away")

    monkeypatch.setattr(plan, "try_move", gone)
    with pytest.raises(OSError):
        plan_pair(shelf, world.old.song.id, world.new.song.id)
    assert store.load(shelf.config, world.old.song.id, world.new.song.id) is None


def test_a_comment_does_not_undo_the_night(tmp_path, monkeypatch):
    monkeypatch.setattr(versions, "PACKAGE", tmp_path)
    said = []
    for text in ('"""One."""\nx = 1\n', '"""Two."""\r\n# why\r\nx = 1\r\n', "x = 2\n"):
        (tmp_path / "part.py").write_bytes(text.encode())
        versions.code.cache_clear()
        said.append(versions.code("part"))
    versions.code.cache_clear()
    assert said[0] == said[1] != said[2]


def test_a_source_between_phrases_is_not_rendered(shelf, world, monkeypatch):
    a, b = shelf.song(world.old.song.id), shelf.song(world.new.song.id)
    real, moved = plan.settings_of, []

    def elsewhere(*args):
        settings = real(*args)
        settings["move"]["src"] = settings["move"].get("src", 0.0) + 4  # one bar on
        moved.append(settings)
        return settings

    monkeypatch.setattr(plan, "settings_of", elsewhere)
    monkeypatch.setattr(plan, "render", None)  # would raise
    tried = plan.try_move("vocal_handover", "key", a, b, shelf, {})
    assert moved and not tried.passed and "off_grid: source outside a phrase start" in tried.failed


def test_likely_pairs_put_near_songs_first(world):
    from dj.mixplan.pairs import likely

    one = world.old.song.analysis
    near = one.model_copy(update={"bpm": 101.0})
    far = one.model_copy(update={"bpm": 140.0, "key": one.key.model_copy(update={"camelot": "2B"})})
    pairs = likely({"a": one, "b": near, "c": far})
    assert len(pairs) == 6 and pairs[0] == ("a", "b")
    assert likely({"a": one, "b": near, "c": far}, top=1)[0] == ("a", "b")
    assert likely({}) == []


def test_retry_unexpected_error_next_run_only_and_stop_after_three_retries(shelf, world, monkeypatch):
    pair = world.old.song.id, world.new.song.id
    calls = []

    def fails(name, key, *_):
        calls.append(name)
        if name == "last_line" or (name == "echo_out" and calls.count(name) == 1):
            raise RuntimeError("transient")
        return nothing(name, key)

    monkeypatch.setattr(plan, "try_move", fails)
    first, _ = plan_pair(shelf, *pair)
    assert [t.move for t in first.tried] == ["vocal_handover"]
    assert not plan.up_to_date(shelf, pair, [])
    for _ in range(5):
        plan_pair(shelf, *pair)
    assert calls.count("echo_out") == 2 and calls.count("last_line") == 4
    assert plan.up_to_date(shelf, pair, [])


def test_versions_include_planner_numba_and_decoders():
    assert "mixplan/plan" in versions.MIXPLAN
    used = versions.recipe_versions("last_line", {}, {}, None)
    assert used["mixplan"] == versions.code(*versions.MIXPLAN)
    for component in ("numba=", "libsndfile="):
        assert component in versions._libraries()


@pytest.fixture
def ffmpeg(monkeypatch):
    """Decide what `ffmpeg -version` does. Counts how often it is asked."""
    asked = []

    def answer(with_):
        def run(*_, **__):
            asked.append(1)
            if isinstance(with_, Exception):
                raise with_
            return with_

        versions._ffmpeg.cache_clear()
        monkeypatch.setattr(versions.subprocess, "check_output", run)
        return asked

    yield answer
    versions._ffmpeg.cache_clear()


GONE = FileNotFoundError("ffmpeg")
HANGS = subprocess.TimeoutExpired("ffmpeg", 5)


def test_a_song_read_without_ffmpeg_does_not_depend_on_it(snapshot, ffmpeg):
    pair = snapshot.from_id, snapshot.to_id
    assert snapshot.decoders == ("soundfile", "soundfile")
    for state in (b"ffmpeg version 8", GONE, HANGS):
        asked = ffmpeg(state)
        best.refresh()
        assert best._book.current(*pair) == snapshot.kept and not asked


def test_a_song_that_needs_ffmpeg_follows_its_version(shelf, world, monkeypatch, ffmpeg):
    a, b, c = (one.song.id for one in world.singers)
    monkeypatch.setattr(plan, "moves", lambda: ["echo_out"])
    real = versions.decoder
    monkeypatch.setattr(
        versions, "decoder", lambda path: "ffmpeg" if track_id(path) == a else real(path)
    )
    monkeypatch.setattr(best, "_book", None)
    asked = ffmpeg(b"ffmpeg version 8")
    planned, _ = plan_pair(shelf, a, b)
    assert planned.decoders == ("ffmpeg", "soundfile") and len(asked) == 1
    used = planned.kept[0].versions
    assert used["decoder_from"] == "ffmpeg" and used["ffmpeg_from"] and "ffmpeg_to" not in used
    assert plan.up_to_date(shelf, (a, b), [])
    best.refresh()
    assert best._book.current(a, b)
    for state in (b"ffmpeg version 9", GONE, HANGS):
        ffmpeg(state)
        assert not plan.up_to_date(shelf, (a, b), [])
        best.refresh()  # a song that can't be read leaves the rest alone
        assert not best._book.current(a, b)
    assert plan_pair(shelf, b, c)[0].decoders == ("soundfile", "soundfile")


def test_the_decoder_is_the_one_that_read_the_file(world, tmp_path):
    assert versions.decoder(world.library / "song 0.wav") == "soundfile"
    (tmp_path / "other.m4a").write_bytes(b"not something libsndfile knows" * 50)
    assert versions.decoder(tmp_path / "other.m4a") == "ffmpeg"


def test_changed_scoring_keeps_the_renders(shelf, world, monkeypatch):
    for part in ("best", "cli", "pairs", "score", "store", "versions"):
        assert f"mixplan/{part}" not in versions.MIXPLAN + versions.RULES + versions.SOUND
    pair = world.old.song.id, world.new.song.id
    before, _ = plan_pair(shelf, *pair)
    monkeypatch.setattr(plan, "quality", lambda *_: (0.123, "another taste"))
    monkeypatch.setattr(plan, "try_move", None)  # would raise
    assert plan.up_to_date(shelf, pair, [])
    after = store.load(shelf.config, *pair)
    assert after.tried == before.tried and {r.score for r in after.kept} <= {0.123, 0.0}


def test_worker_reloads_analysis_and_stem_and_discards_racing_result(shelf, world, monkeypatch):
    from dj.analysis.cache import write_model

    a, b = world.old.song, world.new.song
    old = shelf.song(a.id)
    drum = shelf.stems(a.id, "drums")
    folder = shelf.config.track_cache(a.id)
    analysis = folder / "analysis.json"
    stem = folder / "stems/drums.flac"
    original = stem.read_bytes()
    try:
        write_model(analysis, a.analysis.model_copy(update={"gain_db_to_target": -3.0}))
        assert shelf.song(a.id).gain < old.gain
        write_model(analysis, a.analysis)
        shelf.song(a.id)
        drum = shelf.stems(a.id, "drums")
        stem.write_bytes((folder / "stems/bass.flac").read_bytes())
        shelf.song(a.id)
        assert not np.array_equal(shelf.stems(a.id, "drums"), drum)

        def changes(name, key, *_):
            stem.write_bytes(original)
            return nothing(name, key)

        monkeypatch.setattr(plan, "try_move", changes)
        with pytest.raises(RuntimeError, match="measured again"):
            plan_pair(shelf, a.id, b.id)
        assert store.load(shelf.config, a.id, b.id) is None
    finally:
        stem.write_bytes(original)
        write_model(analysis, a.analysis)


@pytest.fixture
def snapshot(made, shelf, monkeypatch):
    _, found = made
    monkeypatch.setattr(best, "_book", None)
    store.save(shelf.config, found)
    return found.model_copy(deep=True)


def test_best_recipe_reads_only_memory_until_refresh(snapshot, monkeypatch):
    pair = snapshot.from_id, snapshot.to_id
    assert best.best_recipe(*pair, 0, []) is None
    best.warm()
    snapshot.kept.clear()
    store.save(load_config(), snapshot)

    def unexpected(*args, **kwargs):
        pytest.fail("lookup tried to read from disk")

    with monkeypatch.context() as patch:
        patch.setattr(best, "load_config", unexpected)
        patch.setattr(os, "stat", unexpected)
        patch.setattr("builtins.open", unexpected)
        clean = best.best_recipe(*pair, 0, [])
        assert clean and clean.tier == "clean"
        assert best.best_recipe(*pair, 0, [], after_s=200) is None
        assert best.best_recipe(*pair, 0, [], down={clean.id}) is None
        clean.settings.clear()
        assert best.best_recipe(*pair, 0, []).settings
    best.refresh()
    assert best.best_recipe(*pair, 3, []) is None


def test_snapshot_skips_bad_recipes_once_and_obeys_disable(snapshot, caplog):
    from dj.engine.transitions.wild import enable

    pair = snapshot.from_id, snapshot.to_id
    good = snapshot.kept[0]
    assert good.transition == "vocal_handover"
    broken = [good.model_copy(deep=True) for _ in range(8)]
    broken[0].checks[0].ok = False
    broken[1].from_id = snapshot.to_id
    broken[2].settings.pop("mix")
    broken[3].settings["mix"].pop("gain_to")
    broken[4].transition = "unknown"
    broken[5].checks.pop()
    broken[6].settings["move"].pop("mute_from")
    broken[7].id = "another-id"
    snapshot.kept = [*broken, good]
    store.save(load_config(), snapshot)
    best.warm()
    assert best._book.current(*pair) == [good]
    assert best.best_recipe(*pair, 3, []) == good
    assert len([r for r in caplog.records if r.name == "dj.mixplan"]) == len(broken)
    try:
        enable(good.transition, False)
        assert best.best_recipe(*pair, 3, []) is None
        best.refresh()
        assert not best._book.current(*pair)
    finally:
        enable(good.transition)


def test_changed_middle_and_missing_song_invalidate_snapshot_and_replay(snapshot, shelf):
    pair = snapshot.from_id, snapshot.to_id
    best.warm()
    one = best.best_recipe(*pair, 0, [])
    assert one.transition == "echo_out"
    path = Path(shelf.tracks[one.from_id].path)
    at = round((one.out_at_s - 0.5) * SR)
    original = path.read_bytes()
    try:
        # FLOAT stereo. Editing with a WAV writer can also rewrite the header's PEAK timestamp.
        with path.open("r+b") as f:
            f.seek(original.index(b"data") + 8 + at * 8)
            f.write(bytes(SR * 8))
        assert track_id(path) == one.from_id
        best.refresh()
        assert best.best_recipe(*pair, 3, []) is None
        with pytest.raises(recipe.DoesNotFit):
            recipe.replay(one, shelf.song(pair[0]), shelf.song(pair[1]), shelf.stems)
        path.write_bytes(original)
        best.refresh()
        assert best.best_recipe(*pair, 3, [])
        path.unlink()
        best.refresh()
        assert best.best_recipe(*pair, 3, []) is None
    finally:
        path.write_bytes(original)


@pytest.fixture
def held_open():
    """Another program has a file open and lets nobody else in."""
    import ctypes

    opened = []

    def hold(path):
        create = ctypes.windll.kernel32.CreateFileW
        create.restype = ctypes.c_void_p
        handle = create(str(path), 0x80000000, 0, None, 3, 0, None)
        assert handle != ctypes.c_void_p(-1).value
        opened.append(handle)

    def let_go():
        while opened:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(opened.pop()))

    hold.let_go = let_go
    yield hold
    let_go()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file locks")
@pytest.mark.parametrize("which", ["song", "stem", "stem never measured", "analysis"])
def test_a_locked_file_leaves_out_that_song_only(snapshot, shelf, world, monkeypatch, held_open, which):
    monkeypatch.setattr(plan, "moves", lambda: ["echo_out"])
    a, b, c = (one.song.id for one in world.singers)
    others, _ = plan_pair(shelf, b, a)
    kept = {(a, b): snapshot.kept, (b, a): others.kept}

    def held():
        return {pair: best._book.current(*pair) for pair in best._book._pairs}

    assert others.kept
    best.refresh()
    assert held() == kept
    cache = shelf.config.track_cache(c)
    if which == "stem never measured":
        (cache / "stems/levels.json").unlink(missing_ok=True)
    path = {"song": Path(shelf.tracks[c].path), "analysis": cache / "analysis.json"}.get(
        which, cache / "stems/drums.flac")  # fmt: skip
    monkeypatch.setattr(best, "_hashes", {})
    monkeypatch.setattr(best, "_book", None)  # or a refresh that failed would leave the right answer in place
    held_open(path)
    best.refresh()
    assert held() == kept  # the locked song is in neither pair
    said = []
    tracks = list(shelf.tracks.values())
    report = plan.run(shelf.config, tracks, [(a, c), (b, a)], workers=1, say=said.append)
    assert report.ready == 1 and len(report.problems) == 1 and c in report.problems[0]


def test_a_refresh_that_fails_keeps_the_last_snapshot(snapshot, monkeypatch):
    pair = snapshot.from_id, snapshot.to_id
    best.refresh()
    before = best._book

    def broken(*_):
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(versions, "bank_version", broken)
        best.refresh()
    assert best._book is before and best.best_recipe(*pair, 0, [])


def test_refreshes_that_wait_together_share_one_build(snapshot, monkeypatch):
    begun, go = threading.Event(), threading.Event()
    real, builds = best.Book.refresh, []

    def slow(self):
        builds.append(1)
        begun.set()
        assert go.wait(20)
        real(self)

    monkeypatch.setattr(best.Book, "refresh", slow)
    asked = best._asked
    crew = [threading.Thread(target=best.refresh) for _ in range(6)]
    crew[0].start()
    assert begun.wait(20)
    for one in crew[1:]:
        one.start()
    while best._asked < asked + 6:
        time.sleep(0.01)
    go.set()
    for one in crew:
        one.join(20)
    # The first can't know what the others changed after it began. One more covers them all.
    assert len(builds) == 2 and best._book.current(snapshot.from_id, snapshot.to_id) == snapshot.kept


def test_a_refresh_does_not_read_the_trials(snapshot, monkeypatch):
    path = store.pair_path(load_config(), snapshot.from_id, snapshot.to_id)
    head, trials = path.read_bytes().split(b"\n")
    assert json.loads(path.read_bytes())["tried"] and b'"failed"' not in head
    path.write_bytes(head + b"\n" + b"x" * len(trials))
    assert [r for _, r in store.kept_recipes(load_config())] == snapshot.kept
    path.write_text(snapshot.model_dump_json(), encoding="utf-8")  # all on one line, as it used to be
    assert [r for _, r in store.kept_recipes(load_config())] == snapshot.kept


def test_each_song_is_hashed_once_a_run_and_again_when_written_to(shelf, world, monkeypatch):
    ids = [one.song.id for one in world.singers]
    pairs = [(a, b) for a in ids for b in ids if a != b]
    monkeypatch.setattr(plan, "moves", lambda: ["last_line"])
    monkeypatch.setattr(plan, "try_move", lambda name, key, *_: nothing(name, key))
    read, real = [], versions.content
    monkeypatch.setattr(versions, "content", lambda path: read.append(path) or real(path))
    for pair in pairs:
        plan_pair(shelf, *pair)
    assert len(read) == len(set(read)) == 3 * 9  # song, analysis, six for the stems, lyrics

    # The same size and date, other contents: the run has to notice before it saves.
    stem = shelf.config.track_cache(ids[0]) / "stems/drums.flac"
    original, stat = stem.read_bytes(), stem.stat()

    def rewritten(name, key, *_):
        stem.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        os.utime(stem, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        return nothing(name, key)

    monkeypatch.setattr(plan, "try_move", rewritten)
    monkeypatch.setattr(plan, "moves", lambda: ["last_line", "filter_fade"])
    read.clear()
    try:
        with pytest.raises(RuntimeError, match="measured again"):
            plan_pair(shelf, *pairs[0])
        assert read == [stem]
    finally:
        stem.write_bytes(original)


def test_the_ready_check_measures_each_song_once(shelf, world, monkeypatch):
    ids = [one.song.id for one in world.singers]
    pairs = [(a, b) for a in ids for b in ids if a != b]
    monkeypatch.setattr(plan, "moves", lambda: [])
    for pair in pairs:
        plan_pair(shelf, *pair)
    seen, real = [], Shelf.measured
    monkeypatch.setattr(Shelf, "measured", lambda self, tid: seen.append(tid) or real(self, tid))
    assert plan.run(shelf.config, list(shelf.tracks.values()), pairs, workers=1).ready == len(pairs)
    assert sorted(seen) == sorted(ids)


def test_report_and_verify_skip_plans_that_are_out_of_date(shelf, world, monkeypatch, capsys):
    import argparse

    from dj.mixplan import cli

    a, b, c = (one.song.id for one in world.singers)
    monkeypatch.setattr(plan, "moves", lambda: ["last_line"])
    monkeypatch.setattr(plan, "try_move", lambda name, key, *_: nothing(name, key))
    for pair in ((a, b), (c, b)):
        plan_pair(shelf, *pair)
    verified, verify = [], cli._verify
    monkeypatch.setattr(cli, "_verify", lambda config, tracks, plans, workers: verified.extend(plans) or 0)
    path = shelf.config.track_cache(c) / "lyrics.json"
    text = path.read_text(encoding="utf-8")
    parser = argparse.ArgumentParser()
    cli.add_arguments(parser)
    try:
        path.write_text(text.replace("synthetic", "SYNTHETIC"), encoding="utf-8")
        assert cli.run(parser.parse_args(["--verify"])) == 0
        assert [(p.from_id, p.to_id) for p in verified] == [(a, b)]
        assert "1 of 2 plans are out of date" in capsys.readouterr().out
        # With the other plan out of date too there is nothing left to verify, which is no success.
        monkeypatch.setattr(cli, "_verify", verify)
        with monkeypatch.context() as patch:
            patch.setattr(plan, "current_plans", lambda *_: [])
            assert cli.run(parser.parse_args(["--verify"])) == 1
        said = capsys.readouterr()
        assert "2 of 2 plans are out of date" in said.out and "Nothing was verified" in said.err
        assert "0 of 0" not in said.out
        cli.run(parser.parse_args(["--report"]))
        said = capsys.readouterr().out
        assert "1 of 2 plans are out of date" in said and "1 pairs planned" in said
    finally:
        path.write_text(text, encoding="utf-8")


def test_changed_effects_leave_the_snapshot(shelf, world, jumper, monkeypatch, tmp_path):
    """The bank's index stays the same, so only looking at the clip itself shows it."""
    from dj.ai.fxbank import store as bank_store
    from dj.ai.fxbank.plan import BANK_VERSION
    from dj.config import Config

    bank = tmp_path / "bank"
    monkeypatch.setattr(Config, "fxbank_dir", property(lambda _: bank))
    rate = 44_100
    noise = np.random.default_rng(1).normal(0, 0.05, (2, 6 * rate)).astype(np.float32)
    noise *= np.linspace(0, 1, noise.shape[1], dtype=np.float32)
    riser = bank / "riser" / "riser-x.wav"
    bank_store.write_wav(riser, noise, rate)
    bank_store.write_json(bank / "index.json", {"version": BANK_VERSION, "clips": [{
        "version": BANK_VERSION, "id": "riser-x", "kind": "riser", "model": "sa3-small-sfx", "prompt": "p",
        "seed": 1, "duration_s": 6.0, "sample_rate": rate, "hit_at_s": 6.0, "pitched": False,
        "camelot": None, "bpm": None, "lufs": -14.0, "path": "riser/riser-x.wav",
    }]})  # fmt: skip
    monkeypatch.setattr(plan, "moves", lambda: ["tempo_jump"])
    monkeypatch.setattr(best, "_book", None)
    config = load_config()
    here = Shelf(config, {t.id: t for t in FolderTracks(config.library).tracks()})
    found, _ = plan_pair(here, jumper.song.id, world.old.song.id)
    assert found.kept and found.kept[0].clips == ["riser-x"], found.tried
    best.refresh()
    assert best._book.current(found.from_id, found.to_id) == found.kept
    before = versions.bank_version(bank)
    bank_store.write_wav(riser, noise * 0.5, rate)
    assert versions.bank_version(bank) == before
    best.refresh()
    assert best._book.current(found.from_id, found.to_id) == []


def test_changed_stem_refuses_replay(made):
    shelf, found = made
    one = next(r for r in found.kept if r.transition == "vocal_handover")

    def changed(tid, name):
        return shelf.stems(tid, name) * 0.5

    with pytest.raises(recipe.DoesNotFit):
        recipe.replay(one, shelf.song(one.from_id), shelf.song(one.to_id), changed)


def test_tempo_jump_without_a_bank_in_a_fresh_worker(world, jumper, monkeypatch):
    pair = jumper.song.id, world.old.song.id
    worker = """
import sys
from dj.config import load_config
from dj.engine.tracks import FolderTracks
from dj.mixplan import plan
config = load_config()
plan.moves = lambda: ["tempo_jump"]
shelf = plan.Shelf(config, {t.id: t for t in FolderTracks(config.library).tracks()})
found, count = plan.plan_pair(shelf, *sys.argv[1:])
assert count == 1 and found.kept, found.tried[0].failed
"""
    subprocess.run([sys.executable, "-c", worker, *pair], check=True, timeout=45)
    config = load_config()
    monkeypatch.setattr(plan, "moves", lambda: ["tempo_jump"])
    assert plan.run(config, FolderTracks(config.library).tracks(), [pair], workers=1).ready == 1
    best.warm()
    chosen = best.best_recipe(*pair, 3, [])
    assert chosen.transition == "tempo_jump" and not chosen.clips and chosen.versions["bank"] == "none"


def test_preview_is_the_plan_that_replay_renders(made):
    shelf, found = made
    for one in found.kept:
        old, new = shelf.song(one.from_id), shelf.song(one.to_id)
        played = recipe.replay(one, old, new, shelf.stems)
        assert recipe.preview(one, old, new) == (played.ctx, played.made.plan)
        with pytest.raises(recipe.DoesNotFit):
            recipe.preview(one, new, old)


def test_the_stamp_changes_with_plans_and_bank_only(shelf, made):
    from dj.files import os_path

    config = shelf.config
    assert best.stamp(config) == ()  # nothing planned: nothing to read
    store.save(config, made[1])
    one = best.stamp(config)
    assert one and best.stamp(config) == one
    path = store.pair_path(config, made[1].from_id, made[1].to_id)
    os.utime(os_path(path), ns=(1, 1))
    assert best.stamp(config) != one


def test_refresh_reads_the_folder_it_is_given(snapshot, tmp_path):
    pair = snapshot.from_id, snapshot.to_id
    best.refresh(replace(load_config(), library=tmp_path))  # an empty folder
    assert best.best_recipe(*pair, 0, []) is None
    best.refresh(load_config())
    assert best.best_recipe(*pair, 0, [])


@pytest.mark.parametrize("trick", [False, True])
def test_the_live_engine_plays_what_was_planned(snapshot, world, monkeypatch, trick):
    """From the pair's file to the timeline, with stems, words and the real dial."""
    from dj.brain import ChaosDial
    from dj.engine import live, planner

    monkeypatch.setattr(live, "PLANNED_PREP_S", 5.0)
    best.warm()
    config = load_config()
    shelf = FolderTracks(config.library)
    engine = live.Engine(config, tracks=shelf, chaos=ChaosDial(), output="null", seed=1)
    engine._art = lambda track: (None, None, False)
    monkeypatch.setattr(engine, "_schedule", lambda *_: None)
    monkeypatch.setattr(engine, "_announce", lambda *_: None)
    ids = {r.id: r for r in snapshot.kept}
    for tid in (snapshot.from_id, snapshot.to_id):
        engine.queue(tid, "end")
    if trick:
        engine.go_crazy()
    engine.play()
    engine._step(engine._stop)
    engine._step(engine._stop)
    blend = engine._next.blend
    one = next(r for r in ids.values() if r.audio_hash == recipe.audio_hash(blend.made))
    assert (one.tier != "clean") == trick and blend.name == one.transition
    assert not engine._unfit and planner.last_trick([blend.name]) == (blend.name if trick else None)
    assert engine._next.planned.in_at_s == pytest.approx(one.settings["mix"]["entry_s"], abs=1e-6)


def test_a_refresh_says_when_something_was_locked(snapshot, monkeypatch):
    """A song, its measurements or a pair's file: left out now, so it has to be tried again."""
    pair = snapshot.from_id, snapshot.to_id
    assert best.refresh() is True
    real, path = versions.content, store.pair_path(load_config(), *pair)

    def locked(file):
        if file.name == "lyrics.json":
            raise PermissionError(13, "in use")
        return real(file)

    with monkeypatch.context() as patch:
        patch.setattr(versions, "content", locked)
        patch.setattr(best, "_hashes", {})
        assert best.refresh() is False and best.best_recipe(*pair, 0, []) is None
    assert best.refresh() is True and best.best_recipe(*pair, 0, [])
    opened = open

    def busy(file, *args, **how):
        if str(file).endswith(path.name):
            raise PermissionError(13, "in use")
        return opened(file, *args, **how)

    with monkeypatch.context() as patch:
        patch.setattr("builtins.open", busy)
        assert best.refresh() is False
    with monkeypatch.context() as patch:
        patch.setattr(best.Book, "refresh", lambda _: 1 / 0)
        assert best.refresh() is False
    # A song that was never measured isn't locked.
    assert best.refresh() is True


def test_a_song_whose_file_is_locked_counts_too(snapshot, monkeypatch):
    from dj.engine import tracks

    real = tracks.track_id

    def locked(path):
        if path.stem == "song 0":
            raise PermissionError(13, "in use")
        return real(path)

    monkeypatch.setattr(tracks, "track_id", locked)
    assert best.refresh() is False
