"""out/palettes.html: each cover beside its swatches and vibe numbers, for eyeballing."""

from __future__ import annotations

import base64
import html
import io
import os
from collections import Counter
from pathlib import Path

from PIL import Image

from dj.files import iter_audio_files, os_path

_PAGE = """<!doctype html>
<meta charset="utf-8">
<title>Palettes</title>
<style>
body {{ margin: 24px; background: #07080B; color: #E8EAF0; font: 14px/1.4 system-ui, sans-serif; }}
h1 {{ font-size: 20px; }}
p {{ color: #8B90A0; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(620px, 1fr)); gap: 12px; }}
.card {{ display: flex; gap: 14px; background: #0E1015; border: 1px solid #232734; border-radius: 14px;
  padding: 12px; }}
.cover {{ width: 160px; height: 160px; object-fit: contain; border-radius: 8px; flex: none;
  display: grid; place-items: center; background: #151821; color: #8B90A0; }}
h2 {{ font-size: 14px; margin: 0 0 8px; overflow-wrap: anywhere; }}
.swatches {{ display: flex; gap: 8px; }}
.swatch {{ width: 76px; text-align: center; font-size: 12px; }}
.swatch div {{ height: 56px; border-radius: 8px; border: 1px solid #232734; margin-bottom: 4px; }}
.swatch span {{ display: block; color: #8B90A0; font-family: ui-monospace, monospace; }}
.vibe {{ margin-top: 8px; color: #8B90A0; font-variant-numeric: tabular-nums; }}
</style>
<h1>Cover palettes</h1>
<p>{summary}</p>
<div class="grid">
{cards}
</div>
"""


def _thumbnail(path: str) -> str:
    with Image.open(os_path(Path(path))) as image:
        image.thumbnail((320, 320))
        out = io.BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def write_report(target: Path, out_html: Path) -> None:
    """Covers beside their swatches, for `python -m dj palette <file|folder>`."""
    from dj.art import extract_cover, palette  # here to avoid an import cycle

    if os.path.isdir(os_path(target)):
        files = list(iter_audio_files(target))
    elif os.path.isfile(os_path(target)):
        files = [target]
    else:
        raise SystemExit(f"No such file or folder: {target}")

    cards = []
    sources: Counter[str] = Counter()
    for file in files:
        cover = extract_cover(file)
        colors, mood = palette(cover)
        sources[cover.source if cover else "none"] += 1

        picture = '<div class="cover">no cover</div>'
        if cover and cover.path:
            picture = f'<img class="cover" alt="" src="{_thumbnail(cover.path)}">'
        swatches = "".join(
            f'<div class="swatch"><div style="background:{c.hex}"></div>{c.role}'
            f"<span>{c.hex}</span><span>L {c.oklab[0]:.2f} w {c.weight:.2f}</span></div>"
            for c in colors.colors
        )
        numbers = " &nbsp; ".join(f"{name} {value:.2f}" for name, value in mood.model_dump().items())
        where = f"{cover.source} {cover.width}x{cover.height}" if cover else "default palette"
        if colors.is_monochrome:
            where += ", monochrome"
        cards.append(
            f'<div class="card">{picture}<div><h2>{html.escape(file.name)}</h2>'
            f'<div class="swatches">{swatches}</div>'
            f'<div class="vibe">{numbers}<br>{where}</div></div></div>'
        )

    summary = (
        f"{len(files)} tracks: {sources['embedded']} embedded covers, "
        f"{sources['folder']} folder covers, {sources['none']} without a cover."
    )
    os.makedirs(os_path(out_html.parent), exist_ok=True)
    with open(os_path(out_html), "w", encoding="utf-8") as page:
        page.write(_PAGE.format(summary=summary, cards="\n".join(cards)))
    print(summary)
    print(out_html)
