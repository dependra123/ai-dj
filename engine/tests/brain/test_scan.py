import os
import shutil
import struct

import mutagen
import pytest

import dj.files
from dj.brain import Library
from dj.files import os_path, track_id


def paths(library):
    return {t.title: t.path for t in library.tracks()}


def test_scan_reads_tags_and_leaves_the_folder_alone(crate):
    crate.add("Déjà Vu", "Beyoncé", seconds=3)
    crate.write_song(crate.folder / "音楽" / "03 - Some Artist - No Tags.wav")
    before = {p: p.stat().st_mtime_ns for p in crate.folder.rglob("*")}
    report = crate.scan()
    assert (report.status, report.added, report.track_count, report.errors) == ("ok", 2, 2, [])
    tagged, untagged = crate.library.tracks()
    assert (tagged.title, tagged.artist, tagged.album) == ("Déjà Vu", "Beyoncé", "Album")
    assert tagged.duration_s == pytest.approx(3) and tagged.sample_rate == 1000
    assert (untagged.artist, untagged.title) == ("Some Artist", "No Tags")
    assert tagged.id == track_id(crate.folder / "Beyoncé - Déjà Vu.wav")
    assert before == {p: p.stat().st_mtime_ns for p in crate.folder.rglob("*")}
    again = crate.scan()
    assert (again.added, again.updated, again.removed, again.unchanged) == (0, 0, 0, 2)


def test_deleted_file_leaves(crate):
    crate.add("One", "A")
    crate.add("Two", "B")
    crate.scan()
    (crate.folder / "A - One.wav").unlink()
    report = crate.scan()
    assert (report.removed, report.track_count) == (1, 1)


@pytest.mark.parametrize("how", ["unplugged", "empty", "is_a_file"])
def test_unusable_folder_changes_nothing(crate, tmp_path, how):
    crate.add("One", "A")
    crate.scan()
    shutil.rmtree(crate.folder)
    if how == "empty":
        crate.folder.mkdir()
    elif how == "is_a_file":
        crate.folder.write_bytes(b"x")
    report = crate.scan()
    assert report.status == {"unplugged": "missing", "empty": "empty", "is_a_file": "not_a_folder"}[how]
    assert (report.removed, report.track_count) == (0, 1)


def block(monkeypatch, folder):
    real = os.scandir

    def scandir(path):
        if os.path.normcase(str(path)) == os.path.normcase(os_path(folder)):
            raise PermissionError(13, "Access is denied")
        return real(path)

    monkeypatch.setattr(dj.files.os, "scandir", scandir)


def test_unreadable_subfolder_keeps_its_rows(crate, monkeypatch):
    crate.write_song(crate.folder / "locked" / "a.wav", "Locked", "A")
    crate.write_song(crate.folder / "open" / "b.wav", "Open", "B")
    crate.write_song(crate.folder / "gone.wav", "Gone", "C")
    crate.scan()
    (crate.folder / "gone.wav").unlink()
    block(monkeypatch, crate.folder / "locked")
    report = crate.scan()
    assert (report.removed, report.track_count) == (1, 2)
    assert set(paths(crate.library)) == {"Locked", "Open"}
    assert report.errors[0].path.endswith("locked")


def test_root_vanishing_mid_scan_changes_nothing(crate, monkeypatch):
    crate.add("One", "A")
    crate.scan()

    def gone(self, path, old):
        raise OSError(21, "The device is not ready")

    monkeypatch.setattr(Library, "_inspect", gone)
    report = crate.scan()
    assert (report.removed, report.track_count, len(report.errors)) == (0, 1, 1)


def test_duplicates_count_once_and_keep_the_first_path(crate):
    original = crate.write_song(crate.folder / "b" / "song.wav", "Song", "A")
    crate.scan()
    (crate.folder / "a").mkdir()
    copy = crate.folder / "a" / "copy.wav"
    shutil.copy(original, copy)
    report = crate.scan()
    assert (report.duplicates, report.track_count, report.updated) == (1, 1, 0)
    assert paths(crate.library)["Song"] == str(original)
    original.unlink()
    report = crate.scan()
    assert (report.duplicates, report.updated, report.removed) == (0, 1, 0)
    assert paths(crate.library)["Song"] == str(copy)


def test_renamed_file_is_the_same_track(crate):
    key = crate.add("Song", "A")
    crate.scan()
    added_at = crate.library.track(key).added_at
    play = crate.library.record_play(key)
    (crate.folder / "A - Song.wav").rename(crate.folder / "renamed.wav")
    report = crate.scan()
    assert (report.added, report.removed, report.updated) == (0, 0, 1)
    track = crate.library.track(key)
    assert track.path.endswith("renamed.wav") and track.added_at == added_at
    assert crate.library.recent_ids() == [key] and play


def test_two_files_that_swap_names(crate):
    crate.add("One", "A")
    crate.add("Two", "B")
    crate.scan()
    one, two = crate.folder / "A - One.wav", crate.folder / "B - Two.wav"
    one.rename(crate.folder / "tmp.wav")
    two.rename(one)
    (crate.folder / "tmp.wav").rename(two)
    report = crate.scan()
    assert (report.added, report.removed, report.track_count) == (0, 0, 2)
    assert paths(crate.library) == {"One": str(two), "Two": str(one)}


def test_new_content_at_the_same_path(crate):
    old = crate.add("Song", "A")
    crate.scan()
    crate.write_song(crate.folder / "A - Song.wav", "Song", "A", seconds=5)
    report = crate.scan()
    assert (report.added, report.removed, report.track_count) == (1, 1, 1)
    assert crate.library.track(old) is None



def test_corrupt_opus_page_does_not_stop_scan(crate):
    from mutagen.ogg import OggPage

    head = OggPage()
    head.first = True
    head.packets = [b"OpusHead\x01\x02" + bytes(9)]
    tags = OggPage()
    tags.sequence = 1
    tags.complete = False
    tags.packets = [b"OpusTags" + bytes(247)]
    tail = OggPage()
    tail.sequence = 3  # missing page 2 in the middle of a comment packet
    tail.continued = True
    tail.packets = [bytes(1)]
    bad = crate.folder / "bad.opus"
    bad.write_bytes(head.write() + tags.write() + tail.write())
    crate.add("Good", "Z")
    report = crate.scan()
    assert [e.path for e in report.errors] == [str(bad)]
    assert report.added == 1


@pytest.mark.parametrize("chain", ["cause", "context", "tag"])
def test_wrapped_read_error_keeps_row(crate, monkeypatch, chain):
    import mutagen

    old = crate.add("One", "A")
    crate.add("Two", "B")
    crate.scan()
    path = crate.write_song(crate.folder / "A - One.wav", "Replacement", "A")

    class BrokenTags:
        def get(self, key):
            raise ValueError("tag") from OSError("locked")

    def fail(*args, **kwargs):
        if chain == "tag":
            from types import SimpleNamespace

            return SimpleNamespace(info=object(), tags=BrokenTags())
        if chain == "cause":
            raise mutagen.MutagenError("tags") from PermissionError("locked")
        try:
            raise PermissionError("locked")
        except PermissionError:
            raise ValueError("tags") from None

    monkeypatch.setattr(mutagen, "File", fail)
    report = crate.scan()
    assert [e.path for e in report.errors] == [str(path)]
    assert report.track_count == 2 and crate.library.track(old).title == "One"


def test_same_size_and_mtime_replacement(crate, monkeypatch):
    import mutagen

    path = crate.write_song(crate.folder / "song.wav", "Old", "A")
    old = track_id(path)
    crate.add("Unchanged", "B")
    crate.scan()
    before = path.stat()
    crate.write_song(path, "New", "B")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert (path.stat().st_size, path.stat().st_mtime) == (before.st_size, before.st_mtime)
    reads = []
    original = mutagen.File

    def record(file, **kwargs):
        reads.append(file.name)
        return original(file, **kwargs)

    monkeypatch.setattr(mutagen, "File", record)
    report = crate.scan()
    assert (report.added, report.removed, report.unchanged) == (1, 1, 1)
    assert crate.library.track(old) is None
    assert crate.library.track(track_id(path)).title == "New"
    assert reads == [os_path(path)]


def test_switching_folder_and_back_keeps_plays_and_cache(crate, tmp_path):
    key = crate.add("Home", "A", bpm=92)
    crate.scan()
    crate.library.record_play(key)
    other = tmp_path / "other drive"
    crate.write_song(other / "c.wav", "Away", "C")
    report = crate.library.scan(other)
    assert (report.added, report.removed, report.track_count) == (1, 1, 1)
    assert set(paths(crate.library)) == {"Away"}
    assert crate.library.recent_ids() == [key]
    assert crate.library.analysis(key).bpm == 92
    report = crate.scan()
    assert (report.added, report.removed) == (1, 1)
    assert crate.library.track(key).title == "Home"


def test_unreadable_audio_is_reported_not_added(crate):
    crate.add("Good", "A")
    (crate.folder / "broken.mp3").write_bytes(b"not audio at all")
    report = crate.scan()
    assert report.track_count == 1
    assert [e.path.endswith("broken.mp3") for e in report.errors] == [True]


def test_path_past_260_characters(crate):
    deep = crate.folder.joinpath(*[f"a very long album folder name number {i}" for i in range(8)])
    crate.write_song(deep / "s.wav", "Deep", "A")
    assert len(str(deep / "s.wav")) > 260
    assert crate.scan().added == 1
    assert crate.scan().unchanged == 1


def test_missing_or_stale_analysis_is_none(crate):
    key = crate.add("Song", "A")
    assert crate.library.analysis(key) is None
    stale = crate.make_analysis(key).model_copy(update={"version": 0})
    crate.cache(key, stale)
    assert crate.library.analysis(key) is None
    (crate.library.cache_dir / key / "analysis.json").write_text("{half", encoding="utf-8")
    assert crate.library.analysis(key) is None


@pytest.mark.parametrize("error", [IndexError, struct.error, KeyError, RecursionError])
def test_any_parser_crash_is_one_bad_file(crate, monkeypatch, error):
    """Fuzzed Ogg headers make mutagen raise errors that aren't its own."""
    crate.add("Good", "A")
    (crate.folder / "bad.opus").write_bytes(b"x")
    read = mutagen.File

    def parse(file, **options):
        if file.name.endswith("bad.opus"):
            raise error("damaged")
        return read(file, **options)

    monkeypatch.setattr(mutagen, "File", parse)
    report = crate.scan()
    assert report.track_count == 1 and len(report.errors) == 1
