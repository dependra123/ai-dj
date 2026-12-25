"""lyric_word events, on made-up words."""

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from test_live import IDS, named, rig, wait_for  # noqa: F401  rig is a fixture

from dj.analysis.lyrics import Line, Lyrics, Span, Word
from dj.contracts import LyricResetEvent, LyricWordEvent, Section
from dj.engine import lyric_events as le
from dj.engine.dsp import SR
from dj.engine.mixer import Blend, Mixer, Solo
from dj.engine.output import PLAY
from dj.engine.transitions import Clip, Echo, RenderPlan, Side, TransitionContext

A, B = "000000000000000a", "000000000000000b"


def lyrics(tid, *lines, unknown=()):
    """Each line is [(word, start, end), ...]."""
    words = [Word(text=t, start=a, end=b, confidence=1) for line in lines for t, a, b in line]
    made = [Line(start=x[0][1], end=x[-1][2], last_word=x[-1][1], level=1, words=len(x)) for x in lines]
    return Lyrics(
        version=1,
        track_id=tid,
        model="test",
        duration_s=100,
        words=words,
        unknown=[Span(start=a, end=b) for a, b in unknown],
        lines=made,
        notes=[],
        voice=[],
    )


def analysis(*sections):
    found = [Section(start=a, end=b, label=label) for a, b, label in sections]
    return SimpleNamespace(sections=found)


def song(tid, *lines, **how):
    return le.prepare(lyrics(tid, *lines), analysis(), "Nothing", **how)


def track(tid, seconds=100):
    return SimpleNamespace(id=tid, audio=np.zeros((seconds * SR, 2), np.float32), duration_s=float(seconds))


def every_second(tid, count=40):
    return song(tid, *[[(f"w{i}", i + 0.1, i + 0.6)] for i in range(count)])


def ms_of(frame):
    return 1000 + frame * 1000 / SR


def words_of(events):
    return [e.word for e in events if e.type == "lyric_word"]


def tick(feed, segments, songs, now_s, blends=None, moving=True, clock=ms_of):
    return feed.tick(segments, songs.get, blends or {}, round(now_s * SR), moving, clock)


def test_flags_come_from_the_title_the_hook_sections_and_the_tags():
    hook = [("zumei", 10.0, 10.4), ("Brolt!", 10.5, 10.9), ("vask", 11.0, 11.4)]
    again = [(t, a + 10, b + 10) for t, a, b in hook]
    verse = [("plin", 1.0, 1.4)]
    made = le.prepare(
        lyrics(A, verse, hook, again),
        analysis((0, 9, "verse"), (9, 30, "hook")),
        "Somebody - Zumei Brolt (remix)",
        ["vask"],
    )
    plin, zumei, _, vask, second = made.words[:5]
    assert (plin.hook, plin.title, plin.punch, plin.repeat_index) == (False, False, False, None)
    assert (zumei.hook, zumei.title, zumei.repeat_index) == (True, True, 0)
    assert vask.punch and not zumei.punch
    assert second.repeat_index == 1


def test_no_words_or_unreadable_words_give_nothing():
    assert le.prepare(None, analysis(), "x") is None
    assert le.prepare(lyrics(A), analysis(), "x") is None
    bad = lyrics(A, [("zumei", 1.0, 1.5)], unknown=[(3.0, 30.0)])
    assert le.prepare(bad, analysis(), "x") is None


def test_loading_never_raises_and_never_logs_a_word(monkeypatch, caplog):
    def boom(tid):
        raise ValueError("secretword")

    monkeypatch.setattr(le.lyrics, "voice_map", boom)
    assert le.load(None, SimpleNamespace(id=A, title="x"), analysis()) is None
    assert "secretword" not in caplog.text and "ValueError" in caplog.text


def test_a_line_goes_out_whole_shortly_before_its_first_word_and_only_once():
    line = [("zumei", 8.0, 8.4), ("brolt", 8.5, 8.9)]
    segments = (Solo(track(A), "a", 1000, 0),)
    songs = {A: song(A, line)}
    feed = le.Feed()
    assert tick(feed, segments, songs, 1.0) == []
    sent = tick(feed, segments, songs, 3.1)
    assert words_of(sent) == ["zumei", "brolt"]
    first, second = sent
    assert first.line_id == second.line_id and first.track_id == A
    assert first.start_ms == pytest.approx(ms_of(1000 + 8 * SR))
    assert first.end_ms == pytest.approx(ms_of(1000 + round(8.4 * SR)))
    assert "punch" not in first.model_fields_set and "repeat_index" not in first.model_fields_set
    assert tick(feed, segments, songs, 3.2) == []


def test_a_pause_resets_once_and_the_lines_come_again_on_the_new_clock():
    segments = (Solo(track(A), "a", 0, 0),)
    songs = {A: song(A, [("zumei", 3.0, 3.4), ("brolt", 3.5, 3.9)])}
    feed = le.Feed()
    tick(feed, segments, songs, 1.0)
    paused = tick(feed, segments, songs, 3.2, moving=False)
    assert [e.type for e in paused] == ["lyric_reset"]
    assert tick(feed, segments, songs, 3.2, moving=False) == []
    back = tick(feed, segments, songs, 3.2, clock=lambda f: ms_of(f) + 5000)
    assert words_of(back) == ["zumei", "brolt"]  # the line under way, whole
    assert back[0].start_ms == pytest.approx(ms_of(3 * SR) + 5000)


def test_the_clock_moving_resends():
    segments = (Solo(track(A), "a", 0, 0),)
    songs = {A: song(A, [("zumei", 3.0, 3.4)])}
    feed = le.Feed()
    tick(feed, segments, songs, 1.0)
    assert tick(feed, segments, songs, 1.1, clock=lambda f: ms_of(f) + 10) == []
    moved = tick(feed, segments, songs, 1.2, clock=lambda f: ms_of(f) + 200)
    assert [e.type for e in moved] == ["lyric_reset", "lyric_word"]


def test_a_skip_resets_what_will_not_be_heard():
    old, new = track(A), track(B)
    songs = {A: every_second(A), B: every_second(B)}
    mixer = Mixer()
    solo = Solo(old, "a", 0, 0)
    mixer.segments = (solo,)
    feed = le.Feed()
    assert words_of(tick(feed, mixer.segments, songs, 1.0)) == [f"w{i}" for i in range(1, 6)]
    # The new song takes over at 3 s, from its own 20 s mark.
    mixer.segments = (solo, Solo(new, "b", 3 * SR, 20 * SR))
    sent = tick(feed, mixer.segments, songs, 1.1)
    assert sent[0].type == "lyric_reset"
    by_track = [(e.track_id, e.word) for e in sent[1:]]
    assert by_track[:2] == [(A, "w1"), (A, "w2")]
    assert by_track[2:] == [(B, f"w{i}") for i in range(20, 24)]
    assert sent[3].start_ms == pytest.approx(ms_of(round(3.1 * SR)))


def test_a_mix_that_changes_nothing_already_sent_does_not_reset():
    songs = {A: every_second(A), B: every_second(B)}
    solo = Solo(track(A), "a", 0, 0)
    feed = le.Feed()
    tick(feed, (solo,), songs, 1.0)
    sent = tick(feed, (solo, Solo(track(B), "b", 30 * SR, 0)), songs, 1.1)
    assert [(e.type, e.word) for e in sent] == [("lyric_word", "w6")]


def context():
    def side(tid, cue, bpm):
        return Side(track_id=tid, analysis=None, grid=None, cue_s=cue, cue_beat=0, bpm=bpm)

    return TransitionContext(out=side(A, 10.0, 120), in_=side(B, 20.0, 100), bars=4)


def rendered(clips, tempo, beats, seconds):
    plan = RenderPlan(clips=clips, tempo=tempo, start=0, land=0, peak=0, end=beats, tail_end=beats)
    return SimpleNamespace(plan=plan, audio=np.zeros((round(seconds * SR), 2), np.float32))


def test_word_times_follow_the_tempo_and_the_voice_can_be_the_other_songs():
    # 8 beats at 120 then at 100 bpm: 4 s then 4.8 s. The old song's voice runs over the new song's drums.
    old = song(A, [("zumei", 11.0, 11.4)], [("brolt", 14.5, 14.9)])
    new = song(B, [("vask", 20.6, 21.0)])
    clips = (
        Clip("a", at=0, beats=16, src=0, source="vocals"),
        Clip("b", at=0, beats=16, src=0, source="drums"),
    )
    made = rendered(clips, ((0, 120), (8, 120), (8.001, 100)), 16, 8.8)
    pieces = le.blend_pieces(made, context(), old, new)
    assert [(p.song.track_id, p.word.text) for p in pieces] == [(A, "zumei"), (A, "brolt")]
    zumei, brolt = pieces
    assert zumei.start == pytest.approx(1.0 * SR, abs=2)
    # song beat 9 = plan beat 9, one beat after the change: 4 s + 0.6 s
    assert brolt.start == pytest.approx(4.6 * SR, abs=50)
    assert brolt.end - brolt.start == pytest.approx(0.4 * 1.2 * SR, abs=50)


def test_cut_voices_effects_and_loops():
    old = song(A, [("zumei", 10.0, 10.4), ("brolt", 10.5, 10.9), ("vask", 11.0, 11.4)])
    cut = ((0.0, 1.0), (1.0, 1.0), (1.001, 0.0))  # silent after half a second
    made = rendered((Clip("a", at=0, beats=8, src=0, gain=cut),), ((0, 120),), 8, 4)
    blend = Blend(made, track(A), track(B), "a", 0, "x", "clean")
    heard = le.timeline((blend,), {}.get, {blend: le.blend_pieces(made, context(), old, None)})
    assert [[p.word.text for p in x] for x in heard] == [["zumei"]]

    effect = Clip("a", at=0, beats=8, src=0, fn=lambda x, fx: x)
    drums = Clip("a", at=0, beats=8, src=0, source="drums")
    assert le.blend_pieces(rendered((effect, drums), ((0, 120),), 8, 4), context(), old, None) == []

    # The first two beats twice over, with the second pass thrown into an echo.
    echo = Echo(beats=1, send=((0.0, 1.0),), feedback=((0.0, 0.5),), wet=((0.0, 1.0),))
    loop = (Clip("a", at=0, beats=2, src=0), Clip("a", at=2, beats=2, src=0, echo=echo))
    blend = Blend(rendered(loop, ((0, 120),), 4, 2), track(A), track(B), "a", 10 * SR, "x", "clean")
    pieces = {blend: le.blend_pieces(blend.made, context(), old, None)}
    lines = le.timeline((blend,), {}.get, pieces)
    assert [[(p.word.text, p.echo) for p in x] for x in lines] == [
        [("zumei", False), ("brolt", False)],
        [("zumei", True), ("brolt", True)],
    ]
    assert lines[1][0].start == pytest.approx(11 * SR, abs=2)


def test_a_word_across_two_clips_and_into_the_mix_stays_one_word():
    old = song(A, [("zumei", 9.8, 10.4), ("brolt", 10.8, 11.2)])
    clips = (Clip("a", at=0, beats=2, src=0), Clip("a", at=2, beats=6, src=2))
    made = rendered(clips, ((0, 120),), 8, 4)
    solo = Solo(track(A), "a", 0, 0)
    blend = Blend(made, track(A), track(B), "a", 10 * SR, "x", "clean")
    lines = le.timeline((solo, blend), {A: old}.get, {blend: le.blend_pieces(made, context(), old, None)})
    assert [[p.word.text for p in x] for x in lines] == [["zumei", "brolt"]]
    zumei, brolt = lines[0]
    assert (zumei.start, zumei.end) == pytest.approx((9.8 * SR, 10.4 * SR), abs=2)
    assert (brolt.start, brolt.end) == pytest.approx((10.8 * SR, 11.2 * SR), abs=2)


def test_events_are_valid_contract_events():
    segments = (Solo(track(A), "a", 0, 0),)
    hooked = le.prepare(lyrics(A, [("zumei", 1.0, 1.4)]), analysis((0, 9, "hook")), "x", ["zumei"])
    word = tick(le.Feed(), segments, {A: hooked}, 0.0)[0]
    assert isinstance(word, LyricWordEvent)
    assert (word.hook, word.punch, word.repeat_index) == (True, True, 0)
    assert LyricResetEvent(type="lyric_reset").type == "lyric_reset"


def test_the_engine_sends_both_songs_words_and_reads_them_off_the_callback(rig, monkeypatch):  # noqa: F811
    engine, device, events = rig
    loaded_on = []

    def load(config, track, analysis):
        loaded_on.append(threading.current_thread().name)
        return every_second(track.id, 150)

    mapped_on = set()
    real = le.timeline

    def watched(*args):
        mapped_on.add(threading.current_thread().name)
        return real(*args)

    monkeypatch.setattr(le, "load", load)
    monkeypatch.setattr(le, "timeline", watched)
    # The fast device runs on a clock of its own, which would look like the clock jumping all the time.
    monkeypatch.setattr(engine, "_ms_of", ms_of)
    old, new = IDS[100], IDS[120]
    engine.queue(old, "end")
    engine.queue(new, "end")
    engine.start()
    engine.play()
    wait_for(lambda: named(events, "next_up"))
    out = named(events, "next_up")[0].transition.out_at_s
    device.pull(2)
    wait_for(lambda: named(events, "lyric_word"))
    assert not named(events, "lyric_reset")
    engine.pause()
    wait_for(lambda: named(events, "lyric_reset"))
    seen = len(events)
    engine.play()
    wait_for(lambda: engine.ring.head[PLAY])  # or the device only pulls silence
    device.pull(2)
    wait_for(lambda: any(e.type == "lyric_word" for e in events[seen:]))
    for _ in range(round(out + 16)):
        device.pull(1)
        time.sleep(0.03)  # the events thread has to see each stretch go by
    wait_for(lambda: any(e.track_id == new for e in named(events, "lyric_word")))
    assert {e.track_id for e in named(events, "lyric_word")} == {old, new}
    assert set(loaded_on) == {"dj-control"}  # never the callback, and not the events thread
    assert mapped_on == {"dj-events"}
    assert engine.stats()["underruns"] == 0
