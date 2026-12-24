# Job C: Brain

You are job C (Brain) on branch job/c-brain. Read prompts/jobs/every-job.md, then only docs/CONTRACTS.md sections 1 to 3.
You own engine/dj/brain/ and engine/tests/brain/.
1. Library: SQLite schema from CONTRACTS section 2 with migrations. scan(folder) finds audio, reads tags with mutagen, computes TrackId, upserts, removes rows for deleted files.
2. Playlist import: ytmusicapi get_playlist(id) for title, artists, album, duration, order. Metadata only. Accept a playlist URL or id. Unauthenticated first; if a private playlist needs auth, write a contract request describing it and stop that part.
3. Matcher: normalize (lowercase, strip "feat.", brackets, "explicit", "remaster"), rapidfuzz on "artist - title", duration within 4 s boosts. Output matched / fuzzy (score 75-89, needs my OK) / missing. CLI `python -m dj match-playlist <url>` prints all three lists and writes `out/missing.csv`.
4. SetBuilder.next(state): score candidates by playlist membership and order, BPM gap (prefer <= 8%), Camelot compatibility, energy arc (warm-up 20 min, peak, cool-down), not played in last 2 hours, requests first. Return PlannedTransition with a reason.
5. ChaosDial.decide(ctx): gates, energy check, dice, top-3 pick, no repeat, Go crazy override, hype requests, exactly as docs/PLAN.md "When it goes wild". Log every decision.
Done when: from my real playlist and library it prints a 1-hour set with reasons, and the matcher report is correct on 20 spot checks.
