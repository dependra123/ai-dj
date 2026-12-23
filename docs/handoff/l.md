# Job L: effects bank

## Works
- `python -m sa3.batch jobs.json --threads 4` loads each model once, below-normal priority.
- `FxBank.build` (one batch process, 4 threads, resumable: run it again after a stop), `pick`, `audition`.
- 9 effect kinds + `drum_bridge`; no air horns. 28-clip trial bank: 28 kept, 0 rejected.
- `pick` returns a ready file (stretched, keyed, 8 dB under the bank level); put `hit_at_s` on the downbeat.

## A bank built before the review fixes (BANK_VERSION 1)
Run the build again. It re-measures the files in `raw/` without generating them again (28 clips: 13 s).
Until then `pick` finds nothing in that bank.

## Full overnight build
    cd engine; uv run python -m dj fxbank build     # 204 clips, about 1 GB
    uv run python -m dj fxbank audition             # out/fxbank.html
About 1 hour: 55 min generation + 4 min measuring, timed while job H's stem pass was running.
On main it finds `tools/sa3/.venv` itself; in a worktree set `SA3_PYTHON` to that python.exe.
Trial bank: `python -m dj.ai.fxbank build --small` (8 min measured). Log: `<bank>/build.log`.

## Differences from the spec
- One generator with 4 threads, not 2 at a time (shared PC).
- Stable Audio clamps its output at full scale; we keep the unclamped output and turn it down.
- Drum grids are re-fitted to the attacks: beat_this was up to 35 ms out on generated clips.
- Stretch limits 0.75-1.5 (drums 0.84-1.18). A one-shot too short to fill the bars keeps its own speed.
- Drums also fit at double or half the asked BPM (75 finds 140-150 clips), after straight matches.
- Drums are stretched with Rubber Band's faster engine, its fixed delay removed: the finer one drifted
  12-18 ms in 4 bars. Re-pitched drums are resampled first.
- Pitched means one note holds 60% of the clip's energy. `melodic_bridge` always counts as pitched.
- `pick` rounds the BPM to 0.01. `renders/` is capped at 500 MB; renders used in the last 30 min stay.
- Pitched clips shift to the target's Camelot number or a neighbour (at most 3 semitones).

## Test
    cd engine; uv run pytest tests/ai/fxbank        # synthetic audio, no model
Trial bank page: `out/fxbank.html` in worktree l.

## Known issues
- **No clip has been listened to.** Kinds are only what the prompt asked for: a "scratch" may not be one.
- "Pitched" is still a measurement, not a listen: all 28 trial clips now come out unpitched.
- A narrow, fast-fading glide (60 to 40 Hz, gone in half a second) still counts as a note.
- Re-pitched drums at the far end of the stretch can smear a quiet hit by up to 17 ms (bar timing holds).
- Half time needs a clip with twice the bars, so the 28-clip bank has at most 2 bars at 75 BPM.
- A sweep's hit is the top of a swell, good to about 25-100 ms; other kinds are within 10 ms.
- Riser hit = where the sound stops; a riser ending in a boom would put the hit after the boom.
- `melodic_bridge` has no default prompts.
- Contract changes wanted: `docs/contract-requests/l.md` (drop `horn`, add `rewind`, `glitch`).
- Drum clip analyses also land in the data folder's `cache/` beside the songs'.
