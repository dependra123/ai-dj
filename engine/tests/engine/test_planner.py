import random
from dataclasses import replace

import pytest
from click_songs import click_song

from dj.contracts import PlannedTransition
from dj.engine import planner
from dj.engine.dsp import SR
from dj.engine.transitions import REGISTRY, TransitionContext

NO_STEMS = (frozenset(), frozenset())


def choose(old, new, **changes):
    settings = {
        "entered_s": 0.0, "free_from_s": 0.0, "now_s": 0.0, "plan": None, "skip": False, "last_chance": False,
        "recent": [], "stems": NO_STEMS, "sync_prep_s": 10.0, "wild": lambda ctx, look: None, "seed": 1,
    }  # fmt: skip
    return planner.plan_transition(old, new, **(settings | changes))


def test_moves_rotate_and_never_repeat():
    songs = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    recent = []
    for _ in range(8):
        recent.append(choose(*songs, recent=recent).name)
    assert set(recent) == {"bass_swap", "echo_out", "filter_fade", "last_line"}
    assert all(a != b for a, b in zip(recent, recent[1:], strict=False))


def test_pickup_gets_the_drop_on_4():
    old = click_song(100, 200, tid="b" * 16)
    pickup = click_song(130, 200, first=15.3, vocals=[(15.05, 18.0)])
    assert choose(old, pickup).name == "drop_on_4"


def test_locked_rides_to_the_last_phrase():
    songs = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    free, locked = choose(*songs), choose(*songs, last_chance=True)
    assert locked.ctx.out.cue_s > free.ctx.out.cue_s and "locked" in locked.reason
    assert locked.ctx.out.cue_s > 200 - (16 + 8 + 1) * 2.4


def test_wild_move_from_the_dial_is_used(monkeypatch):
    from dj.engine.transitions.clean import DropOnOne

    class Wild(DropOnOne):
        name, tier = "test_wild", "wild"

    monkeypatch.setitem(REGISTRY, "test_wild", Wild())
    seen = []

    def dial(ctx: TransitionContext, look):
        assert look()["test_wild"].ctx.out.cue_s > 0
        seen.append(planner.energy_trend(ctx))
        return "test_wild", "the dice said so"

    choice = choose(click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16), wild=dial)
    assert choice.name == "test_wild" and "the dice said so" in choice.reason and seen == ["flat"]


def test_no_room_gives_a_reason_instead_of_a_choice():
    answer = choose(click_song(100, 30, tid="a" * 16), click_song(98, 200, tid="b" * 16), now_s=25.0)
    assert isinstance(answer, str) and "no phrase start" in answer


def test_own_pick_avoids_what_was_just_played(tmp_path, monkeypatch):
    songs = {f"{i}" * 16: click_song(90 + i, 60, tid=f"{i}" * 16) for i in range(6)}
    monkeypatch.setattr(planner, "cached_analysis", lambda config, tid: songs[tid].analysis)

    class Shelf:
        def tracks(self):
            return [song.track for song in songs.values()]

    played = ["0" * 16, "1" * 16, "2" * 16]
    track, why = planner.pick_song(Shelf(), None, songs["2" * 16], played, {"3" * 16}, random.Random(1))
    assert track.id in ("4" * 16, "5" * 16) and "tempo" in why


def test_lock_beats_a_plans_exit_but_keeps_the_rest_of_it():
    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    plan = PlannedTransition(
        from_id=old.id, to_id=new.id, transition="filter_fade", out_at_s=57, in_at_s=20, bars=4,
        stretch_ratio=1, tier="clean", reason="brain",
    )  # fmt: skip
    free, locked = choose(old, new, plan=plan), choose(old, new, plan=plan, last_chance=True)
    assert abs(free.ctx.out.cue_s - 57) < 10 and locked.ctx.out.cue_s > 170
    assert (locked.name, locked.ctx.bars, locked.ctx.in_.cue_s) == ("filter_fade", 4, free.ctx.in_.cue_s)


@pytest.mark.parametrize("move", ["bass_swap", "filter_fade"])
@pytest.mark.parametrize("line", [(62.0, 66.0), (70.0, 90.0), (56.0, 60.0)])
def test_trusted_lines_never_run_under_a_blend_or_fade(move, line):
    """The planned phrase is 58.1 to 77.3 s. The line starts inside it, runs out of it, or runs into it."""
    new = click_song(98, 200, tid="b" * 16)
    plan = PlannedTransition(
        from_id="a" * 16, to_id=new.id, transition=move, out_at_s=58.1, in_at_s=0.5, bars=8,
        stretch_ratio=1, tier="clean", reason="brain",
    )  # fmt: skip
    for confidence in (1.0, 0.3):
        old = click_song(100, 200, tid="a" * 16, vocals=[line], confidence=confidence)
        choice = choose(old, new, plan=plan)
        made = REGISTRY[choice.name].render(choice.ctx)
        start = choice.ctx.out.cue_s
        end = start + made.clips[0].gain[-1][0] * 0.6  # dry voice stops before the echo
        assert choice.name == move
        assert line[1] <= start or line[0] >= end - 0.01


def test_singing_all_the_way_gets_a_cut_in_a_gap_instead_of_a_fade():
    gaps = [(0.5 + 19.2 * i + 0.3, 0.5 + 19.2 * (i + 1) - 0.3) for i in range(10)]
    old = click_song(100, 200, tid="a" * 16, vocals=gaps)
    names = {
        choose(old, click_song(98, 200, tid="b" * 16), recent=recent).name
        for recent in ([], ["echo_out"], ["echo_out", "drop_on_1"], ["drop_on_1", "echo_out"])
    }
    assert names <= {"echo_out", "drop_on_1", "last_line"}


def test_a_broken_move_is_left_out_for_that_pair_only():
    a, b, c = (click_song(100 - i, 200, tid=t * 16) for i, t in enumerate("abc"))
    broken = {("bass_swap", a.id, b.id)}
    assert choose(a, b, broken=broken).name != "bass_swap"
    assert choose(a, c, broken=broken).name == "bass_swap"


def test_each_move_is_tried_once():
    old = click_song(100, 30, tid="a" * 16)
    answer = choose(old, click_song(98, 200, tid="b" * 16), now_s=25.0)
    assert answer.count("no bass_swap") == 1


@pytest.mark.parametrize("skip", [True, False])
def test_drop_on_one_is_last_even_if_planned(skip):
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    plan = PlannedTransition(
        from_id=a.id, to_id=b.id, transition="drop_on_1", out_at_s=58, in_at_s=0.5,
        bars=1, stretch_ratio=1, tier="clean", reason="brain",
    )
    args = dict(plan=plan, skip=skip, recent=["echo_out"])
    if not skip:  # a skip takes whatever leaves soonest
        assert choose(a, b, **args).name in {"echo_out", "filter_fade"}
        assert choose(a, b, broken={("echo_out", a.id, b.id)}, **args).name == "filter_fade"
    broken = {(n, a.id, b.id) for n in REGISTRY if n != "drop_on_1"}
    assert choose(a, b, broken=broken, **args).name == "drop_on_1"


def test_only_the_context_that_fits_can_win(monkeypatch):
    from dj.engine.transitions.clean import DropOnOne

    class Wild(DropOnOne):
        tier, min_bars = "wild", 4

        def fit(self, ctx):
            return float(ctx.bars == 4 and ctx.out.cue_s > 90)

    monkeypatch.setitem(REGISTRY, "trial", Wild())
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    choice = choose(a, b, wild=lambda *_: ("trial", "asked"))
    assert choice.name == "trial" and planner.fit(choice.name, choice.ctx) == 1
    monkeypatch.setattr(Wild, "fit", lambda self, ctx: 0)
    assert choose(a, b, wild=lambda *_: ("trial", "asked")).name == "echo_out"


def test_unsynced_wild_has_time_to_render(monkeypatch):
    from dj.engine.transitions.clean import DropOnOne

    class Wild(DropOnOne):
        tier = "wild"

    monkeypatch.setitem(REGISTRY, "trial", Wild())
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    choice = choose(a, b, now_s=68, wild=lambda *_: ("trial", "asked"))
    assert choice.name == "trial" and choice.ctx.out.cue_s >= 88


def test_echo_waits_for_a_measured_breath(monkeypatch):
    from dj.analysis.lyrics import RATE, Lyrics

    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    voice = [100] * (200 * RATE)
    voice[79 * RATE : 80 * RATE] = [0] * RATE
    words = Lyrics.model_construct(voice=voice, words=[])
    monkeypatch.setattr(planner.lyrics, "load", lambda tid: words if tid == a.id else None)
    choice = choose(a, b)
    assert choice.name == "echo_out" and not words.safe(choice.ctx.out.cue_s)
    plan = REGISTRY[choice.name].render(choice.ctx)
    stop = plan.clips[0].gain[-1][0]
    assert words.safe(choice.ctx.out.cue_s + stop * 0.6)
    assert stop < plan.land and plan.land % 4 == 0


@pytest.mark.parametrize("duration", [40, 158])
def test_late_safe_phrase_leaves_room(duration):
    a, b = click_song(100, 150), click_song(130, duration, tid="b" * 16)
    plan = PlannedTransition(
        from_id=a.id, to_id=b.id, transition="echo_out", out_at_s=70, in_at_s=duration - 0.05,
        bars=1, stretch_ratio=1, tier="clean", reason="late",
    )
    entry = choose(a, b, plan=plan).ctx.in_.cue_s
    assert duration - entry >= min(60, duration * 0.75)


def test_missing_words_use_stems_then_padded_spans_then_zero(monkeypatch):
    from dj.analysis import stems

    b = click_song(98, 150, tid="b" * 16, confidence=0)
    levels = [0] * 3000
    levels[8:2500] = [100] * 2492
    monkeypatch.setattr(stems, "stem_levels", lambda tid: {"vocals": levels} if tid == b.id else {})
    a = click_song(100, 150, vocals=[(3, 15)])
    assert choose(a, b).ctx.in_.cue_s == b.analysis.downbeats[0]
    monkeypatch.setattr(stems, "stem_levels", lambda tid: {})
    assert choose(a, b).ctx.in_.cue_s == b.analysis.downbeats[0]
    b = click_song(98, 150, tid=b.id, confidence=0.3, vocals=[(0.58, 130)])
    assert choose(a, b).ctx.in_.cue_s == b.analysis.downbeats[0]


def test_no_double_voice_without_incoming_lyrics(monkeypatch):
    from dj.analysis import stems
    from dj.analysis.lyrics import Lyrics

    a, b = click_song(100, 150), click_song(98, 150, tid="b" * 16)
    voice = [100] * 7500
    for phrase in a.analysis.downbeats[::8]:
        at = round((phrase + 19.2) * 50)
        voice[at-10:at+10] = [0] * 20
    words = Lyrics.model_construct(voice=voice, words=[])
    monkeypatch.setattr(planner.lyrics, "load", lambda tid: words if tid == a.id else None)
    monkeypatch.setattr(stems, "stem_levels", lambda _: {"vocals": [0] * 20 + [100] * 2980})
    assert choose(a, b).name != "bass_swap"


def test_last_resort_takes_any_bar_and_waits_for_a_breath(monkeypatch):
    from dj.analysis.lyrics import Lyrics

    a, b = click_song(100, 150), click_song(130, 150, tid="b" * 16)
    voice = [100] * 7500
    voice[3000:3020] = [0] * 20  # the only breath, 60 s in and nowhere near a phrase
    words = Lyrics.model_construct(voice=voice, words=[])
    monkeypatch.setattr(planner.lyrics, "load", lambda tid: words if tid == a.id else None)
    broken = {(name, a.id, b.id) for name in REGISTRY if name != "last_line"}
    choice = choose(a, b, broken=broken)
    assert choice.name == "last_line"
    assert choice.ctx.out.cue_s + choice.ctx.exit_beat * 0.6 == pytest.approx(60, abs=0.05)
    spot = "last_line", round(choice.ctx.out.cue_s, 2), round(choice.ctx.in_.cue_s, 2)
    again = choose(a, b, broken=broken, spent={spot})
    assert (again.ctx.out.cue_s, again.ctx.in_.cue_s) != (choice.ctx.out.cue_s, choice.ctx.in_.cue_s)
    assert again.ctx.out.cue_s + again.ctx.exit_beat * 0.6 == pytest.approx(60, abs=0.05)


@pytest.mark.parametrize(("bars", "fits"), [(8, True), (48, False)])
def test_a_long_move_may_not_run_past_the_new_song(monkeypatch, bars, fits):
    """A move can play the new song for many bars before it lets go. The whole of it has to be there."""
    from dataclasses import replace

    from dj.engine.transitions.clean import DropOnOne

    class Long(DropOnOne):
        name, tier = "trial", "wild"

        def settings(self, ctx):
            return {}

        def render(self, ctx):
            plan = super().render(ctx)
            last = replace(plan.clips[-1], beats=bars * 4.0)
            end = last.at + last.beats
            return replace(plan, clips=(*plan.clips[:-1], last), end=end, tail_end=end)

    monkeypatch.setitem(REGISTRY, "trial", Long())
    a, b = click_song(100, 200), click_song(130, 100, tid="b" * 16)
    assert (choose(a, b, wild=lambda *_: ("trial", "asked")).name == "trial") == fits


def test_a_skip_takes_the_soonest_change_of_all_moves():
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    soon = choose(a, b, skip=True, now_s=23.0)
    assert soon.name == "last_line" and planner.lands_at(soon) < 33  # the next phrase is at 38.9 s
    alone = [
        choose(a, b, skip=True, now_s=23.0, broken={(n, a.id, b.id) for n in REGISTRY if n != name})
        for name in ("echo_out", "filter_fade", "drop_on_1", "last_line")
    ]
    assert planner.lands_at(soon) == min(planner.lands_at(choice) for choice in alone)


def test_tricks_are_offered_when_only_the_last_resort_is_left(monkeypatch):
    from dj.engine.transitions.clean import DropOnOne

    class Wild(DropOnOne):
        name, tier = "trial", "wild"

    monkeypatch.setitem(REGISTRY, "trial", Wild())
    a, b = click_song(100, 200), click_song(130, 200, tid="b" * 16)
    broken = {(n, a.id, b.id) for n in REGISTRY if n not in ("trial", "last_line")}
    assert choose(a, b, broken=broken).name == "last_line"
    assert choose(a, b, broken=broken, wild=lambda *_: ("trial", "asked")).name == "trial"


def quiet_intro(until=40.0):
    """Opens 20 dB down, like the slow slide into Mood Swings."""
    song = click_song(130, 200, tid="b" * 16, tone=300.0)
    song.audio[: round(until * SR)] *= 0.1
    return song


@pytest.mark.parametrize("name", ["echo_out", "filter_fade", "drop_on_1", "last_line"])
def test_a_quiet_opening_gives_way_to_a_fuller_one(name):
    old = click_song(100, 200, tone=200.0)
    others = {(n, old.id, "b" * 16) for n in REGISTRY if n != name}
    assert choose(old, quiet_intro(), broken=others).ctx.in_.cue_s >= 39.9
    assert choose(old, quiet_intro(0), broken=others).ctx.in_.cue_s < 1
    old.audio[:] *= 0.1  # nothing sinks, but a fuller start is still the better one
    assert choose(old, quiet_intro(), broken=others).ctx.in_.cue_s >= 39.9


SPLIT = (frozenset(("drums", "bass", "vocals", "other")),) * 2


def sung(tid, lines, seconds=200.0):
    """A voice at full level inside the lines, silent between them."""
    from dj.analysis import lyrics

    voice = [0] * round(seconds * lyrics.RATE)
    for start, end in lines:
        first, last = round(start * lyrics.RATE), round(end * lyrics.RATE)
        voice[first:last] = [100] * (last - first)
    return lyrics.Lyrics(
        version=1, track_id=tid, model="test", duration_s=seconds, words=[], unknown=[], lines=[], notes=[],
        voice=voice,
    )  # fmt: skip


def every_phrase_cut(monkeypatch, drums=lambda s: 90, late_s=3.0):
    """A new song whose lines all run over the phrase starts and end late_s after them."""
    from dj.analysis import stems

    bar = 4 * 60 / 98
    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    lines = [(0.0, 0.5 + late_s)]
    for i in range(1, 10):
        at = 0.5 + i * 8 * bar
        lines += [(lines[-1][1] + 0.5, at - 3), (at - 2.5, at + late_s)]
    words = {new.id: sung(new.id, lines), old.id: None}
    monkeypatch.setattr(planner.lyrics, "voice_map", lambda tid: words[tid])
    rate = stems.LEVEL_RATE
    levels = {"drums": [drums(i / rate) for i in range(200 * rate)], "bass": [90] * 200 * rate,
              "other": [90] * 200 * rate, "vocals": [90] * 200 * rate}  # fmt: skip
    monkeypatch.setattr(stems, "stem_levels", lambda tid: levels)
    return old, new, words[new.id], bar


CUTS = ("echo_out", "filter_fade", "drop_on_1", "last_line")


@pytest.mark.parametrize("name", CUTS)
def test_a_line_over_the_phrase_start_is_muted_until_the_next_line(monkeypatch, name):
    """The entry stays on the phrase. The voice comes in where a line begins, never inside a word."""
    old, new, words, bar = every_phrase_cut(monkeypatch)
    others = {(n, old.id, new.id) for n in REGISTRY if n != name}
    plan = PlannedTransition(
        from_id=old.id, to_id=new.id, transition=name, out_at_s=77, in_at_s=0.5 + 8 * bar, bars=8,
        stretch_ratio=1, tier="clean", reason="brain",
    )  # fmt: skip
    choice = choose(old, new, broken=others, plan=plan, stems=SPLIT)
    ctx, made = choice.ctx, REGISTRY[choice.name].render(choice.ctx)
    assert choice.name == name and "its voice waits" in choice.reason
    phrase = (ctx.in_.cue_s - 0.5) / (8 * bar)
    assert phrase == pytest.approx(round(phrase), abs=1e-3)
    assert 0 < ctx.voice_beat <= 32
    heard = [c for c in made.clips if c.deck == "b" and c.source in ("mix", "vocals") and not c.fn]
    enters = ctx.in_.cue_s + heard[0].src * 60 / 98
    assert words.finished(enters) and not words.quiet(enters + 0.12, 0.02)  # right before the voice
    start = heard[0].at
    for stem in ("drums", "bass", "other"):  # and the music is whole until then
        bed = next(c for c in made.clips if c.deck == "b" and c.source == stem and not c.fn)
        assert bed.at == pytest.approx(made.land) and bed.at + bed.beats == pytest.approx(start)


def test_no_muted_entry_without_a_full_beat_or_stems_or_a_line_within_8_bars(monkeypatch):
    def muted(old, new, stems=SPLIT):
        others = {(n, old.id, new.id) for n in REGISTRY if n != "echo_out"}
        plan = PlannedTransition(
            from_id=old.id, to_id=new.id, transition="echo_out", out_at_s=77, in_at_s=0.5 + 8 * bar, bars=1,
            stretch_ratio=1, tier="clean", reason="brain",
        )  # fmt: skip
        choice = choose(old, new, stems=stems, broken=others, plan=plan)
        return isinstance(choice, str) or choice.ctx.voice_beat > 0

    old, new, _, bar = every_phrase_cut(monkeypatch)
    assert muted(old, new) and not muted(old, new, NO_STEMS)
    # A thin beat needs the old drums over it, and they only go on for four bars.
    thin = every_phrase_cut(monkeypatch, drums=lambda s: 5)[:2]
    assert muted(*thin) and not muted(*thin, (frozenset(), SPLIT[1]))
    assert not muted(*every_phrase_cut(monkeypatch, drums=lambda s: 5, late_s=12.0)[:2])
    assert muted(*every_phrase_cut(monkeypatch, late_s=12.0)[:2])
    old, new, *_ = every_phrase_cut(monkeypatch)
    long = sung(new.id, [(0.0, 190.0)])
    monkeypatch.setattr(planner.lyrics, "voice_map", lambda tid: long if tid == new.id else None)
    assert not muted(old, new)


def test_a_bar_inside_a_phrase_is_only_for_the_last_resort(monkeypatch):
    old, new, words, bar = every_phrase_cut(monkeypatch, drums=lambda s: 90)
    others = {(n, old.id, new.id) for n in REGISTRY if n != "last_line"}

    def off(choice):
        phrases = (choice.ctx.in_.cue_s - 0.5) / (8 * bar)
        return choice.ctx.in_.cue_s > 0 and abs(phrases - round(phrases)) > 0.01

    assert not off(choose(old, new, broken=others, stems=SPLIT))
    # A break after the third bar, with room to come in.
    lines = [(0.0, 0.5 + 3 * bar - 0.4), (0.5 + 3 * bar + 0.1, 199.0)]
    late = sung(new.id, lines)
    monkeypatch.setattr(planner.lyrics, "voice_map", lambda tid: late if tid == new.id else None)
    choice = choose(old, new, broken=others, stems=SPLIT, any_bar=True)
    assert off(choice) and "a bar inside a phrase" in choice.reason


def test_no_clean_move_more_than_twice_in_six_changes():
    songs = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    others = {(n, songs[0].id, songs[1].id) for n in ("bass_swap", "drop_on_4")}
    recent = []
    for _ in range(14):
        recent.append(choose(*songs, recent=recent, broken=others).name)
    assert max(recent[i : i + 6].count(n) for i in range(9) for n in recent) == 2
    # With nothing else left it may still play.
    only = {(n, songs[0].id, songs[1].id) for n in REGISTRY if n != "echo_out"}
    assert choose(*songs, recent=["echo_out"] * 3, broken=only).name == "echo_out"


def test_a_change_does_not_leave_just_before_the_hook(monkeypatch):
    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    names = {(n, old.id, new.id) for n in REGISTRY if n != "drop_on_1"}
    free = choose(old, new, broken=names).ctx.out.cue_s
    monkeypatch.setattr(planner.points, "hook_starts", lambda _: [free])
    assert abs(choose(old, new, broken=names).ctx.out.cue_s - free) > 5


def test_title_lines_start_where_their_line_does():
    from dj.analysis.lyrics import Word
    from dj.engine.points import title_lines

    words = sung("a" * 16, [(1.0, 3.0), (3.5, 5.0)])
    said = [("Well", 1.0), ("now", 2.0), ("Red", 3.5), ("shoes,", 4.2)]
    words.words.extend(Word(text=t, start=s, end=s + 0.6, confidence=1) for t, s in said)
    assert title_lines(words, "03 - Red Shoes (feat. Someone)") == [pytest.approx(3.5, abs=0.05)]
    assert title_lines(words, "Blue") == [] and title_lines(None, "Red Shoes") == []


@pytest.mark.parametrize("stems", [NO_STEMS, SPLIT])
@pytest.mark.parametrize("name", CUTS)
def test_a_song_never_enters_at_its_start_when_that_is_not_a_bar_line(monkeypatch, name, stems):
    """Heartless: no phrase start on a breath, so it came in at 0.0 s, 1.4 beats off the bar."""
    from dj.analysis import stems as store

    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, first=0.86, tid="b" * 16)
    long = sung(new.id, [(0.2, 199.0)])
    monkeypatch.setattr(planner.lyrics, "voice_map", lambda tid: long if tid == new.id else None)
    monkeypatch.setattr(store, "stem_levels", lambda tid: {n: [90] * 9000 for n in store.NAMES})
    others = {(n, old.id, new.id) for n in REGISTRY if n != name}
    plan = PlannedTransition(
        from_id=old.id, to_id=new.id, transition=name, out_at_s=77, in_at_s=0.0, bars=8, stretch_ratio=1,
        tier="clean", reason="brain",
    )  # fmt: skip
    for brain in (plan, None):
        entry = choose(old, new, broken=others, plan=brain, stems=stems).ctx.in_.cue_s
        assert min(abs(entry - p) for p in planner.points.phrase_starts(new.analysis)) < 1e-6


def test_a_song_whose_first_bar_is_at_its_start_may_enter_there():
    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, first=0.0, tid="b" * 16)
    others = {(n, old.id, new.id) for n in REGISTRY if n != "echo_out"}
    assert choose(old, new, broken=others).ctx.in_.cue_s == 0


def test_no_pickup_drop_into_a_thin_opening():
    """Hello into The Box: right on the pickup, and 10 dB quieter for the next bars."""
    old = click_song(100, 200, tid="a" * 16, tone=200.0)
    pickup = click_song(130, 200, first=15.3, vocals=[(15.05, 18.0)], tone=300.0, tid="b" * 16)
    assert choose(old, pickup).name == "drop_on_4"
    pickup.audio[: round(25 * SR)] *= 0.4
    assert choose(old, pickup).name != "drop_on_4"


@pytest.mark.parametrize("thin", [False, True])
def test_old_drums_play_until_the_voice_when_the_new_beat_is_thin(monkeypatch, thin):
    old, new, _, bar = every_phrase_cut(monkeypatch, drums=lambda s: 5 if thin and s > 1 else 90, late_s=6.0)
    others = {(n, old.id, new.id) for n in REGISTRY if n != "echo_out"}
    plan = PlannedTransition(
        from_id=old.id, to_id=new.id, transition="echo_out", out_at_s=77, in_at_s=0.5 + 8 * bar, bars=1,
        stretch_ratio=1, tier="clean", reason="brain",
    )  # fmt: skip
    ctx = choose(old, new, stems=SPLIT, broken=others, plan=plan).ctx
    made = REGISTRY["echo_out"].render(ctx)
    voice = made.land + ctx.voice_beat
    assert ctx.voice_beat > 4
    until = max(c.at + c.beats for c in made.clips if c.deck == "a" and c.source == "drums")
    assert until >= voice if thin else until == made.land + 4


def test_a_fade_leaves_before_the_old_song_sinks(monkeypatch):
    """Rack City: its own breakdown sat in the last two bars of the filter."""
    old, new = click_song(120, 200, tid="a" * 16, tone=200.0), click_song(118, 200, tid="b" * 16, tone=300.0)
    others = {(n, old.id, new.id) for n in REGISTRY if n != "filter_fade"}
    first = choose(old, new, broken=others).ctx.out.cue_s
    old.audio[round(first * SR) : round((first + 4) * SR)] *= 0.3
    assert choose(old, new, broken=others).ctx.out.cue_s != first


def test_the_wait_for_the_voice_is_counted_in_the_measured_tempo(monkeypatch):
    """Dark Thoughts: the song's average tempo is a bit off here, and the voice came on in the next word."""
    old, new, _, _ = every_phrase_cut(monkeypatch, drums=lambda s: 90, late_s=6.0)
    others = {(n, old.id, new.id) for n in REGISTRY if n != "echo_out"}
    before = choose(old, new, stems=SPLIT, broken=others).ctx
    waits = before.voice_beat * 60 / before.in_.bpm
    assert waits > 0
    new = replace(new, analysis=new.analysis.model_copy(update={"bpm": new.analysis.bpm * 1.01}))
    after = choose(old, new, stems=SPLIT, broken=others).ctx
    assert after.in_.cue_s == before.in_.cue_s
    assert after.voice_beat * 60 / after.in_.bpm == pytest.approx(waits, abs=0.002)


def test_echo_prefers_a_level_exit_but_not_one_past_the_play_limit():
    old = click_song(100, 200, tone=200)
    new = click_song(130, 200, tid="b" * 16)
    old.analysis.phrases[:] = [32, 40, 56]  # 77.3, 96.5, 134.9 seconds
    # The song breaks down between the cue and the drop, one bar later.
    old.audio[round(77.3 * SR) : round(79.7 * SR)] *= 0.3
    assert choose(old, new).ctx.out.cue_s == pytest.approx(96.5)
    spent = {("echo_out", 96.5, planner.ANY_WAY)}
    assert choose(old, new, spent=spent).name == "filter_fade"
    spent |= {("filter_fade", 96.5, planner.ANY_WAY), ("last_line", 96.5, planner.ANY_WAY)}
    assert choose(old, new, spent=spent).ctx.out.cue_s == pytest.approx(77.3)
    assert choose(old, new, spent=spent, entered_s=35).ctx.out.cue_s == pytest.approx(134.9)


def test_an_overdue_echo_takes_the_first_breath_even_before_a_hook(monkeypatch):
    old = click_song(100, 200)
    new = click_song(130, 200, tid="b" * 16)
    old.analysis.phrases[:] = [56, 64]
    monkeypatch.setattr(planner.points, "hook_starts", lambda _: [135])
    assert choose(old, new).ctx.out.cue_s == pytest.approx(134.9)


def test_a_fault_in_the_old_song_rules_out_every_way_in_from_there():
    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    others = {(n, old.id, new.id) for n in REGISTRY if n != "echo_out"}
    first = choose(old, new, broken=others).ctx
    out_s, in_s = round(first.out.cue_s, 2), round(first.in_.cue_s, 2)
    again = choose(old, new, broken=others, spent={("echo_out", out_s, in_s)}).ctx
    assert (round(again.out.cue_s, 2), round(again.in_.cue_s, 2)) != (out_s, in_s)
    moved = choose(old, new, broken=others, spent={("echo_out", out_s, planner.ANY_WAY)}).ctx
    assert round(moved.out.cue_s, 2) != out_s


def test_the_pair_decides_between_moves_that_fit_equally_well():
    """Without a history every pair took the first move on the list: 939 of 992 were echo_out."""
    names = []
    for i in range(16):
        old, new = click_song(100, 160, tid=f"{i:016x}"), click_song(130, 160, tid=f"{i + 99:016x}")
        names.append(choose(old, new).name)
        assert choose(old, new).name == names[-1]
    assert max(names.count(name) for name in set(names)) <= 12 and len(set(names)) >= 2


def test_a_song_may_not_stay_past_the_limit_when_an_exit_before_it_fits():
    old, new = click_song(100, 260, tid="a" * 16), click_song(130, 200, tid="b" * 16)
    old.analysis.phrases[:] = [44, 64, 80]  # 106.1, 154.1 and 192.5 s
    assert choose(old, new, entered_s=10.0).ctx.out.cue_s == pytest.approx(106.1)
    assert planner.points.MAX_PLAY_S <= 100
    move = type("Late", (), {"name": "late", "tier": "spicy", "min_bars": 4, "finishes_voice": True})()
    seen = []

    def fits(ctx):
        seen.append(ctx.out.cue_s)
        return 0.9 if ctx.out.cue_s > 150 else 0.0

    move.fit, move.render = fits, lambda ctx: REGISTRY["echo_out"].render(ctx)
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(REGISTRY, "late", move)
        pick = lambda ctx, look: ("late", "x") if "late" in look() else None  # noqa: E731
        choice = choose(old, new, entered_s=10.0, wild=pick)
    assert max(seen) > 150 and choice.name != "late"  # it only fits a minute too late


def test_an_entry_skips_a_long_intro_without_words(monkeypatch):
    """Yeah!: 28 s of beat before the first verse."""
    from dj.analysis.lyrics import Word

    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    bar = 4 * 60 / 98
    verse = 0.5 + 16 * bar
    words = sung(new.id, [(verse, verse + 60)])
    times = [verse + i / 2 for i in range(120)]
    words.words.extend(Word(text="word", start=t, end=t + 0.3, confidence=1) for t in times)
    shout = [Word(text="Hey", start=0.6, end=0.9, confidence=1)]
    words.words[:0] = shout
    monkeypatch.setattr(planner.lyrics, "voice_map", lambda tid: words if tid == new.id else None)
    others = {(n, old.id, new.id) for n in REGISTRY if n != "echo_out"}
    entry = choose(old, new, broken=others).ctx.in_.cue_s
    assert 0 <= verse - entry <= 8 * bar + 0.1


@pytest.mark.parametrize("brain", [False, True])
@pytest.mark.parametrize("name", ["echo_out", "filter_fade", "last_line", "drop_on_1"])
def test_a_measured_line_end_comes_before_a_weak_one(monkeypatch, name, brain):
    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    starts = planner.points.phrase_starts(old.analysis)
    lines = [(a + 0.7, b) for a, b in zip([0.0, *starts], [*starts, 200.0], strict=True) if b - a > 1]
    words = sung(old.id, lines)  # a rest at every phrase start
    monkeypatch.setattr(planner.lyrics, "voice_map", lambda tid: words if tid == old.id else None)
    names = {(n, old.id, new.id) for n in REGISTRY if n != name}
    plan = None
    if brain:
        plan = PlannedTransition(
            from_id=old.id, to_id=new.id, transition=name, out_at_s=77, in_at_s=0.5, bars=1, stretch_ratio=1,
            tier="clean", reason="brain",
        )  # fmt: skip

    def leaves(weak, **more):
        monkeypatch.setattr(planner.lines, "weak_at", lambda _, at, slack=0.05: weak(at))
        choice = choose(old, new, broken=names, plan=plan, stems=SPLIT, **more)
        assert choice.name == name
        return max(planner.voice_stops(choice)), choice.reason

    free, reason = leaves(lambda at: False)
    assert "weak" not in reason
    sure, reason = leaves(lambda at: abs(at - free) < 5)
    assert 15 < abs(sure - free) < 40 and "weak" not in reason
    # Nothing measured before the limit or near the plan: the weak one beats a song that stays on.
    late, reason = leaves(lambda at: at < 125)
    assert late < 110 and f"on a weak line end at {late:.1f}s" in reason


def test_a_trick_that_was_the_last_one_is_not_played_from_a_plan(monkeypatch):
    old, new = click_song(100, 200, tid="a" * 16), click_song(98, 200, tid="b" * 16)
    trick = type("Trick", (type(REGISTRY["drop_on_1"]),), {"name": "t", "tier": "spicy", "min_bars": 1})()
    monkeypatch.setitem(REGISTRY, "t", trick)
    plan = PlannedTransition(
        from_id=old.id, to_id=new.id, transition="t", out_at_s=77, in_at_s=0.5, bars=1, stretch_ratio=1,
        tier="wild", reason="brain",
    )  # fmt: skip
    assert choose(old, new, plan=plan, recent=["echo_out"]).name == "t"
    choice = choose(old, new, plan=plan, recent=["t", "echo_out"])
    assert choice.name != "t" and "last trick" in choice.reason
