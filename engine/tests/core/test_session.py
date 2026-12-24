"""The session: scanning by itself, planning after every song, and phone requests by votes."""

import json
import os
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import pytest

from dj.brain import Library
from dj.config import load_config
from dj.contracts import (
    ErrorEvent,
    NextUpEvent,
    NowPlayingEvent,
    PlannedTransition,
)
from dj.engine import Engine
from dj.server.book import RequestDesk
from dj.session import Session, signature


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / "test.env"))
    monkeypatch.setenv("DJ_LIBRARY", str(tmp_path / "music"))
    (tmp_path / "music").mkdir()


def write_song(folder, name, seconds=1):
    with wave.open(str(folder / f"{name}.wav"), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(1000)
        file.writeframes((name * 300).encode()[:400] + bytes(int(seconds * 2000)))


class QuietEngine(Engine):
    """The real queue and state, with no threads and no sound. Remembers the plans."""

    def __init__(self):
        super().__init__(load_config(), output="null")
        self.plans, self.notes = [], []

    def plan(self, transition):
        self.plans.append(transition)

    def note(self, kind, reason):
        self.notes.append(reason)


class Worker:
    def __init__(self):
        self.done, self.stopped = None, False

    def poll(self):
        return self.done

    def terminate(self):
        self.stopped = True


def wait_for(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.01)
    raise AssertionError("timed out")


@pytest.fixture
def session(tmp_path):
    for n in range(1, 6):
        write_song(tmp_path / "music", f"Artist {n} - Song {n}")
    workers = []

    def prepare(folder):
        workers.append(Worker())
        return workers[-1]

    made = Session(engine=QuietEngine(), prepare=prepare, poll_s=0.03, seed=1)
    made.workers = workers
    made.start()
    wait_for(lambda: made.library.count() == 5 and made.engine.plans and workers)
    yield made
    made.stop()


def playing(track):
    colors = [
        {"hex": "#000000", "oklab": [0, 0, 0], "weight": 0.2, "role": role}
        for role in ("core", "edge", "glow", "accent", "shadow")
    ]
    return NowPlayingEvent.model_validate(
        {
            "type": "now_playing", "deck": "a", "track": track.model_dump(), "cover_url": None,
            "analysis_summary": {
                "bpm": 90, "camelot": "5A", "key_name": "C minor", "energy": 0.5,
                "duration_s": 180, "bars": 60,
            },
            "palette": {"track_id": track.id, "version": 1, "is_monochrome": False, "colors": colors},
            "vibe": {k: 0 for k in ("brightness", "saturation", "warmth", "contrast", "texture")},
        }
    )  # fmt: skip


def plays(session):
    from dj.brain.db import connect

    with connect(session.library.db_path) as db:
        return [dict(row) for row in db.execute("SELECT * FROM plays ORDER BY id")]


def test_scans_at_the_start_and_plans_an_opener(session):
    opener = session.engine.plans[-1]
    assert opener.from_id == opener.to_id
    assert len(session.workers) == 1  # one pass measures all five
    session.workers[0].done = 0
    time.sleep(0.2)
    assert len(session.workers) == 1  # nothing could be measured, and it doesn't keep trying


def test_finds_a_song_added_while_open_but_not_one_still_copying(session, tmp_path):
    music = tmp_path / "music"
    path = music / "Artist 6 - Song 6.wav"
    write_song(music, "Artist 6 - Song 6")
    whole = path.read_bytes()
    stop = threading.Event()

    def copy():
        size = 0
        while not stop.is_set():
            size += 1
            path.write_bytes(whole + bytes(size))
            time.sleep(0.004)

    copying = threading.Thread(target=copy)
    copying.start()
    time.sleep(0.4)
    seen = session.library.count()
    stop.set()
    copying.join()
    assert seen == 5
    wait_for(lambda: session.library.count() == 6)
    session.workers[0].done = 0
    wait_for(lambda: len(session.workers) == 2)  # and it gets measured


def test_a_file_still_copying_at_the_start_waits(tmp_path):
    path = tmp_path / "music" / "Big - Song.wav"
    write_song(tmp_path / "music", "Big - Song")
    whole, stop = path.read_bytes(), threading.Event()

    def copy():
        size = 0
        while not stop.is_set():
            size += 1
            path.write_bytes(whole + bytes(size))
            time.sleep(0.004)

    copying = threading.Thread(target=copy)
    copying.start()
    made = Session(engine=QuietEngine(), prepare=lambda folder: Worker(), poll_s=0.03)
    made.start()
    time.sleep(0.4)
    seen = made.library.count()
    stop.set()
    copying.join()
    assert seen == 0
    wait_for(lambda: made.library.count() == 1)
    made.stop()


def test_a_scan_that_could_not_read_is_tried_again(tmp_path, monkeypatch):
    write_song(tmp_path / "music", "Some - Song")
    monkeypatch.setattr("dj.session.RETRY_S", 0.05)
    made = Session(engine=QuietEngine(), prepare=lambda folder: Worker(), poll_s=0.03)
    real, tries = made.library.scan, []

    def scan(folder):
        tries.append(1)
        report = real(folder if len(tries) > 2 else tmp_path / "gone")
        return report

    made.library.scan = scan
    made.start()
    wait_for(lambda: made.library.count() == 1)
    assert len(tries) >= 3
    made.stop()


def test_a_new_folder_stops_the_old_worker(session, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    write_song(other, "Someone - New")
    session.library_changed(other)
    wait_for(lambda: len(session.workers) == 2)
    assert session.workers[0].stopped and not session.workers[1].stopped


def test_a_removed_song_goes_and_a_lost_drive_changes_nothing(session, tmp_path):
    (tmp_path / "music" / "Artist 1 - Song 1.wav").unlink()
    wait_for(lambda: session.library.count() == 4)
    (tmp_path / "music").rename(tmp_path / "unplugged")
    time.sleep(0.3)
    assert session.library.count() == 4


def test_a_new_folder_replaces_the_library(session, tmp_path):
    other = tmp_path / "other music"
    other.mkdir()
    write_song(other, "Someone - Else")
    session.library_changed(other)
    wait_for(lambda: [t.title for t in session.library.tracks()] == ["Else"])


def test_every_song_is_recorded_and_the_next_one_planned(session):
    first, second = session.library.tracks()[:2]
    engine = session.engine
    session.on_event(playing(first))
    plan = wait_for(lambda: next((p for p in engine.plans if p.from_id == first.id != p.to_id), None))
    assert plan.to_id != first.id
    move = PlannedTransition(
        from_id=first.id, to_id=second.id, transition="echo_out", out_at_s=1, in_at_s=0, bars=1,
        stretch_ratio=1, tier="clean", reason="",
    )  # fmt: skip
    palette = playing(second).palette
    session.on_event(
        NextUpEvent(type="next_up", track=second, palette=palette, transition=move, starts_in_s=1)
    )
    engine.skip()
    session.on_event(playing(second))
    wait_for(lambda: len(plays(session)) == 2)
    one, two = plays(session)
    assert (one["track_id"], one["skipped"], bool(one["ended_at"])) == (first.id, 1, True)
    assert (two["track_id"], two["transition_in"], two["ended_at"]) == (second.id, "echo_out", None)
    plan = wait_for(lambda: next((p for p in engine.plans if p.from_id == second.id != p.to_id), None))
    assert plan.to_id not in (first.id, second.id)  # played a moment ago


def test_the_event_thread_never_waits(session, monkeypatch):
    busy = threading.Event()
    monkeypatch.setattr(session.library, "record_play", lambda *a: busy.wait(1) or 1)
    begun = time.perf_counter()
    session.on_event(playing(session.library.tracks()[0]))
    assert time.perf_counter() - begun < 0.05
    busy.set()


def test_a_song_that_will_not_load_is_replaced(session):
    first = session.library.tracks()[0]
    session.on_event(playing(first))
    plan = wait_for(lambda: next((p for p in session.engine.plans if p.from_id == first.id != p.to_id), None))
    session.engine._failed[plan.to_id] = time.monotonic() + 60
    session.engine.plans.clear()
    session.on_event(ErrorEvent(type="error", code="track_failed", message="Skipped"))
    assert wait_for(lambda: session.engine.plans)[-1].to_id != plan.to_id


def test_requests_play_by_votes_after_my_own_queue(session):
    engine, desk = session.engine, RequestDesk()
    mine, a, b, playing_now, later = session.library.tracks()
    session.on_event(playing(playing_now))
    engine.queue(mine.id, "end")
    desk.ask(engine, a, "Sam", "phone 1")
    asked = desk.ask(engine, b, "Kim", "phone 1")
    desk.vote(asked.request_id, "phone 2", engine)
    assert [i.track.id for i in engine.state().queue] == [mine.id, b.id, a.id]
    assert [i.source for i in engine.state().queue] == ["auto", "request", "request"]
    engine.queue(later.id, "end")  # mine still go first
    assert [i.track.id for i in engine.state().queue] == [mine.id, later.id, b.id, a.id]
    session.on_event(ErrorEvent(type="error", code="track_failed", message=""))
    wait_for(lambda: engine.plans[-1].to_id == mine.id)


def test_asking_for_a_song_i_queued_keeps_it_mine(session):
    engine, desk = session.engine, RequestDesk()
    other, mine = session.library.tracks()[:2]
    engine.queue(mine.id, "end")
    desk.ask(engine, other, "Sam", "phone 1")
    asked = desk.ask(engine, mine, "Kim", "phone 1")
    desk.vote(asked.request_id, "phone 2", engine)
    queue = [(i.track.id, i.source) for i in engine.state().queue]
    assert queue == [(mine.id, "auto"), (other.id, "request")]


def test_a_plan_the_engine_has_is_not_sent_again(session):
    first = session.library.tracks()[0]
    session._blind = False
    session.library.analysis = lambda tid: object()  # measured
    session.builder.library = Library(session.library.db_path)
    session.on_event(playing(first))
    wait_for(lambda: any(p.from_id == first.id for p in session.engine.plans))
    time.sleep(0.1)
    count = len(session.engine.plans)
    for _ in range(4):
        session.on_event(ErrorEvent(type="error", code="track_failed", message="another song"))
        time.sleep(0.05)
    assert len(session.engine.plans) == count


def test_a_request_that_failed_can_be_asked_for_again(session, monkeypatch):
    engine, desk = session.engine, RequestDesk()
    wanted = session.library.tracks()[0]
    monkeypatch.setattr("dj.session.SETTLE_S", 0.3)
    desk.ask(engine, wanted, "Sam", "phone 1")
    engine._queue.clear()  # what the engine does with a file it can't load
    session.on_event(ErrorEvent(type="error", code="track_failed", message=""))
    wait_for(lambda: not session.library.requests())  # without waiting for the next song
    desk.ask(engine, wanted, "Sam", "phone 1")
    assert [i.track.id for i in engine.state().queue] == [wanted.id]


def test_requests_survive_a_restart_unless_they_are_old(session, monkeypatch):
    from dj.brain.db import connect

    fresh, old = session.library.tracks()[:2]
    session.library.add_request(fresh.id, "Sam")
    stale = session.library.add_request(old.id, "Kim")
    with connect(session.library.db_path) as db:
        db.execute("UPDATE requests SET created_at = '2020-01-01T00:00:00Z' WHERE id = ?", (stale.id,))
    session.stop()
    again = Session(engine=QuietEngine(), prepare=lambda folder: Worker(), poll_s=0.03)
    again.start()
    try:
        wait_for(lambda: again.engine.state().queue)
        assert [(i.track.id, i.source) for i in again.engine.state().queue] == [(fresh.id, "request")]
        wait_for(lambda: [r.track_id for r in again.library.requests()] == [fresh.id])
    finally:
        again.stop()


def test_without_a_folder_it_waits_quietly(monkeypatch):
    monkeypatch.setenv("DJ_LIBRARY", "")
    empty = Session(engine=QuietEngine(), prepare=lambda folder: Worker(), poll_s=0.03)
    empty.start()
    time.sleep(0.2)
    empty.stop()
    assert empty.engine.plans == [] and empty.library.count() == 0


def test_the_signature_ignores_other_files(tmp_path):
    write_song(tmp_path, "a")
    (tmp_path / "cover.jpg").write_text(json.dumps({}))
    assert len(signature(tmp_path)) == 1


def test_the_real_worker_measures_and_quits_with_us(tmp_path):
    """It never writes to our stdout, and closing its stdin ends it."""
    from dj.session import prepare_songs

    worker = prepare_songs(tmp_path / "music")  # empty: nothing to load torch for
    assert wait_for(lambda: worker.poll() is not None, 30)
    assert worker.returncode == 0


def test_programs_start_while_stdin_is_watched():
    """They hung on Windows when they inherited the pipe the watch was reading."""
    inner = "import subprocess, sys; subprocess.run([sys.executable, '-c', 'pass'], timeout=15, check=True)"
    code = f"from dj import lifeline; lifeline.exit_when_stdin_closes(); {inner}; lifeline.leave(7)"
    child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE)
    assert child.wait(25) == 7


def test_closing_stdin_ends_it():
    code = "from dj import lifeline; import time; lifeline.exit_when_stdin_closes(); time.sleep(20)"
    child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE)
    time.sleep(1)
    assert child.poll() is None
    child.stdin.close()
    assert child.wait(5) == 0


def _running(pid):
    listed = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
    return str(pid) in listed.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="uses tasklist")
def test_no_measuring_process_stays_behind():
    """The pool's processes outlived a killed parent, each holding half a gigabyte."""
    code = """
import multiprocessing as mp, os, sys, time
from concurrent.futures import ProcessPoolExecutor
from dj.analysis.batch import _start_worker
if __name__ == "__main__":
    spawn = mp.get_context("spawn")
    pool = ProcessPoolExecutor(1, mp_context=spawn, initializer=_start_worker, initargs=(1,))
    print(pool.submit(os.getpid).result(), flush=True)
    time.sleep(60)
"""
    script = Path(os.environ["DJ_DATA_DIR"]) / "pool.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(code)
    parent = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    child = int(parent.stdout.readline())
    assert _running(child)
    parent.kill()
    wait_for(lambda: not _running(child), 10)


@pytest.mark.parametrize("installed", [False, True])
def test_the_voices_thread_never_starts_a_worker_in_tests(monkeypatch, tmp_path, installed):
    from dj.analysis import voices

    python = tmp_path / "python.exe"
    if installed:
        python.write_bytes(b"")
    monkeypatch.setenv("DJ_SEPARATOR_PYTHON", str(python))
    monkeypatch.setattr(voices, "_supervise", lambda *args: pytest.fail("a worker was started"))
    made = Session(engine=QuietEngine(), prepare=lambda folder: Worker(), poll_s=0.03)
    made._voices()  # returns at once, or the test would hang here


@pytest.mark.parametrize("installed", [False, True])
def test_the_voices_thread_runs_only_with_a_separator_and_no_music(monkeypatch, tmp_path, installed):
    from dj.analysis import voices

    python = tmp_path / "python.exe"
    if installed:
        python.write_bytes(b"")
    monkeypatch.setenv("DJ_SEPARATOR_PYTHON", str(python))
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    engine = QuietEngine()
    made = Session(engine=engine, prepare=lambda folder: Worker(), poll_s=0.03)
    idle = []

    def supervise(is_idle, stop, card_in, quick_only):
        idle.append(is_idle())
        stop.set()

    monkeypatch.setattr(voices, "_supervise", supervise)
    made._voices()
    assert idle == ([True] if installed else [])


def test_the_separator_settings_come_from_the_env_file_too(monkeypatch, tmp_path):
    for name in ("DJ_SEPARATOR_PYTHON", "DJ_VOICES_CARD_WAIT_S"):
        monkeypatch.delenv(name, raising=False)
    assert load_config().separator_python is None and load_config().voices_card_wait_s is None
    python = tmp_path / "py.exe"
    (tmp_path / "test.env").write_text(f"DJ_SEPARATOR_PYTHON={python}\nDJ_VOICES_CARD_WAIT_S=12\n")
    assert load_config().separator_python == python and load_config().voices_card_wait_s == "12"
    monkeypatch.setenv("DJ_VOICES_CARD_WAIT_S", "7")
    assert load_config().voices_card_wait_s == "7"


def test_planned_mixes_are_read_again_only_after_a_change_that_settled(monkeypatch, tmp_path):
    import dj.session as module

    stamps, read, told = [()], [], []
    monkeypatch.setattr(module, "MIXES_S", 0.02)
    monkeypatch.setattr(module.mixplan, "stamp", lambda config: stamps[-1])
    monkeypatch.setattr(module.mixplan, "refresh", lambda c: not read.append((stamps[-1], c.library)))
    engine = QuietEngine()
    monkeypatch.setattr(engine, "mixes_changed", lambda: told.append(len(read)))
    session = Session(engine=engine, prepare=lambda folder: Worker(), seed=1)
    thread = threading.Thread(target=session._mixes, daemon=True)
    thread.start()
    try:
        time.sleep(0.2)
        assert not read  # nothing was planned, so no song is read
        stamps.append((1, 0))
        wait_for(lambda: read)
        for n in range(2, 12):  # a planner at work
            stamps.append((n, 0))
            time.sleep(0.02)
        wait_for(lambda: read[-1][0] == (11, 0))
        time.sleep(0.2)
        settled = len(read)
        assert told == list(range(1, settled + 1))
        engine._playing = True  # better stems may have been made while it was quiet
        wait_for(lambda: len(read) == settled + 1)
        session.library_changed(tmp_path)
        wait_for(lambda: read[-1][1] == tmp_path)
    finally:
        session._stop.set()
        thread.join(3)
    assert not thread.is_alive()


def test_removing_all_plans_after_a_partial_first_refresh(monkeypatch):
    import dj.session as module

    session = Session(engine=QuietEngine(), prepare=lambda folder: Worker(), seed=1)
    stamps = [(1, 0), (), ()]
    read = []

    def advance(timeout):
        stamps.pop(0)
        if not stamps:
            session._stop.set()

    monkeypatch.setattr(module.mixplan, "stamp", lambda _: stamps[0])
    monkeypatch.setattr(module.mixplan, "refresh", lambda _: read.append(stamps[0]) or False)
    monkeypatch.setattr(session._stop, "wait", advance)
    session._mixes()
    assert read == [(1, 0), ()]


def test_planned_mixes_that_could_not_be_read_are_tried_again(monkeypatch):
    import dj.session as module

    answers, read = [False, False, True], []
    monkeypatch.setattr(module, "MIXES_S", 0.02)
    monkeypatch.setattr(module.mixplan, "stamp", lambda config: (1, 0))
    monkeypatch.setattr(module.mixplan, "refresh", lambda _: read.append(1) or answers[len(read) - 1])
    session = Session(engine=QuietEngine(), prepare=lambda folder: Worker(), seed=1)
    thread = threading.Thread(target=session._mixes, daemon=True)
    thread.start()
    try:
        wait_for(lambda: len(read) == 3)
        time.sleep(0.3)
        assert len(read) == 3  # it worked, so that is it
    finally:
        session._stop.set()
        thread.join(3)
