# AI DJ prompt pack

Unzip this into an empty folder, e.g. `C:\dev\ai-dj`. It is the starter for the repo: `CLAUDE.md` sits at the root, specs in `docs/`, prompts in `prompts/`, Claude subagents in `.claude/agents/` (a hidden folder; keep it).

## Order
1. Open the folder in Claude Code and switch to Opus (`/model opus`). Plan mode on. Paste `prompts/SETUP.md`. Approve each install it lists.
2. Copy 20 rap songs you own into `test_audio\`. SETUP asks where your full library is.
3. Paste `prompts/BUILD.md`. It scaffolds the repo, freezes the contracts, builds a mock engine and makes one git worktree per job.
4. It prints the Astra jobs (C, D, F in wave 1). Open one Astra agent per job on the folder it names and paste that block from `prompts/JOBS.md`. Tell Claude Code "Astra started".
5. Claude Code then launches its own jobs in parallel as subagents (A, B, E, G in wave 1).
6. Paste `prompts/AI-SETUP.md`. Claude Code downloads, installs and tests Stable Audio 3 and ACE-Step in the background. It stops once for your part: a free Hugging Face account, accepting the Stable Audio 3 and Gemma license terms on their pages, and pasting your token into `hf auth login` in the terminal (never in chat). Approve its download list (about 12 to 15 GB).
7. When an Astra job finishes, tell Claude Code "merge job X". Claude jobs merge themselves after review. Every merge goes through the gate in `prompts/QA.md`.
8. Same for wave 2 and wave 3.

## Who does what
| Agent | Model | Jobs |
|---|---|---|
| Claude Code main session (lead) | Opus | Scaffold, contracts, Electron main, dispatch, merges |
| `dj-engine-dev` subagent | Opus | B live engine, H wild moves |
| `dj-viz-dev` subagent | Opus | G visualizer |
| `dj-reviewer` subagent | Opus | Reviews every branch before merge |
| `dj-builder` subagent | Sonnet | A analysis, E server, I viz events, L effects bank, K packaging, review fixes |
| `dj-runner` subagent | Haiku | Checks, tests, log summaries, fixtures, gate reports |
| Astra agents | Astra's strongest | C brain, D cover art, F UI shell, J AI layer |

Subagent files live in `.claude/agents/`; Claude Code picks them up from the repo. Full routing and reasons are at the top of `prompts/JOBS.md`.

Opus burns through usage limits fastest. If you hit limits, move G to `dj-builder` before B; B is the one that most needs Opus.

## Stack (why)
- **Electron + Vite + React + TypeScript + Three.js.** On Windows, Electron's Chromium renders WebGL2 through ANGLE on Direct3D 11, which is the most reliable GPU path for an AMD card; no Rust toolchain needed (Tauri would add one for little gain here, and still renders through WebView2/Chromium).
- **Python 3.12 engine (uv).** The audio libraries in the plan (beat_this, Demucs, pedalboard, librosa, pyloudnorm, faster-whisper) are Python. Electron spawns it as a child process and talks REST + one WebSocket over 127.0.0.1.
- **Torch on CPU.** AMD's Windows PyTorch doesn't list the RX 6800 XT. The GPU does the visualizer, and later acestep.cpp over Vulkan.
- **AI sounds, two generators.** Stable Audio 3 Small (May 2026, runs on CPU) pre-makes a bank of risers, impacts, sweeps and short drum bridges overnight; the engine stretches them onto the beat. ACE-Step 1.5 (via acestep.cpp, Vulkan) makes bridges at an exact BPM and key during a song if it runs on your card. If ACE-Step fails, the bank covers it, then a hard cut.

## Licensing note
pedalboard is GPLv3. Fine for your own use. If you ever distribute the app, the app has to be GPL too.
