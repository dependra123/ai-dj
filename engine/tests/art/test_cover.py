import base64
import hashlib
import io
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mutagen
import pytest
from art_helpers import image_bytes, write_audio
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC
from mutagen.mp4 import MP4, MP4Cover
from PIL import EpsImagePlugin, Image

import dj.art.cover
from dj.art import extract_cover


def picture(data: bytes, kind: int = 3) -> Picture:
    result = Picture()
    result.type, result.mime, result.data = kind, "image/png", data
    return result


def embed(path: Path, *pictures: tuple[int, bytes]) -> None:
    """Write pictures the way each format really stores them."""
    if path.suffix == ".mp3":
        audio = mutagen.File(path)
        if audio.tags is None:
            audio.add_tags()
        for i, (kind, data) in enumerate(pictures):
            audio.tags.add(APIC(encoding=3, mime="image/png", type=kind, desc=str(i), data=data))
    elif path.suffix == ".m4a":
        audio = MP4(path)
        audio["covr"] = [MP4Cover(data, MP4Cover.FORMAT_PNG) for _, data in pictures]
    elif path.suffix == ".flac":
        audio = FLAC(path)
        for kind, data in pictures:
            audio.add_picture(picture(data, kind))
    else:
        audio = mutagen.File(path)
        audio["metadata_block_picture"] = [
            base64.b64encode(picture(data, kind).write()).decode("ascii") for kind, data in pictures
        ]
    audio.save()


def make_track(folder: Path, suffix: str) -> Path:
    if suffix != ".m4a":
        return write_audio(folder / f"song{suffix}")
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is needed to make an m4a")
    wav = write_audio(folder / "source.wav")
    target = folder / "song.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-c:a", "aac", str(target)], check=True)
    wav.unlink()
    return target


def colour_of(path: str) -> tuple[int, int, int]:
    with Image.open(path) as image:
        return image.convert("RGB").getpixel((5, 5))


def is_red(path: str) -> bool:
    r, g, b = colour_of(path)
    return r > 180 and g < 70 and b < 60


RED, BLUE = image_bytes((200, 40, 30)), image_bytes((20, 40, 200))


@pytest.mark.parametrize("suffix", [".mp3", ".m4a", ".flac", ".opus", ".ogg"])
def test_embedded_art(library, data_dir, suffix):
    track = make_track(library, suffix)
    embed(track, (3, RED))
    (library / "cover.png").write_bytes(BLUE)  # embedded art wins over the folder
    before = hashlib.sha1(track.read_bytes()).hexdigest()

    cover = extract_cover(track)

    assert cover is not None and cover.source == "embedded"
    assert (cover.width, cover.height) == (64, 64)
    assert is_red(cover.path)
    assert Path(cover.path) == data_dir / "cache" / cover.track_id / "cover.jpg"
    assert cover.sha1 == hashlib.sha1(Path(cover.path).read_bytes()).hexdigest()
    assert hashlib.sha1(track.read_bytes()).hexdigest() == before  # the library is only read


def test_front_cover_is_preferred(library):
    track = write_audio(library / "song.flac")
    embed(track, (4, BLUE), (3, RED))
    assert is_red(extract_cover(track).path)


def test_folder_art_order_and_case(library):
    track = write_audio(library / "song.wav")
    (library / "front.png").write_bytes(BLUE)
    (library / "Folder.JPG").write_bytes(image_bytes(kind="JPEG"))
    cover = extract_cover(track)
    assert cover is not None and cover.source == "folder" and is_red(cover.path)


def test_no_cover(library):
    assert extract_cover(write_audio(library / "song.flac")) is None
    assert extract_cover(library / "gone.mp3") is None


@pytest.mark.parametrize("suffix", [".mp3", ".flac", ".opus"])
def test_corrupt_embedded_art_falls_back_to_the_folder(library, suffix):
    track = write_audio(library / f"song{suffix}")
    embed(track, (3, b"not an image"))
    assert extract_cover(track) is None
    (library / "cover.png").write_bytes(RED)
    cover = extract_cover(track)
    assert cover is not None and cover.source == "folder"


def test_corrupt_things_never_raise(library):
    broken = library / "broken.flac"
    broken.write_bytes(b"fLaC" + b"\xff" * 200)
    junk_tag = write_audio(library / "junk.opus", seed=2)
    audio = mutagen.File(junk_tag)
    audio["metadata_block_picture"] = ["%%% not base64", base64.b64encode(b"short").decode()]
    audio.save()
    (library / "cover.jpg").write_bytes(RED[:40])  # truncated
    (library / "folder.jpg").write_bytes(b"")
    assert extract_cover(broken) is None
    assert extract_cover(junk_tag) is None


def test_large_transparent_art_is_shrunk_onto_black(library):
    track = write_audio(library / "song.flac")
    embed(track, (3, image_bytes((255, 0, 0, 0), (2000, 1000), mode="RGBA")))
    cover = extract_cover(track)
    assert (cover.width, cover.height) == (1024, 512)
    assert max(colour_of(cover.path)) < 8


def test_second_call_does_not_read_tags_again(library, monkeypatch):
    track = write_audio(library / "song.flac")
    embed(track, (3, RED))
    first = extract_cover(track)
    monkeypatch.setattr(mutagen, "File", lambda *a, **k: pytest.fail("redid the work"))
    assert extract_cover(track) == first


def test_many_threads_get_the_same_cover(library):
    track = write_audio(library / "song.flac")
    embed(track, (3, RED))
    with ThreadPoolExecutor(8) as pool:
        covers = list(pool.map(extract_cover, [track] * 32))
    assert all(c is not None and c == covers[0] for c in covers)


EPS = (
    b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 64 64\n%%EndComments\n"
    b"0 0 64 64 rectfill\nshowpage\n%%EOF\n"
)


def test_eps_is_refused_without_reaching_ghostscript(library, monkeypatch):
    with Image.open(io.BytesIO(EPS)) as image:
        assert image.format == "EPS"  # Pillow would take it if it were allowed
    calls = []
    monkeypatch.setattr(EpsImagePlugin, "Ghostscript", lambda *a, **k: calls.append(a))
    track = write_audio(library / "song.flac")
    embed(track, (3, EPS))
    (library / "cover.jpg").write_bytes(EPS)
    assert extract_cover(track) is None
    assert calls == []


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "GIF", "WEBP", "BMP", "TIFF"])
def test_allowed_image_formats(library, kind):
    track = write_audio(library / "song.flac")
    embed(track, (3, image_bytes((200, 40, 30), kind=kind)))
    assert is_red(extract_cover(track).path)


def test_mpo_from_a_phone_camera_still_opens(library):
    out = io.BytesIO()
    red = Image.new("RGB", (64, 64), (200, 40, 30))
    red.save(out, "MPO", save_all=True, append_images=[Image.new("RGB", (64, 64), "blue")])
    track = write_audio(library / "song.flac")
    embed(track, (3, out.getvalue()))
    assert is_red(extract_cover(track).path)


@pytest.mark.parametrize("unpad", [False, True])
def test_sloppy_base64_is_accepted(library, unpad):
    track = write_audio(library / "song.opus")
    block = picture(RED).write()
    block += b"\0" * ((1 - len(block)) % 3)  # make the encoding end in "="
    text = base64.b64encode(block).decode("ascii")
    assert text.endswith("=")
    if unpad:
        text = text.rstrip("=")
    audio = mutagen.File(track)
    audio["metadata_block_picture"] = ["\n ".join(text[i : i + 60] for i in range(0, len(text), 60))]
    audio.save()
    assert is_red(extract_cover(track).path)


def test_pictures_read_before_a_bad_tag_are_kept(library, monkeypatch):
    def pictures(audio):
        yield 3, RED
        raise ValueError("damaged tag")

    monkeypatch.setattr(dj.art.cover, "_tag_pictures", pictures)
    cover = extract_cover(write_audio(library / "song.flac"))
    assert cover is not None and cover.source == "embedded"


def test_huge_folder_art_is_never_read(library, monkeypatch):
    with open(library / "cover.jpg", "wb") as file:
        file.truncate(dj.art.cover.MAX_FOLDER_BYTES + 1)
    (library / "folder.png").write_bytes(RED)
    read, real = [], dj.art.cover.read_bytes
    monkeypatch.setattr(dj.art.cover, "read_bytes", lambda p: read.append(p) or real(p))
    assert extract_cover(write_audio(library / "song.flac")).source == "folder"
    assert library / "folder.png" in read and library / "cover.jpg" not in read
