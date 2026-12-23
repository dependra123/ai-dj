# Job A: analysis (review findings fixed; analysis version 2)

## Works
- `analyze`, `waveform`, `loudness`, `load_cached`, `set_grid_override` per CONTRACTS, cached per track id. `stems.py` is job H's stub.
- `analyze_many(paths, force=False, workers=4, quiet=False) -> list[Result]`: at most 4 workers, overlapping calls queue.
- 20/20 test songs analyse (138 s with 4 workers), second run 0.14 s.
- Old version 1 entries are recomputed; a saved grid override survives if its index still exists.
## For the lead
- Wire `analyze_many` into `__main__.py` `analyze` (`iter_audio_files` for a folder; exit 1 if any result has `error`).
- `set_grid_override(track_id, offset_s, downbeat_index)`: `offset_s` is the total shift from the detected grid.
  `downbeat_index` indexes the detected beats. A beat nudged just before zero is clamped, not dropped, so the
  UI's index is the same number and needs no translation. Only an offset more than half a beat past the start
  drops beats; the index still counts detected beats then.
- It raises `ValueError` for a bad index and `TimeoutError` for a stuck lock. Job E's `/grid` only catches
  `LookupError`, so a bad index is a 500 there until `ValueError` maps to 422.

## Choices
- Phrases are backfilled into the intro on the 8-bar phase of the first strong downbeat (lead: review 11 rejected).
- 3/4 is not detected: a near-tied bar vote gives `bpm_confidence` under 0.3.
- Tempo changes: no tempo map. Detected beats are kept, isolated gaps filled, confidence low.
- Surround: LFE left out for known layouts, unknown layouts are downmixed. Gain is capped at +12 dB, 0 if silent.
- Two processes analysing the same new track both do the work; the first to finish wins. The lock only covers
  the final write, so a nudge never waits for a model.

## Heuristic or unproven
- Vocal spans (confidence 0.3), sections, hook labels and key: not checked by ear or against a reference.
- 3/4, tempo changes and surround are tested with synthetic input only, not real recordings.
- Version 2 moved two songs: 05 gained an intro bar (phrase at 0.0); 15's phrases moved mostly one bar earlier
  because its downbeat at 0.0 is no longer lost. Check 15 by ear.

## Doubtful grids (check by ear)
- 12 So Easy: bar position flips between parts of the song (confidence 0.59); 70 may be felt as 140.
- 18 Going Bad: around bars 40-56 the downbeat looks 1 beat late.
- 05 ends on a phrase point 14 ms before the end of the file (was so before); mixers should skip empty phrases.
- Octave: 05 (131), 08 (134) were doubled from half-time; 17 (159.6) might be felt as 80.
## Test
    uv run pytest tests/analysis                        # fake beat model
    DJ_TEST_MODELS=1 uv run pytest tests/analysis       # real beat_this: click fixture and workers
- The bar a manual fix names also starts the 8-bar phrases. 15 VOGUE needs that: its automatic phrases start a bar early.
