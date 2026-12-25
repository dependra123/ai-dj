# Map of the repo

## Top level
| Path | What it is |
|---|---|
| `engine/` | Python engine (uv, package `dj`) |
| `engine/recipes/`, `tests/recipes/` | Creative transition recipes that return engine `RenderPlan`s |
| `app/` | Electron + React app |
| `contracts/` | JSON Schema and fixtures shared by both (never hand-edit generated files) |
| `scripts/` | `check.ps1`, `codegen.mjs`, `shot.mjs` (screenshots), fixture makers |
| `docs/` | Plans, rules, handoffs |
| `prompts/` | Job specs (`jobs/<letter>.md`), routing (`JOBS.md`), setup, QA gates |
| `tools/` | Separate model tools: `sa3`, `acestep`, `separator` |
| `.claude/` | Subagent definitions, settings |
| `.worktrees/<job>/` | One git worktree per job branch |

## engine/dj
| Folder | What it does | Start at |
|---|---|---|
| `__main__.py` | Command line (`python -m dj ...`) | |
| `analysis/` | Beats, key, phrases, stems, voices, word timings | `pipeline.py`, `lyrics.py` |
| `engine/` | Live playing: scheduling, mix choice, audio | `live.py`, `planner.py`, `output.py`, `lines.py` |
| `engine/transitions/` | Clean and wild moves | `transitions/wild/rules.py` |
| `brain/` | Library database, playlist match, set building, chaos | `library.py`, `setbuilder.py`, `chaos.py` |
| `mixplan/` | Pre-planned mixes | `plan.py`, `recipe.py`, `cli.py` |
| `server/` | Control API, WebSocket, phone request page | `app.py` |
| `art/` | Cover art and palettes | `analyse.py` |
| `ai/` | Effects bank, bridges | `fxbank/`, `bridges.py` |
| `session.py` | Starts and runs a set | |
| `config.py` | All settings | |

## app
| Path | What it does |
|---|---|
| `app/electron/` | `main.ts` (starts the engine), `preload.ts` |
| `app/src/main.tsx` | UI entry |
| `app/src/ui/` | Shell, panels, controls (`App.tsx`) |
| `app/src/viz/` | Visualizer (`Visualizer.tsx`, `stage.ts`) |
| `app/src/shared/` | Engine client, generated `contracts.ts` |
| `app/scripts/mock-engine.mjs` | Fake engine for UI work (`npm run dev:mock`) |

## Config
- `engine/.env`: library folder and test audio. Root `.env`: LLM key (never read or print it). Both git-ignored.
- `engine/pyproject.toml`, `package.json`, `app/package.json`: dependencies (lead only).

## Tests
- Python: `engine/tests/<area>/` (`ai analysis art brain core engine mixplan server`).
- App: `__tests__/` folders beside the code (vitest).
- Everything: `pwsh scripts/check.ps1`, output in `logs/check/`.

## Generated output (git-ignored, do not read whole)
- `out/`: sample mixes, screenshots, reports. `logs/`: long command output.
- `test_audio/`: the user's songs.
- `%LOCALAPPDATA%\ai-dj\`: `dj.db`, `cache/` (analysis and stems per track), `models/`, `fxbank/`.
- `app/out/`, `node_modules/`, `engine/.venv/`, `.sandbox/`: builds and dependencies.

## More
- Commands and machine: `docs/DEV.md`. Engine-to-app calls: `docs/CONTRACTS.md`. Who owns what: `docs/OWNERSHIP.md`.
- Sound rules: `docs/MIX-FEEDBACK.md`. Work list: `docs/TODO.md`. For the user: `docs/MORNING.md`.
