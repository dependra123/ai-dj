import hashlib
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from art_helpers import image_bytes, write_audio
from PIL import Image

import dj.art
from dj.art import NO_TRACK, extract_cover, palette, write_report
from dj.art.analyse import Cluster, analyse, id_hue, roles
from dj.art.color import from_hex, guard, hue_deg, to_hex
from dj.contracts import CoverArt
from dj.files import os_path

FIXTURES = Path(__file__).resolve().parents[3] / "contracts" / "fixtures" / "covers"
ROLES = ["core", "edge", "glow", "accent", "shadow"]
CYAN = ["#5FD6E6", "#D8FBFF", "#7FE9F5", "#A9F3FF"]
ID = "3000000000000000"


def cover_for(library: Path, art: bytes, seed: int = 1) -> CoverArt:
    folder = library / str(seed)
    folder.mkdir()
    (folder / "cover.png").write_bytes(art)
    return extract_cover(write_audio(folder / "song.flac", seed))


def by_role(colors) -> dict:
    assert [c.role for c in colors] == ROLES
    for c in colors[:4]:
        assert c.oklab[0] >= 0.72
        assert from_hex(c.hex)[0] >= 0.72
    assert colors[4].oklab[0] <= 0.1801
    return {c.role: c for c in colors}


def hue_off(color, degrees: float) -> float:
    gap = abs(float(hue_deg(np.array(color.oklab))) - degrees) % 360
    return min(gap, 360 - gap)


def close(color, source_hex: str, hue: float = 4) -> bool:
    """Same hue as a colour in the cover (the guard may have changed its lightness)."""
    gap = abs(float(hue_deg(np.array(color.oklab))) - float(hue_deg(from_hex(source_hex))))
    return min(gap, 360 - gap) < hue


def test_warm_fixture(library):
    result, vibe = palette(cover_for(library, (FIXTURES / "a1a1a1a1a1a1a1a1.png").read_bytes()))
    c = by_role(result.colors)
    assert not result.is_monochrome
    assert close(c["core"], "#D9481C")
    assert close(c["edge"], "#F2A33A")
    assert close(c["glow"], "#F6E3C5")  # the only hue at least 40 degrees from the core
    assert close(c["accent"], "#7A2E14")
    assert close(c["shadow"], "#1B0E09", hue=8)
    assert vibe.warmth > 0.9 and vibe.contrast > 0.5


def test_purple_fixture(library):
    result, vibe = palette(cover_for(library, (FIXTURES / "b2b2b2b2b2b2b2b2.png").read_bytes()))
    c = by_role(result.colors)
    assert not result.is_monochrome
    assert close(c["core"], "#A020F0")
    assert close(c["edge"], "#FF3FA4")
    assert close(c["glow"], "#FF3FA4")  # the next hue at least 40 degrees from the purple
    assert close(c["accent"], "#4B2BD6")
    assert close(c["shadow"], "#2A0A4A")
    assert vibe.saturation > 0.7 and vibe.warmth < 0.2


def test_monochrome_fixture(library):
    cover = cover_for(library, (FIXTURES / "c3c3c3c3c3c3c3c3.png").read_bytes())
    result, vibe = palette(cover)
    c = by_role(result.colors)
    assert result.is_monochrome
    assert hue_off(c["core"], id_hue(cover.track_id)) < 2
    assert c["shadow"].hex == "#121212"
    assert vibe.saturation < 0.01 and vibe.warmth == 0


def test_no_cover_is_the_default_cyan_palette(library):
    result, _ = palette(None)
    assert [x.hex for x in result.colors] == [*CYAN, "#0B1E24"]
    assert result.track_id == NO_TRACK and not result.is_monochrome
    empty = CoverArt(track_id="ab" * 8, source="none", path=None, sha1=None, width=0, height=0)
    assert palette(empty)[0].track_id == "ab" * 8


def test_corrupt_cover_file_gives_the_default(library, data_dir):
    cover = cover_for(library, image_bytes())
    Path(cover.path).write_bytes(b"broken")
    result, _ = palette(cover)
    assert result.colors[0].hex == CYAN[0] and result.track_id == cover.track_id
    assert not (data_dir / "cache" / cover.track_id / "palette.json").exists()


def test_palette_json_is_cached_in_the_agreed_shape(library, data_dir, monkeypatch):
    cover = cover_for(library, image_bytes())
    first = palette(cover)
    path = data_dir / "cache" / cover.track_id / "palette.json"
    saved = json.loads(path.read_text())
    assert list(saved) == ["version", "palette", "vibe"]
    assert saved["version"] == dj.art.PALETTE_VERSION
    with monkeypatch.context() as patch:
        patch.setattr(dj.art, "analyse", lambda image, key: pytest.fail("redid the work"))
        assert palette(cover) == first
    path.write_text("{")  # damaged: worked out again
    assert palette(cover) == first


def test_a_new_cover_drops_the_old_palette(library, data_dir):
    cover = cover_for(library, image_bytes())
    palette(cover)
    folder = data_dir / "cache" / cover.track_id
    (folder / "cover.jpg").unlink()
    extract_cover(library / "1" / "song.flac")
    assert not (folder / "palette.json").exists()


def test_many_threads_get_the_same_palette(library):
    cover = cover_for(library, (FIXTURES / "a1a1a1a1a1a1a1a1.png").read_bytes())
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(palette, [cover] * 32))
    assert all(r == results[0] for r in results)


def blocks(*parts: tuple[str, int]) -> Image.Image:
    """Vertical stripes of flat colour, 128 px tall, widths adding to 128."""
    image = Image.new("RGB", (128, 128))
    x = 0
    for color, width in parts:
        image.paste(color, (x, 0, x + width, 128))
        x += width
    return image


def test_mostly_black_or_white_is_kept_as_shadow_or_edge():
    colors, mono, _ = analyse(blocks(("#000000", 100), ("#C02020", 28)), ID)
    assert not mono and by_role(colors)["shadow"].hex == "#000000"
    colors, mono, _ = analyse(blocks(("#FFFFFF", 100), ("#C02020", 28)), ID)
    c = by_role(colors)
    assert not mono and c["edge"].hex == "#FFFFFF" and close(c["core"], "#C02020")


def test_rim_stands_out_from_the_body():
    colors, _, _ = analyse(blocks(("#8A5A40", 64), ("#1A1010", 64)), ID)
    c = by_role(colors)
    assert c["edge"].oklab[0] - c["core"].oklab[0] > 0.1


GREYS = [("#8C8C8C", 64), ("#303030", 64)]


def test_same_id_same_tint_and_shared_covers_differ():
    first, mono, _ = analyse(blocks(*GREYS), ID)
    assert mono
    assert analyse(blocks(*GREYS), ID)[0] == first
    other = analyse(blocks(*GREYS), "c000000000000000")[0]
    assert all(a.hex != b.hex for a, b in zip(first[:4], other[:4], strict=True))
    assert first[4] == other[4]  # the shadow is the cover's own


def test_track_hues_are_stable_and_spread_round_the_wheel():
    assert id_hue("0000000000000000") == 0 and id_hue("4000000000000000") == 90
    ids = [hashlib.sha1(str(n).encode()).hexdigest()[:16] for n in range(1200)]
    counts = np.histogram([id_hue(i) for i in ids], bins=12, range=(0, 360))[0]
    assert counts.min() > 70 and counts.max() < 130


def test_tints_are_equally_vivid_at_every_hue():
    defaults = [from_hex(h) for h in CYAN]
    for step in range(72):
        colors = analyse(blocks(*GREYS), f"{step * 16**16 // 72:016x}")[0]
        c = by_role(colors)
        assert hue_off(c["core"], step * 5) < 2
        for colour, default in zip(colors[:4], defaults, strict=True):
            assert abs(float(np.hypot(*colour.oklab[1:])) - float(np.hypot(*default[1:]))) < 0.004
        assert np.linalg.norm(np.subtract(c["edge"].oklab, c["core"].oklab)) > 0.04


def test_cyan_is_reproduced_at_its_own_hue():
    cyan_id = f"{int(float(hue_deg(from_hex(CYAN[0]))) / 360 * 16**16):016x}"
    colors = analyse(blocks(*GREYS), cyan_id)[0]
    for colour, default in zip(colors[:4], CYAN, strict=True):
        assert np.linalg.norm(np.subtract(colour.oklab, from_hex(default))) < 0.005


RED = "#A8605A"  # clearly coloured, yet too little of it to get a cluster of its own


def small_red(pixels: int) -> Image.Image:
    """A grey gradient, like a black-and-white photo, with a few red pixels."""
    image = Image.linear_gradient("L").resize((128, 128)).convert("RGB")
    image.paste(RED, (0, 64, pixels, 65))
    return image


def test_a_little_red_on_black_and_white_gives_a_red_orb():
    # 0.5% of 128 x 128 is 82 pixels.
    red = float(hue_deg(from_hex(RED)))
    colors, mono, _ = analyse(small_red(90), ID)
    assert mono and hue_off(by_role(colors)["core"], red) < 2
    assert analyse(small_red(90), "c000000000000000")[0][:4] == colors[:4]
    colors, mono, _ = analyse(small_red(70), ID)
    assert mono and hue_off(by_role(colors)["core"], id_hue(ID)) < 2


def test_report(library, tmp_path, capsys):
    shutil.copy(FIXTURES / "a1a1a1a1a1a1a1a1.png", library / "cover.png")
    write_audio(library / "one.flac", 1)
    write_audio(library / "two.wav", 2)
    out = tmp_path / "out" / "palettes.html"
    write_report(library, out)
    page = out.read_text(encoding="utf-8")
    assert "one.flac" in page and "data:image/jpeg;base64," in page and "warmth" in page
    assert "2 folder covers" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        write_report(library / "nope", out)


def test_guard_holds_after_rounding_to_hex():
    for lightness in (0.0, 0.4, 0.72, 0.7201):
        for size in (0.0, 0.05, 0.15, 0.3):
            for angle in np.radians(np.arange(0, 360, 5)):
                lab = guard(np.array([lightness, size * np.cos(angle), size * np.sin(angle)]))
                assert lab[0] >= 0.72 and from_hex(to_hex(lab))[0] >= 0.72, (lightness, size, angle)


def test_a_small_near_white_cluster_is_not_dominant():
    # Nothing survives the near-black/white drop, so every cluster comes back; none is over 60%.
    pale = Cluster(np.array([0.97, 0.05, 0.02]), 0.5)
    deep = Cluster(np.array([0.10, -0.01, -0.045]), 0.5)
    colors, mono = roles([pale, deep], 0.0)
    assert not mono and close(by_role(colors)["core"], to_hex(pale.lab), hue=8)


def test_report_past_260_characters(tmp_path):
    deep = tmp_path.joinpath(*["a long folder name for the report " + str(i) * 20 for i in range(5)])
    os.makedirs(os_path(deep))
    assert len(str(deep)) > 260
    shutil.move(write_audio(tmp_path / "song.flac"), os_path(deep / "song.flac"))
    out = deep / "out" / "palettes.html"
    write_report(deep, out)
    with open(os_path(out), encoding="utf-8") as file:
        assert "song.flac" in file.read()
    write_report(deep / "song.flac", out)
