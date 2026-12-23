# Jobs and who runs them

The lead (Claude Code main session on **Opus**) creates one git worktree per job (`.worktrees\<letter>` inside the repo) and routes each job by this table. Claude subagents are defined in `.claude/agents/`. Jobs in the same wave run in parallel, Claude subagents and Astra agents side by side.

| Job | Wave | Runner | Model | Why |
|---|---|---|---|---|
| A Analysis | 1 | Claude `dj-builder` | Sonnet | Clear spec, library glue |
| B Live engine | 1 | Claude `dj-engine-dev` | Opus | Real-time audio timing, hardest job |
| C Brain | 1 | Claude `dj-builder` | Sonnet | Self-contained, no UI or audio thread. Moved from Astra: its sandbox cannot run Python |
| D Cover art + palette | 1 | Claude `dj-builder` | Sonnet | Self-contained, easy to eyeball. Moved from Astra: its sandbox cannot run Python |
| E Server | 1 | Claude `dj-builder` | Sonnet | Standard FastAPI, must match contracts exactly |
| F UI shell + theme | 1 | Astra, run by the lead with `codex exec` | gpt-6.3-astra | Big but low-risk, runs against the mock engine |
| G Visualizer | 1 | Claude `dj-viz-dev` | Opus | Shaders, sync and look are the showpiece |
| H Wild moves | 2 | Astra first, else Claude `dj-engine-dev` | gpt-6.3-astra / Opus | Same timing risk as B |
| I Viz events | 2 | Astra first, else Claude `dj-builder` | gpt-6.3-astra / Sonnet | Small, builds on G's bus |
| L Effects bank (Stable Audio 3) | 2 | Astra first for code, else Claude `dj-builder` | gpt-6.3-astra / Sonnet | Offline CPU batch job. The lead runs the generation if the sandbox can't read the models |
| M Mix planner | 2, after H and L | Astra first, else Claude `dj-engine-dev` | gpt-6.3-astra / Opus | Offline search and checks on top of H's moves |
| N Favourites | 2, after M | Astra first, else Claude `dj-builder` | gpt-6.3-astra / Sonnet | Ratings: database, routes, buttons |
| J AI layer (ACE-Step bridges) | 3 | Astra | Astra's strongest | Long trial-and-error run on an untested GPU path, needs your input on installs |
| K Packaging | 3 | Astra first, else Claude `dj-builder` | gpt-6.3-astra / Sonnet | Mechanical but fiddly |

Support agents the lead runs around every job:
- `dj-runner` (**Haiku**): runs `check.ps1` and tests, summarises failures, regenerates fixtures and codegen, checks diffs against docs/OWNERSHIP.md, writes gate result files from measured numbers.
- `dj-reviewer` (**Opus**, read-only): reviews every branch before merge; blockers go back to the job.

**Astra first (user's decision, 2026-12-22).** New jobs, fixes and reviews go to Astra whenever it can do them. Claude takes over when Astra can't, or after it fails twice. Claude jobs already running are left to finish. This overrides the review and fix routing above and in prompts/BUILD.md.

How the lead runs Astra: `codex exec -m gpt-6.3-astra -s workspace-write -C <worktree>`, sandbox always on. The sandbox can't read the user profile, commit or use the network, so the lead commits, runs `scripts/check.ps1` and does anything needing the real app, sound card or models. Python works there through a copy in the git-ignored `.sandbox/` folder: one `venv-<letter>` per worktree, all checks with `.sandbox\check.cmd venv-<letter>`.

Claude jobs: the lead launches the subagent with the job block below plus the worktree path. If an Astra job stalls or fails review twice, tell the lead "reassign job X to Claude" and it reruns it with `dj-builder`.

## Every job (each block tells the agent to read this)
- Read CLAUDE.md, docs/PLAN.md, docs/CONTRACTS.md, docs/OWNERSHIP.md first, and docs/WAVE1-NOTES.md in wave 1.
- Edit only your owned paths, plus new files in `docs/handoff/` and `docs/contract-requests/`.
- Never edit `contracts/`, generated types, `pyproject.toml`, `package.json` or lockfiles. Need a change? Write `docs/contract-requests/<letter>.md` (what, why, exact field), stub around it, keep going.
- Test audio lives at `DJ_TEST_AUDIO` and the library at `DJ_LIBRARY` (both in `engine/.env`). "test_audio" below means that folder.
- Use only installed dependencies. Need a new one? Put it in the contract request.
- Commit small and often on your branch. Don't merge, rebase or push to `main`.
- Before you say done: `pwsh scripts/check.ps1` green, your "done when" met, then write `docs/handoff/<letter>.md`: what works, what's stubbed, how to test, known issues, under 40 lines.
- No downloading, ripping or stream-capture code. Audio only from local files.

---

## Wave 1

### Job A: Analysis
```
You are job A (Analysis) on branch job/a-analysis. Read CLAUDE.md, docs/PLAN.md, docs/CONTRACTS.md, docs/OWNERSHIP.md and the "Every job" section of prompts/JOBS.md.
You own engine/dj/analysis/ and engine/tests/analysis/.
Build dj.analysis.analyze(path) -> Analysis per CONTRACTS section 1, cached per section 1:
- Decode with soundfile, ffmpeg fallback for mp3/m4a. Mono 22.05 kHz for analysis.
- Beats + downbeats with beat_this on CPU. Fold BPM into 70-180 for rap (halve/double), keep the grid consistent.
- Phrases: every 8 bars from the first strong downbeat; snap to section changes when within 1 bar.
- Sections: novelty curve on chroma + RMS, label intro/verse/hook/outro by repetition and energy (hooks repeat).
- Energy per bar (RMS + onset density, normalized per track). Key via librosa chroma + Krumhansl profiles, output Camelot.
- Vocal spans: until stems exist, use a mid-band harmonic energy heuristic and mark confidence low.
- Loudness with pyloudnorm, gain_db_to_target for -14 LUFS.
- CLI `python -m dj analyze <file|folder>` with a progress bar, 4 worker processes.
- Support grid_override from a nudge.
Tests: the click fixture gives 120.0 BPM and downbeats within 10 ms.
Done when: all 20 files in test_audio analyse and cache, a second run is instant, and you print a table of BPM, key, first downbeat, phrase count per file.
```

### Job B: Live engine
```
You are job B (Live engine) on branch job/b-engine. Read CLAUDE.md, docs/PLAN.md, docs/CONTRACTS.md, docs/OWNERSHIP.md and the "Every job" section of prompts/JOBS.md.
You own engine/dj/engine/ and engine/tests/engine/. Until job A merges, read analysis from contracts/fixtures/analysis_click120.json and hand-made grids.
1. Offline first (phase 2): dj.engine.render_offline(a, b, "bass_swap", out_wav). Mix-out in A after its first hook on a phrase start (60-90 s), mix-in at B's first phrase. Stretch B to A's BPM with pedalboard's Rubber Band, 16-bar bass swap (B's low cut, swap on bar 8, A out by bar 16), ramp B back to its own BPM over 8 bars. Loudness-match first. Print points and BPMs.
2. Live (phase 3): two decks, 48 kHz float32, sounddevice WASAPI output, block 512.
   - Render thread prepares audio 2 s ahead into a lock-free ring buffer; the callback only copies. Count underruns and expose them.
   - Look-ahead scheduler places transitions on the beat grid in sample time.
   - Clean transitions: bass_swap, drop_on_1, drop_on_4, echo_out, filter_fade, in transitions/ with a REGISTRY.
   - Quick-mix: leave after verse + hook unless the brain says it's a banger.
   - Telemetry thread: reads a copy of the output, 2048-point FFT, 16 log bands 30 Hz-16 kHz, bass/mid/high, rms, onset (spectral flux, normalized), beat phase from the grid, at 60 Hz; stamps audible_at_ms = engine_ms + output latency. Emits transition and fx events per CONTRACTS section 4.
   - Engine methods per CONTRACTS section 3. Never call subscribers from the audio callback.
Done when: `python -m dj blend` renders a bass swap WAV between two test songs at different BPMs, and a 30-minute headless run on test_audio logs 0 underruns.
```

### Job C: Brain
```
You are job C (Brain) on branch job/c-brain. Read CLAUDE.md, docs/PLAN.md, docs/CONTRACTS.md, docs/OWNERSHIP.md and the "Every job" section of prompts/JOBS.md.
You own engine/dj/brain/ and engine/tests/brain/.
1. Library: SQLite schema from CONTRACTS section 2 with migrations. scan(folder) finds audio, reads tags with mutagen, computes TrackId, upserts, removes rows for deleted files.
2. Playlist import: ytmusicapi get_playlist(id) for title, artists, album, duration, order. Metadata only. Accept a playlist URL or id. Unauthenticated first; if a private playlist needs auth, write a contract request describing it and stop that part.
3. Matcher: normalize (lowercase, strip "feat.", brackets, "explicit", "remaster"), rapidfuzz on "artist - title", duration within 4 s boosts. Output matched / fuzzy (score 75-89, needs my OK) / missing. CLI `python -m dj match-playlist <url>` prints all three lists and writes `out/missing.csv`.
4. SetBuilder.next(state): score candidates by playlist membership and order, BPM gap (prefer <= 8%), Camelot compatibility, energy arc (warm-up 20 min, peak, cool-down), not played in last 2 hours, requests first. Return PlannedTransition with a reason.
5. ChaosDial.decide(ctx): gates, energy check, dice, top-3 pick, no repeat, Go crazy override, hype requests, exactly as docs/PLAN.md "When it goes wild". Log every decision.
Done when: from my real playlist and library it prints a 1-hour set with reasons, and the matcher report is correct on 20 spot checks.
```

### Job D: Cover art and palette
```
You are job D (Cover art) on branch job/d-art. Read CLAUDE.md, docs/CONTRACTS.md, docs/OWNERSHIP.md, docs/VISUALIZER.md ("Palette" and "Vibe") and the "Every job" section of prompts/JOBS.md.
You own engine/dj/art/ and engine/tests/art/.
1. extract_cover(path): embedded art via mutagen (ID3 APIC, MP4 covr, FLAC/Vorbis pictures; prefer front cover), else cover/folder/front .jpg/.png in the same folder, else None. Save to cache as cover.jpg (max 1024 px).
2. palette(cover) -> (Palette, Vibe) exactly as docs/VISUALIZER.md specifies: k-means k=6 in OKLab on a 128 px downscale, roles core/edge/glow/accent/shadow, contrast guard, monochrome rule, default cyan palette when there's no cover.
3. Vibe: brightness, saturation, warmth, contrast, texture (edge density) in 0..1.
4. CLI `python -m dj palette <file>` writes `out/palettes.html`: each cover beside its 5 swatches with roles and vibe numbers, for eyeballing.
Done when: palettes.html for the 20 test songs looks right to me, and the 3 fixture covers give the expected roles in tests.
```

### Job E: Server
```
You are job E (Server) on branch job/e-server. Read CLAUDE.md, docs/CONTRACTS.md, docs/OWNERSHIP.md and the "Every job" section of prompts/JOBS.md.
You own engine/dj/server/ and engine/tests/server/. Wrap dj.engine.Engine (stub until B merges).
1. FastAPI control API + /ws exactly per CONTRACTS section 4, bearer token on every route and the WS query. Bind 127.0.0.1 only.
2. WS fan-out: engine events go through an asyncio queue; telemetry is dropped (latest wins) for slow clients, never buffered without bound.
3. `dj serve --port 0 --token T` prints `READY <port>` first.
4. Separate LAN listener on 0.0.0.0:8765 with only the 4 request endpoints, rate limit, and a single mobile HTML page (dark, matches docs/VISUALIZER.md tokens): search, request, upvote, "your request is #N". Serve a QR code PNG of the LAN URL at /api/qr on the control API (not the LAN one).
Tests: auth rejects bad token; LAN listener has no control routes; WS survives a client that never reads.
Done when: `npm run dev` with the stub engine shows live data in the app, and a phone on the same Wi-Fi can search and request.
```

### Job F: UI shell and dark theme
```
You are job F (UI shell) on branch job/f-ui. Read CLAUDE.md, docs/CONTRACTS.md, docs/OWNERSHIP.md, docs/VISUALIZER.md (section "Dark theme and layout") and the "Every job" section of prompts/JOBS.md. Look at docs/visualizer-reference.png for the mood.
You own app/src/ui/, app/src/styles/, app/index.html. Develop against `npm run dev:mock`.
Build the layout, tokens, panels and controls exactly as "Dark theme and layout" says. The visualizer is a full-bleed layer owned by job G: mount `<Visualizer />` from app/src/viz (stub until G merges) behind your panels and never render per frame in React.
- Zustand store fed by the WS client in app/src/shared (lead) or your own thin hook over it.
- Now playing bar with cover, title, artist, BPM, Camelot key, countdown to next mix.
- Two deck waveforms (canvas 2D, precomputed peaks from /tracks/{id}) with beat grid, phrase markers, playhead, vocal spans tinted.
- Queue + requests drawer, chaos dial 0-3, Go crazy button, skip, lock, play/pause, grid nudge dialog.
- Accent colour = live palette core/edge with the contrast guard, as CSS variables, eased over 600 ms on track change.
- Keyboard: Space play/pause, N skip, L lock, 0-3 chaos, G go crazy, F full-screen visualizer, Esc exit.
Done when: every control hits the mock engine, the layout holds at 1100x700 and 2560x1440, and the accent follows the 3 fixture palettes.
```

### Job G: Visualizer
```
You are job G (Visualizer) on branch job/g-viz. Read CLAUDE.md, docs/CONTRACTS.md (telemetry, now_playing, transition, fx), docs/OWNERSHIP.md, all of docs/VISUALIZER.md, and the "Every job" section of prompts/JOBS.md. Match docs/visualizer-reference.png.
You own app/src/viz/. Develop against `npm run dev:mock`.
Export `<Visualizer />` (fills its parent, owns its canvas and render loop) and `vizBus` (an event emitter for transition/fx events; job I extends it in wave 2).
Implement docs/VISUALIZER.md sections "Orb", "Sound mapping", "Colour", "Vibe mapping", "Post", "Particles", "Background", "Transitions (wave 1 part)", "Sync" and "Performance" exactly.
Ship a dev panel (Ctrl+Shift+V): FPS, frame time, quality level, live band meters, palette swatches, sliders for every mapped parameter.
Done when: with the default palette it looks like the reference, it swaps cleanly through the 3 fixture palettes, beat flashes line up with the click fixture, and it holds 144 fps at 2560x1440 on High (or reports which step it drops to).
```

---

## Wave 2 (after gate 3)

### Job H: Wild moves
```
You are job H (Wild moves) on branch job/h-wild. Read CLAUDE.md, docs/MIX-FEEDBACK.md (the listener's verdicts outrank this spec), docs/PLAN.md, docs/CONTRACTS.md, docs/OWNERSHIP.md (wave 2 note) and the "Every job" section of prompts/JOBS.md.
You own engine/dj/engine/transitions/wild/, engine/dj/engine/fx/, engine/dj/analysis/stems.py.
1. Stem pass: `python -m dj stems <folder>` runs Demucs htdemucs on CPU, 2 tracks at a time, resumable, writes 44.1 kHz FLAC to the cache, marks stems_ready. Meant to run overnight.
2. FX: backspin, vinyl brake, stutter roll (1, 1/2, 1/4 beat), echo with feedback ramp, filter sweep, tag drop. Each is sample-accurate on the grid and emits an fx event.
3. Transitions in REGISTRY: intro_loop, backspin, vinyl_brake, stutter, same_song_switch, acapella_over_beat (key-shift vocal stem to target), double_drop, tempo_jump (hard cut or bridge slot).
4. `python -m dj render-moves <a> <b>` renders every move to out/moves/*.wav for listening.
5. Word timings: `dj.analysis.lyrics` runs faster-whisper on the vocal stem in the same overnight pass, cached by track id. Treat repeated, zero-length or silent words as "unknown". `safe_cut(track_id, beat)` says if a vocal edit is allowed there; every move uses it. You also own engine/dj/analysis/lyrics.py.
6. Also build the moves I approved in docs/MIX-FEEDBACK.md: line trading, beat-repeat chop, fake drop, vocal handover with an echo throw, tone play, Jersey flip. Add others from its log only once they're marked approved.
7. Every move must be repeatable from plain settings plus a seed. Job M stores and replays them.
Done when: in a logged 45-minute session at chaos 3, at least 9 of 10 wild moves land on the beat by your log's grid check, and I sign off on the WAVs.
```

### Job M: Mix planner (wave 2, after H and L are merged)
```
You are job M (Mix planner) on branch job/m-mixplan. Read CLAUDE.md, docs/MIX-FEEDBACK.md (the listener's verdicts outrank this spec), docs/PLAN.md "Pre-planned mixes and favourites", docs/CONTRACTS.md and the "Every job" section of prompts/JOBS.md.
You own engine/dj/mixplan/ and engine/tests/mixplan/.
1. MixRecipe: everything needed to replay a transition exactly. Ask the lead for the schema first in docs/contract-requests/m.md.
2. `python -m dj plan-mixes`: pick likely pairs, try several recipes per pair with H's moves and L's clips, render offline with the live engine's own mixdown code. Resumable, low priority, cached by both track ids and the versions of everything used. Never run it in the process that plays audio.
3. Checks, each with a test on a deliberately broken mix: cut inside a word, silent vocal, hole or level jump, drums off the grid, key clash, two full vocals at once, clipping.
4. Score with the checks plus ratings (N's table, empty is fine). Keep the best 3 per pair and log why each was kept or dropped.
5. `best_recipe(from_id, to_id, chaos, recent)` returns at once from the cache, or None.
Done when: the 20 test songs are planned overnight, live output matches the offline render, and I like at least 7 of 10 I hear.
```

### Job N: Favourites (wave 2, after M is merged)
```
You are job N (Favourites) on branch job/n-favourites. Read CLAUDE.md, docs/MIX-FEEDBACK.md, docs/PLAN.md "Pre-planned mixes and favourites", docs/CONTRACTS.md, docs/STYLE.md if present, and the "Every job" section of prompts/JOBS.md.
You own engine/dj/brain/ratings.py, engine/dj/server/ratings.py, app/src/ui/Favourites.tsx and their tests. Ask the lead for contract changes and for the hooks into files other jobs wrote.
1. Thumbs up, down and undo for the last transition, by button and shortcut, from its start until the next one begins. Desktop only, not on the phone page.
2. Thumbs up saves the exact recipe; thumbs down blocks it. Both adjust the score of similar moves, a little per rating, so one tap never bans a whole move.
3. Favourites panel: play, rename, delete, and a flag when a song or beat grid changed underneath one.
4. The set builder leans towards pairs with a favourite, without breaking its no-repeat rules.
Done when: a favourite replays the same audio after an app restart, and a thumbs down is never played again.
```

### Job I: Visualizer events
```
You are job I (Viz events) on branch job/i-vizfx. Read docs/VISUALIZER.md "Transitions" and "Wild move visuals", docs/CONTRACTS.md fx/transition events, and the "Every job" section of prompts/JOBS.md.
You own app/src/viz/events/. Hook into vizBus from job G; don't edit G's files (contract request if you need a new hook).
Implement every effect in "Wild move visuals", timed from event at_ms and duration_ms against the synced clock.
Done when: a mock fx script fires each event and each effect starts within 1 frame of its audible time and ends cleanly.
```


### Job L: Effects bank (Stable Audio 3, wave 2)
```
You are job L (Effects bank) on branch job/l-fxbank. Read CLAUDE.md, docs/MIX-FEEDBACK.md (the listener's verdicts outrank this spec), docs/PLAN.md, docs/CONTRACTS.md (FxBank, FxClip, FxRender) and the "Every job" section of prompts/JOBS.md.
You own engine/dj/ai/fxbank/, engine/tests/ai/fxbank/, tools/sa3/.
1. tools/sa3/: the separate uv project (own venv, CPU torch) that runs Stable Audio 3 Small-SFX and Small-Music as a CLI: prompt, seconds, seed, out path. Never add it to the engine's pyproject.
   prompts/AI-SETUP.md already set this up and smoke-tested it: read docs/ai-setup.md, reuse the tools/sa3 CLI and the weights in %LOCALAPPDATA%\ai-dj\models\sa3\. Don't reinstall. If the weights are missing, tell me; accepting the license and logging in to Hugging Face are mine to do.
2. FxBank.build(plan): runs the CLI as a subprocess, 2 at a time, resumable, overnight-friendly. Default plan:
   - Small-SFX: riser (8/12/16 s), downlifter, impact, sweep, reverse_cymbal, tape_stop, vinyl, rewind, glitch; no air horns; 12 seeds each, prompts focused on unpitched hip hop DJ FX.
   - Small-Music: drum_bridge, 2/4/8-bar hip hop drum fills and breaks at 90, 100, 140 BPM in the prompt; 8 seeds each. Treat the prompt BPM as a hint only.
3. Analyse every clip: real BPM and downbeats (dj.analysis) for musical clips, the hit point (largest transient, or the end of a riser), pitched or not (spectral flatness + chroma peak), LUFS. Normalize to -14 LUFS. Reject clips with clipping, silence or no clear hit. Write FxClip json + index.json.
4. FxBank.pick(kind, bars, bpm, camelot, seed): choose a clip, stretch it with pedalboard so its length fits the bars at the target BPM, pitch-shift pitched clips to the target key (max ±3 semitones, else pick another), return FxRender with hit_at_s for the engine to align on the downbeat.
5. `python -m dj fxbank audition` writes out/fxbank.html with players and metadata for every clip.
Done when: the default bank builds on CPU with build time logged, out/fxbank.html plays, and a test proves a riser's hit lands on the downbeat within 10 ms at 85, 100 and 140 BPM.
```

---

## Wave 3 (after gate 5)

### Job J: AI layer (ACE-Step bridges, lyrics)
```
You are job J (AI layer) on branch job/j-ai. Read CLAUDE.md, docs/PLAN.md (AI layer, Risks), docs/CONTRACTS.md (dj.ai.bridges, FxRender) and the "Every job" section of prompts/JOBS.md.
You own engine/dj/ai/ except fxbank/, engine/tests/ai/ except fxbank/, and tools/acestep/. Job L's FX bank is already merged; it is your fallback.
1. acestep.cpp is already installed and smoke-tested by prompts/AI-SETUP.md. Read docs/ai-setup.md and tools/acestep/README.md for the binary, model paths and which backend to use (Vulkan, CPU, or bank only). Don't reinstall. If something is missing, list the download and ask me. Build the client that runs it as a subprocess or local server.
2. Bridges: ACE-Step takes BPM, key/scale, time signature and duration directly. Prompt for instrumental hip hop drum fill / riser / beat bridge at the target BPM and Camelot key, energy-matched. Minimum output is 10 s: generate 10-20 s and trim to 4 or 8 bars on the grid. Loudness-match. Cache by (bpm, key, kind, seed).
3. dj.ai.bridges.request(...) runs during the current song with a deadline. Miss or failure: return None, and the scheduler falls back to FxBank.pick("drum_bridge", ...), then tempo_jump hard cut. Log which path played.
4. Measure on my RX 6800 XT: Vulkan time per bridge, then CPU time. If Vulkan won't run, say so plainly in the handoff with the error; don't try other GPU stacks without asking me.
5. faster-whisper (CPU, medium.en, already run by job H) on vocal stems for last/first lines; wordplay score for the chaos dial.
Done when: an ACE-Step bridge plays at the right BPM and key with no gap in a live session (or the handoff shows the GPU path failed and the bank fallback plays cleanly), and generation time per bridge is logged.
```

### Job K: Packaging
```
You are job K (Packaging) on branch job/k-pack. Read CLAUDE.md and the "Every job" section of prompts/JOBS.md.
You own build/, app/electron-builder.yml, engine/dj.spec.
PyInstaller one-folder build of the engine as dj-engine.exe (include ffmpeg from my install path), shipped as an electron-builder extraResource; main process launches it instead of uv in production (contract request to the lead for the main.ts change). NSIS installer, Start menu entry, app icon placeholder, no auto-update, no code signing.
Done when: the installer works on a fresh Windows user account and the installed app plays a set.
```
