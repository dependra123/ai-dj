# Job D handoff: cover art and palette

## Works
- `extract_cover`: embedded art (mp3, m4a, flac, opus, ogg; front cover first), then cover/folder/front .jpg/.png, else None. A bad picture moves on to the next one.
- `palette` (PALETTE_VERSION 3): docs/VISUALIZER.md "Palette" and "Vibe". None or an unreadable cover gives the default cyan palette.
- The contrast guard covers core, edge, glow and accent, and holds for the 8-bit hex.
- Only JPEG (incl. MPO), PNG, GIF, WEBP, BMP and TIFF art is opened; folder art over 50 MB is skipped.
- Cache per track id: cover.jpg (max 1024 px), cover.json (source, size, sha1) and palette.json, exactly `{version, palette, vibe}`. Thread safe. A repeat call measured about 7 ms per track.
- `python -m dj palette <file|folder>` writes out/palettes.html.
- Test audio: 20 of 20 songs have an embedded cover (0 folder, 0 none). 11 are monochrome, so each gets its own tint.

## For the server and viz
- `palette(None)` returns `track_id` "0000000000000000" (`dj.art.NO_TRACK`); set the real id if it matters. Nothing is cached for tracks without a cover, so there is no palette.json to read for them.

## Choices where the spec was open
- The spec wins over the hand-picked fixture palettes (WAVE1-NOTES). Warm fixture: edge is #F2A33A (guarded), not the cream; the cream is the glow.
- If edge would look the same as core (OKLab distance under 0.04), its L is raised by up to 0.12 so the rim shows.
- Monochrome tint: chroma is kept and L moves only as far as a hue needs (core lowest L 0.78, at blue), never under 0.72. All four roles turn by the same angle; shadow stays the cover's darkest cluster.
- "Dominant hue" of the coloured pixels: the busiest 30 degree window, weighted by chroma. Otherwise hue = track id / 16^16 of a turn.
- A near-black or near-white cluster over 60% is kept as shadow or edge and left out of the core/glow ranking.
- Glow needs a second colour with chroma of at least 0.04, so grey noise can't set a hue.
- Warmth counts pixels with OKLab hue 10 to 115 degrees and chroma over 0.02. Texture is the share of Sobel edges stronger than a 0.1 L step.
- Default vibe: brightness 0.5, saturation 0.5, warmth 0, contrast 0.5, texture 0.3.

## Test
`uv run pytest tests/art` (in engine/); the m4a test needs ffmpeg. Then `uv run python -m dj palette <DJ_TEST_AUDIO>`.

## Known issues
- A cached cover is not re-checked: changing folder art later needs that track's cache folder deleted.
- ICC profiles (such as Display P3) are not converted to sRGB.
- Id hues are spread evenly but can land close together (test tracks 12 and 14; 09 and 15).
- A tint keeps the cyan's lightness, so red reads as pink-red (track 16).
- Very small details can set the core colour (track 19: red lights, 1% of the cover).

## Awaiting
The user's verdict on out/palettes.html.
