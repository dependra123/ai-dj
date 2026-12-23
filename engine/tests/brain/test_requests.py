import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from dj.brain import Library


@pytest.fixture
def keys(crate):
    found = [crate.add("Lose Yourself", "Eminem"), crate.add("Déjà Vu", "Beyoncé"), crate.add("X", "A$AP")]
    crate.scan()
    return found


def test_tracks_search_artist_and_title(crate, keys):
    def titles(q):
        return [t.title for t in crate.library.tracks(q)]

    assert len(titles("")) == 3
    assert titles("LOSE eminem") == ["Lose Yourself"]
    assert titles("beyonce deja") == ["Déjà Vu"]
    assert titles("asap") == titles("a$ap") == ["X"]
    assert titles("album") == titles("!!!") == []
    assert crate.library.track("0" * 16) is None


def test_requests_and_votes(crate, keys):
    library = crate.library
    first = library.add_request(keys[0], "  Sam " + "x" * 80)
    second = library.add_request(keys[1], "Kim")
    assert (first.votes, first.status, first.requested_by[:3], len(first.requested_by)) == (
        1, "queued", "Sam", 40,
    )
    assert [r.id for r in library.requests()] == [first.id, second.id]  # tie: oldest first
    assert library.vote(second.id).votes == 2
    assert [r.id for r in library.requests()] == [second.id, first.id]
    again = library.add_request(keys[0], "Lee")  # same song: a vote, not a second entry
    assert (again.id, again.votes, len(library.requests())) == (first.id, 2, 2)


def test_statuses_and_restart(crate, keys):
    library = crate.library
    a, b, c = [library.add_request(key, "n") for key in keys]
    library.set_request_status(a.id, "scheduled")
    library.set_request_status(b.id, "played")
    library.set_request_status(c.id, "rejected")
    restarted = Library(library.db_path)
    assert [(r.id, r.status) for r in restarted.requests()] == [(a.id, "scheduled")]
    assert restarted.vote(b.id).votes == 1  # finished requests take no votes
    assert restarted.add_request(keys[1], "n").id != b.id


def test_unknown_ids(crate, keys):
    with pytest.raises(LookupError):
        crate.library.add_request("0" * 16, "n")
    with pytest.raises(LookupError):
        crate.library.vote("nope")
    with pytest.raises(LookupError):
        crate.library.set_request_status("nope", "played")
    with pytest.raises(ValueError):
        crate.library.set_request_status("nope", "lost")


def test_requests_for_tracks_that_left_are_hidden(crate, keys):
    crate.library.add_request(keys[0], "n")
    (crate.folder / "Eminem - Lose Yourself.wav").unlink()
    crate.scan()
    assert crate.library.requests() == []


def test_many_threads_while_scanning(crate, keys):
    library = crate.library
    request = library.add_request(keys[0], "n")
    stop = threading.Event()
    scans = []

    def rescan():
        n = 0
        while not stop.is_set() or not n:
            crate.write_song(crate.folder / "coming and going.wav", "New", "N", seed=str(n))
            scans.append(library.scan(crate.folder))
            n += 1

    def guest(i):
        library.vote(request.id)
        library.add_request(keys[1], f"guest {i}")
        library.tracks("a")
        library.requests()

    scanner = threading.Thread(target=rescan)
    scanner.start()
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(guest, range(60)))
    stop.set()
    scanner.join()
    votes = {r.track_id: r.votes for r in library.requests()}
    assert votes == {keys[0]: 61, keys[1]: 60}
    assert scans and all(s.status == "ok" and not s.errors for s in scans)


def test_first_use_from_many_threads(tmp_path):
    path = tmp_path / "fresh" / "dj.db"
    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(lambda _: Library(path).count(), range(32))) == {0}


def test_recent_and_decisions(crate, keys):
    library = crate.library
    one = library.record_play(keys[0])
    library.record_play(keys[1], "bass_swap")
    library.end_play(one, skipped=True)
    assert library.recent_ids() == [keys[1], keys[0]]
    assert library.recent_ids(hours=0) == []
    library.log_decision("set", {"reason": "because"}, to_track=keys[0])
    assert library.decisions()[0]["reason_json"] == {"reason": "because"}
