# Job D: Cover art and palette

You are job D (Cover art) on branch job/d-art. Read prompts/jobs/every-job.md, then only docs/CONTRACTS.md section 1, docs/VISUALIZER.md "Palette" and "Vibe".
You own engine/dj/art/ and engine/tests/art/.
1. extract_cover(path): embedded art via mutagen (ID3 APIC, MP4 covr, FLAC/Vorbis pictures; prefer front cover), else cover/folder/front .jpg/.png in the same folder, else None. Save to cache as cover.jpg (max 1024 px).
2. palette(cover) -> (Palette, Vibe) exactly as docs/VISUALIZER.md specifies: k-means k=6 in OKLab on a 128 px downscale, roles core/edge/glow/accent/shadow, contrast guard, monochrome rule, default cyan palette when there's no cover.
3. Vibe: brightness, saturation, warmth, contrast, texture (edge density) in 0..1.
4. CLI `python -m dj palette <file>` writes `out/palettes.html`: each cover beside its 5 swatches with roles and vibe numbers, for eyeballing.
Done when: palettes.html for the 20 test songs looks right to me, and the 3 fixture covers give the expected roles in tests.
