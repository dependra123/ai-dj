import csv

import pytest

from dj.brain import PlaylistError, confirm_match, import_playlist, match_playlist, write_missing_csv
from dj.brain.playlist import parse_playlist_id

# The 20 test songs exactly as their files are tagged: (artist, title, seconds).
OWNED = [
    ("Drake", "In My Feelings", 218),
    ("Roddy Ricch, Mustard", "High Fashion (feat. Mustard)", 220),
    ("Kendrick Lamar, Blxst, Amanda Reifer", "Die Hard", 239),
    ("Drake, Lil Wayne", "The Motto", 182),
    ("Pop Smoke, A Boogie wit da Hoodie", "Hello", 191),
    ("Lil Tecca", "Favorite Lie", 169),
    ("Jhené Aiko, Kendrick Lamar", "So Good", 237),
    ("Don Toliver, THE-DREAM", "2 MUCH $ (feat. THE-DREAM)", 186),
    ("Kendrick Lamar", "reincarnated", 276),
    ("50 Cent", "Just A Lil Bit", 238),
    ("A$AP Rocky, Skepta", "Praise The Lord (Da Shine)", 205),
    ("Olivia Dean", "So Easy (To Fall In Love)", 169),
    ("Kanye West", "Heartless", 211),
    ("Lil Tecca", "Dark Thoughts", 137),
    ("Don Toliver, Tame Impala, FKA Twigs", "VOGUE (feat. Tame Impala & FKA Twigs)", 188),
    ("Fat Papi, prodshushy", "FREAKED OUT", 158),
    ("Jordan Adetunji, Kehlani", "KEHLANI (Remix) (feat. Kehlani)", 180),
    ("Meek Mill, Drake", "Going Bad (feat. Drake)", 181),
    ("PARTYNEXTDOOR, Drake, Yebba, A. Graham, A. Smith, J. Brathwaite", "DIE TRYING", 195),
    ("Pop Smoke, Lil Tjay", "Mood Swings", 213),
]


class Items:
    def __init__(self, *items):
        self.tracks = [
            {"title": t, "artists": [{"name": a}], "duration_seconds": d} for a, t, d in items
        ]

    def get_playlist(self, playlistId, limit=None):
        return {"title": "t", "tracks": self.tracks}


def run(crate, client):
    db = crate.library.db_path
    playlist = import_playlist("PLsample0000", db_path=db, client=client)
    return match_playlist(playlist.playlist_id, db_path=db)


@pytest.mark.parametrize(
    "text",
    [
        "PLabc_-123",
        "  'PLabc_-123' ",
        "VLPLabc_-123",
        "https://music.youtube.com/playlist?list=PLabc_-123&si=xyz",
        "music.youtube.com/playlist?list=PLabc_-123",
        "https://www.youtube.com/watch?v=aaaa&list=PLabc_-123",
        "https://music.youtube.com/browse/VLPLabc_-123",
    ],
)
def test_playlist_ids(text):
    assert parse_playlist_id(text) == "PLabc_-123"


@pytest.mark.parametrize(
    "text", ["", "https://example.com/playlist?list=PLx", "https://youtube.com/watch?v=1", "a b c"]
)
def test_bad_playlist_ids(text):
    with pytest.raises(PlaylistError):
        parse_playlist_id(text)


def test_import_keeps_metadata_and_order(crate, sample_client):
    result = import_playlist("PLsample0000", db_path=crate.library.db_path, client=sample_client)
    assert (result.name, len(result.items)) == ("Sample night", 23)
    assert [i.position for i in result.items] == list(range(23))
    assert result.items[2].artists == ["Kendrick Lamar", "Blxst", "Amanda Reifer"]
    assert (result.items[0].album, result.items[0].duration_s) == ("Scorpion", 218)


def test_private_or_broken_playlist_explains_itself(crate):
    class Private:
        def get_playlist(self, playlistId, limit=None):
            raise KeyError("contents")

    with pytest.raises(PlaylistError, match="private"):
        import_playlist("PLx1", db_path=crate.library.db_path, client=Private())


def test_spot_check_the_twenty_test_songs(crate, sample_client):
    ids = [crate.add(title, artist, seconds) for artist, title, seconds in OWNED]
    crate.scan()
    report = run(crate, sample_client)
    got = {e.item.position: e.track_id.root for e in report.matched}
    assert got == dict(enumerate(ids))
    assert report.fuzzy == []
    assert [e.item.title for e in report.missing] == ["SICKO MODE", "Die For You", "Hello"]
    assert all(e.track_id is None and e.score < 75 for e in report.missing)


@pytest.mark.parametrize(
    "owned, wanted, band",
    [
        (("Eminem", "Lose Yourself", 320), ("Eminem", "Lose Yourself", 320), "matched"),
        (("Eminem", "Lose Yourself (Explicit)", 320), ("EMINEM", "lose yourself", None), "matched"),
        (("Eminem", "Lose Yourself"), ("Eminem", "Loose Yourselves", 500), "fuzzy"),
        (("Jay-Z", "Izzo"), ("Jay Z", "Izzo (H.O.V.A.)", 200), "matched"),
        (("Future", "Mask Off"), ("Future", "Mask Off (Remix)", 200), "fuzzy"),
        (("Future", "Mask Off"), ("Future", "Mask Off", 320), "fuzzy"),
        (("Drake", "Wants and Needs Pt. 2"), ("Drake", "Wants and Needs Pt. 3", 200), "missing"),
        (("Drake", "Fear (Part 2)"), ("Drake", "Fear (Part 3)", 200), "missing"),
        (("Adele", "Hello"), ("Pop Smoke", "Hello", 200), "missing"),
        (("Drake", "Nonstop"), ("Drake", "Elevate", 200), "missing"),
    ],
)
def test_bands(crate, owned, wanted, band):
    artist, title, *seconds = owned
    crate.add(title, artist, *seconds)
    crate.scan()
    report = run(crate, Items(wanted))
    assert [len(getattr(report, b)) for b in (band,)] == [1], report


def test_untagged_artist_needs_an_ok(crate):
    crate.write_song(crate.folder / "Lose Yourself.wav", seconds=200)
    crate.scan()
    assert len(run(crate, Items(("Eminem", "Lose Yourself", 200))).fuzzy) == 1


def test_duration_breaks_a_tie(crate):
    crate.add("Song", "A", seconds=400)
    close = crate.write_song(crate.folder / "other.wav", "Song", "A", seconds=200)
    crate.scan()
    report = run(crate, Items(("A", "Song", 201)))
    assert crate.library.track(report.matched[0].track_id.root).path == str(close)


def test_confirm_and_reject(crate):
    live = crate.add("Mask Off (Live)", "Future")
    remix = crate.add("Mask Off (Remix)", "Future")
    crate.scan()
    db = crate.library.db_path
    client = Items(("Future", "Mask Off", 200))
    first = run(crate, client).fuzzy[0].track_id.root
    report = confirm_match("PLsample0000", 0, False, db_path=db)
    second = report.fuzzy[0].track_id.root
    assert {first, second} == {live, remix}
    report = confirm_match("PLsample0000", 0, True, db_path=db)
    assert report.matched[0].track_id.root == second and report.fuzzy == []
    assert run(crate, client).matched[0].track_id.root == second  # survives a re-import
    with pytest.raises(LookupError):
        confirm_match("PLsample0000", 0, True, db_path=db)
    with pytest.raises(LookupError):
        match_playlist("PLnever", db_path=db)


def test_missing_csv(crate, tmp_path):
    crate.add("Unrelated", "Nobody")
    crate.scan()
    report = run(crate, Items(("Björk", "=cmd", 61)))
    target = tmp_path / "out" / "missing.csv"
    write_missing_csv(report, target)
    with open(target, encoding="utf-8-sig", newline="") as file:
        rows = list(csv.reader(file))
    assert rows[1][:5] == ["1", "Björk", "'=cmd", "", "61.0"]



@pytest.mark.parametrize(
    "artist, other, title",
    [
        ("Young Thug", "Young Buck", "Gangsta Party"),
        ("Lil Tjay", "Lil Jay", "Same Old Story"),
        ("Young Thug, Future", "Young Buck, Future", "Gangsta Party"),
    ],
)
def test_similar_artist_needs_review(crate, artist, other, title):
    crate.add(title, other)
    crate.scan()
    assert not run(crate, Items((artist, title, 200))).matched


@pytest.mark.parametrize(
    "requested, owned",
    [
        (" (Skrillex Remix)", " (Kaytranada Remix)"),
        ("", " feat. Future - Remix"),
        ("", " (Chopped & Screwed)"),
        ("", " (Nightcore)"),
        ("", " (Freestyle)"),
        ("", " (Radio Edit)"),
        ("", " (Live)"),
        ("", " (Cover)"),
        ("", " (Extended)"),
        ("", " (Clean)"),
        ("", " (Club Mix)"),
        ("", " (VIP Mix)"),
        ("", " (Edit)"),
        ("", " (Karaoke Version)"),
        ("", " (Screwed)"),
        ("", " (Mashup)"),
        ("", " (Bootleg)"),
        ("", " (8D Audio)"),
    ],
)
def test_different_recording_needs_review(crate, requested, owned):
    crate.add("Song Name" + owned, "Artist")
    crate.scan()
    assert not run(crate, Items(("Artist", "Song Name" + requested, 200))).matched


def test_leading_the_in_artist(crate):
    key = crate.add("Hate It Or Love It", "Game")
    crate.scan()
    report = run(crate, Items(("The Game", "Hate It Or Love It", 200)))
    assert [entry.track_id.root for entry in report.matched] == [key]


def test_real_title_and_credit_variants(crate):
    ids = [crate.add(title, artist, seconds) for artist, title, seconds in OWNED]
    crate.scan()
    variants = {
        0: ("Drake", "In My Feelings"),
        1: ("Roddy Ricch", "High Fashion (feat. Mustard)"),
        3: ("Drake", "The Motto (feat. Lil Wayne)"),
        4: ("Pop Smoke", "Hello (feat. A Boogie wit da Hoodie)"),
        16: ("Jordan Adetunji", "KEHLANI (REMIX) (feat. Kehlani)"),
        10: ("A$AP Rocky", "Praise The Lord (Da Shine) (feat. Skepta)"),
        18: ("PARTYNEXTDOOR, Drake, Yebba", "DIE TRYING"),
    }
    report = run(crate, Items(*[(a, t, OWNED[i][2]) for i, (a, t) in variants.items()]))
    assert [e.track_id.root for e in report.matched] == [ids[i] for i in variants]


def test_match_blocks_reimport_between_read_and_write(crate, monkeypatch):
    import sqlite3
    from contextlib import closing

    from dj.brain import matcher

    crate.add("Original", "A")
    crate.scan()
    db = crate.library.db_path
    import_playlist("PLtest", db_path=db, client=Items(("A", "Original", 200)))
    original = matcher._best

    def compete(*args):
        with closing(sqlite3.connect(db, timeout=0)) as writer:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                writer.execute("DELETE FROM playlist_items WHERE playlist_id = 'PLtest'")
        return original(*args)

    monkeypatch.setattr(matcher, "_best", compete)
    assert len(match_playlist("PLtest", db_path=db).matched) == 1
