# QA gates (the lead runs these; paste "run gate N" into Claude Code)

Every gate: `pwsh scripts/check.ps1` green first. Write the result to `docs/qa/gate-<n>.md` (pass/fail per line, numbers, what I need to listen to or look at). Don't mark a line passed that you didn't run.

## Gate 0: scaffold
- `npm run dev:mock` opens the dark frameless window, placeholder orb moves, palette cycles every 20 s.
- `app.getGPUFeatureStatus()` reports WebGL2 hardware accelerated.
- `uv run python -m dj serve --port 0 --token t` prints `READY <port>`; `/state` answers 401 without the token.
- `npm run codegen` makes no diff. Banned-code scan passes.

## Per job (at merge)
- Diff touches only owned paths. Handoff file exists and is honest about stubs.
- The job's "done when" from prompts/jobs/<letter>.md, re-run by you, not taken from the handoff.

## Gate 1: analysis (job A)
- 20 test songs analysed; table of BPM, key, first downbeat. I spot-check 5 BPMs against a tap tempo.
- Click fixture: 120.0 BPM, downbeats within 10 ms. Second run uses cache (under 2 s total).

## Gate 2: blend (jobs A + B)
- `out/blend_test.wav` between two songs 5 to 12% apart in BPM. Listening checklist for me: no flam on the kicks during overlap, bass never doubled, A leaves before its next vocal line, B's tempo ramp is smooth, levels even.

## Gate 3: live app (wave 1 merged)
- 30 minutes unattended on test_audio: 0 underruns in the engine log, no clicks in a recording of the output.
- Engine CPU under 25% while playing (analysis not running). App GPU memory flat over 30 minutes.
- Sync: 120 BPM click track, record screen + audio with OBS at 60 fps, beat flash within ±20 ms of the click on 10 samples. Report the offsets.
- Visual: screenshot with no cover next to docs/visualizer-reference.png (same feel: thin bright lines, cloudy fill, soft bloom, dark teal fog). Screenshots for 3 real covers with their palettes. Palette change lands within 1 beat of the transition midpoint.
- FPS at 2560x1440 High: average and 1% low over 5 minutes; no frame over 33 ms.
- Every UI control works against the real engine. Phone on Wi-Fi can request a song.

## Gate 4: brain (job C)
- 1-hour set from my playlist with reasons. I mark picks I'd skip: must be fewer than 3.
- Matcher: missing.csv lists every playlist track not in my folder; 20 spot checks correct.

## Gate 5: wild (jobs H, I, L, M, N)
- 45-minute session at chaos 3: log shows gates and dice for every transition; at least 9 of 10 wild moves on the beat by grid check; no trick twice in a row.
- out/moves/*.wav signed off by me. Each wild visual fires within 1 frame of its audio.
- Effects bank (job L): `out/fxbank.html` lets me audition every clip; risers and impacts land their hit on the downbeat within 10 ms at 3 different BPMs; bank build time and clip count logged.
- No vocal cut lands inside a word in the logged session.
- Pre-planned mixes: live output matches the offline render, and I like at least 7 of 10.
- A favourite replays the same audio after a restart. A thumbs down never plays again.
- With no pre-planned mix ready, the music carries on with a live or clean transition.

## Gate 6: requests
- A friend requests from a phone; it plays within 3 songs. LAN listener has no control routes (scan its route list).

## Gate 7: AI (job J)
- A bridge at the right BPM and key, no gap, in a live session. Generation time per bridge logged. If acestep.cpp misses its deadline or won't run on the GPU, a bank bridge plays instead; if none fits, the hard cut plays.

## Gate 8: package (job K)
- Installer on a fresh Windows user account: Start menu launch, plays a set, no console window, engine exits when the app closes.

## Always
- Grep the repo for downloaders and stream capture: must be empty.
- No secrets or my library paths committed (`engine/.env` stays ignored).
