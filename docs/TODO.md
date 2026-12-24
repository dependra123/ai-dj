# TODO (state at Thu Dec 24, 2026)
A fresh session starts here. `docs/MORNING.md` is what the user reads; this file is the lead's work list.

## Running now
- **listen** (Astra): listening lab in `tools/listen/`, `.worktrees/listen`, `job/listen`.
- **port** (Astra): step 1 done (`.worktrees/port/docs/handoff/port.md`, committed on `job/port`); check running. Waits for the user's OK. The list is not yet checked against the hand-made scripts in `out/` (access restricted).
- Second review of planned mixes (Claude, Opus) and Gemini lyric tagging (Claude, Sonnet).
- Voices run for the 29 new songs: `logs/voices_all.log`. Command, from `engine/`: `PYTHONUTF8=1 uv run --no-sync python -m dj.analysis.voices` (about 4 min a song, graphics card, about 11 GB of memory).
- User asked (Dec 24): remove the track-number prefixes from song file names in `test_audio` once the voices run is done, then `python -m dj scan`.

## Next, in order
1. **Planned mixes** (`job/m-live`, `.worktrees/m2`): finish the second review, merge main in, `pwsh scripts/check.ps1`, merge `--no-ff`, publish (`bash out/publish.sh push "<message>"`; never push `main`). Then `docs/CONTRACTS.md` (`preview`, `stamp`, `config`).
2. **Gemini lyric tagging** (job P on `job/p-brain`): review, 3 test songs (show tags and tokens), full run, `pair-lyrics`, show the top 10 before any use. `.env` is set.
3. **Favourites** (`job/n-favourites`, b92891a): apply `docs/contract-requests/n-hooks.patch` (place live.py hunks by function name), do "Must fix when placing" and sections 4 and 5 in `docs/contract-requests/n.md`, check, merge, publish.
4. **Better voice for new songs:** starts by itself after 5 minutes without music, stops the moment music starts.
5. **Plan all pairs** over several nights: `python -m dj plan-mixes` (about 15 hours; after 1 and 3; old plans are stale).
6. Mix with the new voices, fresh-eyes review, then send to the user's phone.
7. **Record button:** MP4 of the visuals with the song, visuals only, 1080p. Engine writes its own mix to WAV on a writer thread (nothing new in the callback, no loopback capture); canvas recorded with MediaRecorder; joined with ffmpeg on the engine's sample clock. Done when sync is checked by ear and measurement, a long take has no dropouts. ffmpeg must ship with the installer (check licence).
8. **AI bridges** (job J), then the **installer** (job K). Specs in `prompts/jobs/`.
9. **Set brain live pick and requests** (job P steps 3 and 4), after 1 and 3. Downloads (Qwen3-8B, llama.cpp Vulkan) need the user's OK.

## Waiting on the user
- OK to merge the lyrics visualizer (`job/lyrics-viz`: 8/8, 180 fps).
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

## Smaller
- Job H leftovers: user to hear the weak line ends; `mixplan` should use `dj.engine.lines` (`docs/contract-requests/h.md`, `entering=True`); log the swallowed error in `planner.weak_ends`; re-time line-ups on an idle PC.
- `analyze`, `stems`, `plan-mixes`: per-song or per-pair lines to `logs/`, short summary on screen.
- Hot In Herre's phrase grid looks 2 bars early. A same-size damaged stem doesn't fall back to Demucs until restart (`engine/dj/engine/tracks.py`).
- Match brightness and bass between songs (send the user a sample first).
- Hourly loop only if the user asks. They may want to replace the Kimi and Gemini keys, since both were pasted in chat.
