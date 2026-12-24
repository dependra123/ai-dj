# TODO (state at Thu Dec 24, 2026)
A fresh session starts here. `docs/MORNING.md` is what the user reads; this file is the lead's work list.

## Overnight Dec 24 (user asleep, said "keep building")
- Hourly check is on (session-only). After a usage limit, resume after the reset; restart a stopped Astra job from its worktree (`codex exec`, prompts in `logs/astra/`).
- Order: finish what is running, then the list under "Next, in order". Then check everything (`check.ps1`, fresh review of what was built, fix real bugs). Then add improvement ideas to this file, most useful first, and build the small safe ones on their own branches.
- Do not merge what needs the user's OK (Astra jobs: listen, port, smoke; lyrics-viz; idea branches). Do not install or download anything new. Do not delete files.
- Morning: tell the user what was done and what is needed from them (`docs/MORNING.md`).

## Incident Dec 24 01:35 (tell the user first in the morning)
- A reviewer agent's probe overwrote the real `dj.db`. Lost: imported playlists, play history, requests, decision log (whatever was there). Rebuilt by scan: 61 songs, analysis and stems flags. Damaged file kept as `dj.db.broken-20261224` in the data folder.
- Idea 1, build first: in `dj/config.py` never use the real data folder under pytest.
- Done: 61 song names had track numbers removed (`logs/song_renames.txt`).

## Running now
- **smoke** (Astra): smoke and ink visualizer with kinetic lyrics, `.worktrees/smoke`, `job/smoke`. Step 1 is a plan in `docs/handoff/smoke.md`; stop for the user's OK before code. `job/lyrics-viz` stays unmerged (the user disliked its look).
- **listen** (Astra): listening lab in `tools/listen/`, `.worktrees/listen`, `job/listen`.
- **port** (Astra): step 1 done (`.worktrees/port/docs/handoff/port.md`, committed on `job/port`); check running. Waits for the user's OK. The list is not yet checked against the hand-made scripts in `out/` (access restricted).
- 02:40: voices done, 60 of 61 (Yeah! keeps the Demucs stems: the new voice drops out at 232 s; user to listen, then `voices --accept` if fine). Auto-voices on `job/auto-voices`: check running, then merge. Then `python -m dj plan-mixes`. Reviewer listed names in the separator models folder (read-denied), opened nothing: tell the user.
- 03:00: auto-voices merged and published. `plan-mixes --workers 2` running (`logs/plan_mixes.log`, about 15 h; rerun to resume). Port: most ported moves find no spot on their own pairs, builder on it.
- 04:00: main 8/8. Smoke review fixes committed on `job/smoke`. All that is left running: `plan-mixes`.
- C: 13 GB free: make no new worktrees, delete nothing.
- Voices run for the 29 new songs: `logs/voices_all.log`. Command, from `engine/`: `PYTHONUTF8=1 uv run --no-sync python -m dj.analysis.voices` (about 4 min a song, graphics card, about 11 GB of memory).
- User asked (Dec 24): remove the track-number prefixes from song file names in `test_audio` once the voices run is done, then `python -m dj scan`.

## Next, in order
1. **Planned mixes:** done, merged and published (Dec 24). Plans on disk are stale: re-run `plan-mixes` (item 5).
2. **Gemini lyric tagging** (job P on `job/p-brain`): review, 3 test songs (show tags and tokens), full run, `pair-lyrics`, show the top 10 before any use. `.env` is set.
3. **Favourites** (`job/n-favourites`, b92891a): apply `docs/contract-requests/n-hooks.patch` (place live.py hunks by function name), do "Must fix when placing" and sections 4 and 5 in `docs/contract-requests/n.md`, check, merge, publish.
4. **Better voice for new songs:** starts by itself after 5 minutes without music, stops the moment music starts.
5. **Plan all pairs** over several nights: `python -m dj plan-mixes` (about 15 hours; after 1 and 3; old plans are stale).
6. Mix with the new voices, fresh-eyes review, then send to the user's phone.
7. **Record button:** MP4 of the visuals with the song, visuals only, 1080p. Engine writes its own mix to WAV on a writer thread (nothing new in the callback, no loopback capture); canvas recorded with MediaRecorder; joined with ffmpeg on the engine's sample clock. Done when sync is checked by ear and measurement, a long take has no dropouts. ffmpeg must ship with the installer (check licence).
8. **AI bridges** (job J), then the **installer** (job K). Specs in `prompts/jobs/`.
9. **Set brain live pick and requests** (job P steps 3 and 4), after 1 and 3. Downloads (Qwen3-8B, llama.cpp Vulkan) need the user's OK.

## Waiting on the user
- The smoke visualizer plan (`job/smoke`). Do not merge `job/lyrics-viz`.
- OK on the port list before any code.
- The questions and listening list in `docs/MORNING.md` under "Needs you".

## Decisions to build from (Dec 23)
- Chaos 3: a trick about every second mix, never the same twice in a row (in job H, done).
- Chaos 0 is safe every time: a favourite with a wild move plays only when picked by hand (with favourites).
- After a hand-picked favourite the set resumes by itself (with favourites).

## Rules for Astra jobs
- The user said to start them through the Astra MCP tool; none is connected, so they OK'd `codex exec` (sandbox on).
- The lead does not do the job's work. Commits only on its branch, never pushes or merges. No polling loop; read the handoff and diff summary only. Then check owned paths, `check.ps1`, 5-line report. Nothing merges until the user says. At most 2 at once.
- Before a job: C: needs 30 GB free. If under, list the oldest files in `out/` by size and ask.

## Improvement ideas (most useful first)
1. Tests and probes can never reach the real data folder: built, `idea/test-db-guard` (full check still to run).
2. Daily backup of `dj.db` (lost tonight, nothing to restore from): `idea/db-backup`.
3. Live lyric events from the engine, so smoke lyrics show on real songs (needs contracts and engine work).
4. A button for smoke or orb, and the flash setting (UI).
5. Pair lyrics in smaller batches: one request for 61 songs returns only about 4 pairings.
6. Faster checks: pytest takes 16 to 18 min. Running it in parallel needs a new package: ask the user.
7. Log the swallowed error in `planner.weak_ends`: `idea/weak-ends-log`.
8. Phrase grid fix for Hot In Herre (2 bars early); `mixplan` to use `dj.engine.lines`.

## Smaller
- Job H leftovers: user to hear the weak line ends; `mixplan` should use `dj.engine.lines` (`docs/contract-requests/h.md`, `entering=True`); log the swallowed error in `planner.weak_ends`; re-time line-ups on an idle PC.
- `analyze`, `stems`, `plan-mixes`: per-song or per-pair lines to `logs/`, short summary on screen.
- Hot In Herre's phrase grid looks 2 bars early. A same-size damaged stem doesn't fall back to Demucs until restart (`engine/dj/engine/tracks.py`).
- Match brightness and bass between songs (send the user a sample first).
- Hourly loop only if the user asks. They may want to replace the Kimi and Gemini keys, since both were pasted in chat.
