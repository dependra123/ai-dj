# BUILD (paste into Claude Code after SETUP, plan mode)

You are the lead for this repo. Run this session on Opus (`/model opus`). You plan, own contracts, dispatch and merge; you don't write job code yourself. Read CLAUDE.md, docs/PLAN.md, docs/CONTRACTS.md, docs/OWNERSHIP.md, docs/VISUALIZER.md, prompts/JOBS.md and prompts/QA.md. Show me your plan for step 1 before writing code.

## Step 1: scaffold (you do this alone, nothing runs in parallel yet)
1. `git init`, `.gitignore` (`.worktrees/`, node_modules, .venv, out, dist, `engine/.env`, `*.wav` except `test_audio/_click120.wav`, `test_audio/*` except that file), `.gitattributes` (`* text=auto eol=lf`, binaries as binary).
2. Engine: `uv init --package engine` with Python 3.12, package `dj`. Add every dependency now so jobs never touch pyproject:
   `numpy scipy soundfile sounddevice pedalboard librosa pyloudnorm beat_this demucs mutagen pillow ytmusicapi rapidfuzz fastapi "uvicorn[standard]" pydantic qrcode faster-whisper`
   Dev: `pytest pytest-asyncio ruff mypy datamodel-code-generator`.
   torch/torchaudio from the CPU index only:
   ```toml
   [tool.uv.sources]
   torch = { index = "pytorch-cpu" }
   torchaudio = { index = "pytorch-cpu" }
   [[tool.uv.index]]
   name = "pytorch-cpu"
   url = "https://download.pytorch.org/whl/cpu"
   explicit = true
   ```
   If `beat_this` or `demucs` won't resolve on Windows, stop and tell me; don't swap libraries.
3. App: electron-vite React + TypeScript template in `app/`. Add `three postprocessing zustand lucide-react @fontsource/inter @fontsource/jetbrains-mono` and dev `json-schema-to-typescript vitest @testing-library/react eslint prettier`. One root `package.json` with workspaces if it keeps scripts simple.
4. Contracts: turn docs/CONTRACTS.md into `contracts/schemas/*.schema.json`. `npm run codegen` writes `app/src/shared/contracts.ts` and `engine/dj/contracts.py`. Write the fixtures listed in CONTRACTS section 5, plus `scripts/make_click.py`.
5. Stubs for every module in docs/OWNERSHIP.md: real signatures from CONTRACTS, bodies return fixture data or raise `NotImplementedError("job X")`. Each package gets one passing smoke test.
6. `engine/dj/__main__.py` CLI: `analyze`, `blend`, `match-playlist`, `scan`, `fxbank build|audition`, `serve`. `serve --port 0 --token T` prints exactly `READY <port>` on its first stdout line.
7. Electron main + preload (`app/electron/`):
   - `BrowserWindow`: 1600x960, min 1100x700, `backgroundColor: '#07080B'`, `titleBarStyle: 'hidden'`, `titleBarOverlay: {color: '#07080B', symbolColor: '#8B90A0', height: 36}`, `show: false` until `ready-to-show`, contextIsolation on, nodeIntegration off, sandbox on.
   - `app.commandLine.appendSwitch('enable-gpu-rasterization')`; never `disableHardwareAcceleration`.
   - Spawn the engine with a random token, parse `READY <port>`, restart it once if it crashes, kill it on quit. In mock mode spawn `app/scripts/mock-engine.mjs` instead.
   - Preload exposes `window.dj = {port, token, getGpuStatus(), pickFolder()}` only. Renderer talks HTTP/WS itself.
8. `app/scripts/mock-engine.mjs`: same REST + WS surface as CONTRACTS section 4, replays `telemetry_120bpm.jsonl` at 60 Hz on a loop and cycles the 3 now_playing fixtures every 20 s.
9. `app/src/shared/engine-client.ts`: typed REST + WS client (from generated contracts), auto-reconnect, exposes the latest telemetry through a ref (not React state) and other events through a small store.
10. Minimal renderer so the gate passes: dark full-window canvas with a placeholder rotating wireframe icosphere tinted by the current fixture palette. Jobs F and G replace it.
11. Exclude `.worktrees/` from ruff, mypy, pytest, eslint, tsc and vitest configs so the main checkout never scans job copies.
12. `scripts/check.ps1`: ruff, mypy (engine), eslint, tsc --noEmit, pytest, vitest, `npm run codegen` then `git diff --exit-code contracts generated files`, and a banned-code scan that fails on `yt-dlp|youtube-dl|yt_dlp|pytube|pytubefix|ytdl` anywhere outside `scripts/check.ps1` and `prompts/`.
13. Run gate 0 in prompts/QA.md. Commit `scaffold: contracts, stubs, mock engine`, tag `v0-scaffold`.

## Step 2: hand out wave 1
1. Create one worktree per wave 1 job, next to the repo:
   `git worktree add .worktrees\<letter> -b job/<letter>-<name> v0-scaffold` for A, B, C, D, E, F, G. Worktrees live inside the repo so Claude Code subagents can edit them without extra folder permissions.
2. In each worktree copy `engine/.env` (it holds the library and test_audio paths; the audio itself stays out of git), then run `uv sync` and `npm install`. Hand this step to `dj-runner`.
3. Print a table for me of the Astra jobs (C, D, F): job, worktree folder, its file in prompts/jobs/ to paste. Wait for me to say "Astra started".
4. Launch the Claude jobs in parallel as background subagents, per the routing table in prompts/JOBS.md: A and E with `dj-builder`, B with `dj-engine-dev`, G with `dj-viz-dev`. Tell each to read prompts/jobs/<letter>.md and prompts/jobs/every-job.md, plus "your worktree is <absolute path>; cd there first; touch nothing outside it".
5. Tell me to paste prompts/AI-SETUP.md next if I haven't yet; it installs the AI sound generators in the background while wave 1 runs.
6. While they run, stay available. Use `dj-runner` for anything mechanical I ask. Don't edit any path a running job owns.

## Step 3: merge loop (when a Claude subagent reports, or I say "merge job X" for an Astra job)
1. `dj-runner`: pre-review check (owned paths, contract names, banned code).
2. `dj-reviewer` on the branch, with `model: opus` for live engine, DSP and thread code. Blockers: Claude jobs go back to the same subagent with the review; Astra jobs get `docs/handoff/<x>-review.md` and you tell me to paste it into Astra.
3. Clean review: bring `main` into the branch, `dj-runner` runs `scripts/check.ps1` there once. Green: merge into `main` (no squash), then the job's gate in prompts/QA.md. If `main` moved in code in between, check again. You fix only integration glue (wiring, imports, CLI).
4. Process any `docs/contract-requests/*.md` yourself: accept or reject with a reason, regenerate types, bump fixture versions, tell running jobs (or me, for Astra) to rebase.
5. After A and B merge, run gate 2 and render `out/blend_test.wav` for me to listen to. After all of wave 1, run gate 3.
6. If an Astra job stalls or fails review twice, offer to reassign it to `dj-builder`.

## Step 4: later waves
- Wave 2 (after gate 3 passes): H (`dj-engine-dev`), I (`dj-builder`) and L effects bank (`dj-builder`) in new worktrees from current `main`. You wire wild moves and bank risers/impacts into the chaos dial and the scheduler. L's Stable Audio 3 runs from its own venv in `tools/sa3/`; don't add it to pyproject.
- Still wave 2, once H and L are merged: M mix planner, then N favourites. You wire `best_recipe` and favourites into the scheduler ahead of live wild moves.
- Wave 3 (after gate 5): J on Astra (print its block for me), K with `dj-builder`. J must keep L's bank as the fallback when a bridge misses its deadline.
- Between waves, use `dj-runner` for cleanups and `dj-builder` for small fixes. Never edit a path a running job owns.
- Keep Opus for the lead, the live engine (B, H), hard bugs, and reviews of live engine, DSP and thread code. Everything else runs on Sonnet, plain checks on Haiku. Don't put Haiku on feature code.

## Your standing rules
- You own contracts and dependency files. Jobs never edit them.
- Don't start a wave early, don't skip a gate, don't merge red.
- Every merge commit message names the job and the gate result.
