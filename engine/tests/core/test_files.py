import os
import subprocess
from pathlib import Path

import pytest

from dj.config import load_config, save_library, to_path
from dj.files import iter_audio_files, library_info, os_path, track_id


@pytest.fixture
def env(tmp_path, monkeypatch):
    file = tmp_path / "settings.env"
    monkeypatch.setenv("DJ_ENV_FILE", str(file))
    monkeypatch.delenv("DJ_LIBRARY", raising=False)
    monkeypatch.delenv("DJ_TEST_AUDIO", raising=False)
    return file


def put(path: Path, data: bytes = b"x") -> Path:
    os.makedirs(os_path(path.parent), exist_ok=True)
    with open(os_path(path), "wb") as file:
        file.write(data)
    return path


def test_env_file_is_read_and_real_environment_wins(env, monkeypatch, tmp_path):
    env.write_text(f"# music\nDJ_LIBRARY={tmp_path}\\My Music\n", encoding="utf-8")
    assert load_config().library == tmp_path / "My Music"
    monkeypatch.setenv("DJ_LIBRARY", str(tmp_path / "other"))
    assert load_config().library == tmp_path / "other"


def test_unset_library(env):
    assert load_config().library is None
    assert library_info(None).status == "unset"


def test_typed_paths(monkeypatch):
    monkeypatch.setenv("MUSIC_ROOT", r"D:\Music")
    assert to_path(r' "D:\My Music" ') == Path(r"D:\My Music")
    assert to_path(r"%MUSIC_ROOT%\rap") == Path(r"D:\Music\rap")
    assert to_path("   ") is None


def test_save_library_keeps_other_lines(env, tmp_path):
    env.write_text("DJ_LIBRARY=C:\\old\nDJ_TEST_AUDIO=C:\\t\n", encoding="utf-8")
    folder = tmp_path / "Müsica 音楽"
    save_library(folder)
    assert load_config().library == folder
    assert load_config().test_audio == Path("C:\\t")


def test_walks_any_folder(tmp_path):
    lib = tmp_path / "My Music (2026) & more"
    wanted = [
        put(lib / "a song.MP3"),
        put(lib / "Beyoncé" / "déjà vu.flac"),
        put(lib / "音楽" / "曲.opus"),
        put(lib / "deep" / "er" / "#1 [hit] 100%.m4a"),
    ]
    put(lib / "cover.jpg")
    put(lib / "_click120.wav")
    put(lib / "._a song.mp3")
    put(lib / "$RECYCLE.BIN" / "gone.mp3")
    assert sorted(iter_audio_files(lib)) == sorted(wanted)
    assert library_info(lib).audio_files == 4


def test_paths_past_260_characters(tmp_path):
    song = put(
        tmp_path.joinpath(*["a very long folder name for an album" + str(i) for i in range(9)]) / "s.mp3"
    )
    assert len(str(song)) > 260
    assert list(iter_audio_files(tmp_path)) == [song]
    assert len(track_id(song)) == 16


def test_junction_loop_ends(tmp_path):
    song = put(tmp_path / "a" / "s.mp3")
    done = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(tmp_path / "a" / "loop"), str(tmp_path)], capture_output=True
    )
    assert done.returncode == 0
    assert list(iter_audio_files(tmp_path)) == [song]


def test_unusable_folders_explain_themselves(tmp_path):
    assert library_info(tmp_path / "unplugged").status == "missing"
    assert library_info(put(tmp_path / "file.mp3")).status == "not_a_folder"
    (tmp_path / "empty").mkdir()
    assert library_info(tmp_path / "empty").status == "empty"


def test_track_id_follows_content_not_name(tmp_path):
    big = os.urandom(3 * 1024 * 1024)
    a = put(tmp_path / "a.mp3", big)
    b = put(tmp_path / "sub" / "renamed.mp3", big)
    c = put(tmp_path / "c.mp3", big[:-1] + bytes([big[-1] ^ 1]))
    assert track_id(a) == track_id(b) != track_id(c)
    assert track_id(put(tmp_path / "zero.mp3", b"")) == track_id(put(tmp_path / "zero2.mp3", b""))
