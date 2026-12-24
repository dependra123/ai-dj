# TODO (state at Wed Dec 23, 2026, about 21:00)
A fresh session starts here. `docs/MORNING.md` is what the user reads; this file is the lead's work list.

## Check first (may have stopped when the session was cleared)
1. ~~Job H~~ merged at a8b4f20 (8/8, review clean). Left: the user to hear the weak line ends (MORNING); `mixplan` should use `dj.engine.lines` (`docs/contract-requests/h.md`, with `entering=True`); log a swallowed error in `planner.weak_ends`; re-time line-ups on an idle PC.
2. **Better voices for the 32 older songs**: was running. From `engine/`: `PYTHONUTF8=1 uv run --no-sync python -m dj.analysis.voices > ../logs/voices_all.log 2>&1` (background; skips finished songs; about 4 min a song, uses the graphics card, about 11 GB of memory).
3. **The hourly loop** was session-only. Only restart it if the user asks (their "I'm asleep, keep building" message).

## Decided by the user (Dec 23, about 21:04), to build
1. Chaos 3: a trick about every second mix, never the same trick twice in a row. With job H's code, after its review.
2. Chaos 0 is safe every time: a favourite with a wild move does not play by itself, only when picked by hand. With job N, before merge (today it does play).
3. After a hand-picked favourite the set carries on from where it was, no restart (read as: resumes by itself; today it stays paused). Job N.
4. Better voice for new songs: starts by itself after 5 minutes without music, stops the moment music starts. New work (voices + server).

## New request (Dec 23, about 21:25): record button, "do it right", later
MP4 of the visuals with the song. Not a quick Sonnet job: engine, server, contracts and app all change.
- Audio: the engine copies only its own mix to a WAV on a writer thread (nothing new in the callback: no disk, no locks). No system/loopback capture (hard rule).
- Video: record the visualizer canvas in the app (Electron 45 MediaRecorder; check H.264 MP4 and the frame rate on this AMD card).
- Join with ffmpeg, lined up on the engine's sample clock; "done when" includes a sync check by ear and by measurement, a long take, and no dropouts while recording.
- ffmpeg is on this PC but must also ship with the installer (job K; check the licence).
- Order: after job H and favourites are merged (same files). User chose: visuals only (no app controls), 1080p.

## Overnight (the user is asleep from about 21:35, Dec 23)
Keep building; hourly cron in this session. Astra for new jobs, fixes, reviews after 2:56 AM, Claude before. Push only passed stages. Running at 21:35: voices for the 32 songs, (done: wild mix = sample 17, reviewed, fixed, sent to phone).

## Next, in order
1. Job H: independent review (`dj-reviewer` with `model: opus`, or Astra), merge main in, `pwsh scripts/check.ps1`, merge `--no-ff` with the gate result in the message, publish (`bash out/publish.sh push "<message>"`; never push `main`).
2. Connect pre-planned mixes to the live engine: `docs/handoff/m.md` "Live integration" (check step 4 against H's `planner.py`), and `docs/contract-requests/m.md` (MixRecipe.settings description in contracts + codegen).
3. Connect favourites: branch `job/n-favourites` at b92891a, fixes done (39 pytest, 8 vitest). Apply `docs/contract-requests/n-hooks.patch` (place live.py hunks by function name), do "Must fix when placing" and sections 4 and 5 in `docs/contract-requests/n.md`, check.ps1, merge, publish.
4. Move the 29 songs of the `AI DJ set 2` folder (in the user profile) into `test_audio` once H is done and the app is closed (no name clashes, checked). Then run the voices command again to publish their voices.
5. Plan all pairs over several nights: `python -m dj plan-mixes` (about 15 hours; after items 2 and 4).
6. Make a mix with the new voices and send it to the user's phone, with a separate fresh-eyes review first.
7. Job J (AI bridges) on Astra first, then job K (installer). Specs in `prompts/jobs/`.

## Smaller
- `analyze`, `stems`, `plan-mixes`: per-song or per-pair lines to `logs/`, short summary on screen.
- Hot In Herre's phrase grid looks 2 bars early. Job V fix-soon: a same-size damaged stem doesn't fall back to Demucs until restart (`engine/dj/engine/tracks.py`).
- Match brightness and bass between songs (send the user a sample first).

## Waiting on the user
- The questions and listening list in `docs/MORNING.md` under "Needs you".
- RTK is installed and starts working after restarting Claude Code from a new terminal.
