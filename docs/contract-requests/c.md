# Contract requests from job C (brain)

## Lead decisions
1. `PlannedTransition.from_id` stays required. The opener has `from_id == to_id`, `bars = 0`, `out_at_s = 0`.
2. The lead will wire `match-playlist` to `dj.brain.cli.match_command(args.playlist)` in `__main__.py`.
   It prints the three lists and writes `out/missing.csv`.
3. The lead accepted the extra columns `tracks.sample_rate, added_at, size` and
   `playlist_items.confirmed_id, rejected_ids`.

## Open
4. `energy_per_bar` is scaled within each track, so it can't rank songs. The brain ranks
   by a mix of that mean, `loudness_lufs` and BPM. An absolute `energy` field from job A would be better.
5. Nothing says who marks a request as hype (`LanRequestBody` has no field). `add_request` takes `hype=False`.
