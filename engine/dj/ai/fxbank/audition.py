"""One HTML page with a player and the numbers for every clip."""

from __future__ import annotations

import html
import os
from pathlib import Path

from dj.ai.fxbank import store

_STYLE = """
body{background:#0b0d10;color:#d7dde5;font:14px system-ui,sans-serif;margin:24px}
h2{margin:28px 0 6px;font-size:16px} table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid #222a33;padding:5px 10px;text-align:left;vertical-align:middle}
th{color:#8894a3;font-weight:500} audio{height:30px;width:260px} .why{color:#e0a15a} small{color:#8894a3}
"""


def _player(audio: str, page: Path) -> str:
    try:
        link = Path(os.path.relpath(audio, page.parent)).as_posix()
    except ValueError:  # another drive
        link = Path(audio).as_uri()
    return f'<audio controls preload="none" src="{html.escape(link, quote=True)}"></audio>'


def write_page(bank: Path, out_html: Path) -> int:
    """Returns how many clips are on the page."""
    clips = store.load_index(bank)
    parts = [
        "<!doctype html><meta charset=utf-8><title>FX bank</title>",
        f"<style>{_STYLE}</style><h1>Effects bank</h1>",
        f"<p>{len(clips)} clips in {html.escape(str(bank))}. Nothing plays on its own. "
        "Clips are stored at about -14 LUFS; in a mix they are played 8 dB quieter. "
        "<small>Hit = the point put on the downbeat.</small></p>",
    ]
    for kind in sorted({c.kind for c in clips}):
        parts.append(f"<h2>{html.escape(kind)}</h2><table><tr><th>listen</th><th>id</th><th>length</th>"
                     "<th>hit</th><th>LUFS</th><th>pitched</th><th>BPM</th><th>prompt</th></tr>")
        for c in (c for c in clips if c.kind == kind):
            parts.append(
                f"<tr><td>{_player(c.path, out_html)}</td><td>{html.escape(c.id)}</td>"
                f"<td>{c.duration_s:.2f} s</td><td>{c.hit_at_s:.3f} s</td><td>{c.lufs:.1f}</td>"
                f"<td>{html.escape(c.camelot or 'yes') if c.pitched else 'no'}</td>"
                f"<td>{'' if c.bpm is None else f'{c.bpm:.1f}'}</td>"
                f"<td><small>{html.escape(c.prompt)}</small></td></tr>")
        parts.append("</table>")
    rejected = store.read_json(bank / "rejected.json") or {}
    if rejected:
        parts.append("<h2>Rejected</h2><p><small>Not in the bank. Listen to check the rejection was fair."
                     "</small></p><table><tr><th>listen</th><th>id</th><th>why</th></tr>")
        for name, info in sorted(rejected.items()):
            raw = str(bank / "raw" / f"{name}.wav")  # not info["raw"]: the bank may have moved
            parts.append(f"<tr><td>{_player(raw, out_html)}</td><td>{html.escape(name)}</td>"
                         f"<td class=why>{html.escape(info['reason'])}</td></tr>")
        parts.append("</table>")
    store.write_text(out_html, "\n".join(parts))
    return len(clips)
