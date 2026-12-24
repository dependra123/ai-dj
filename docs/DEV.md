# Developing AI DJ
Machine, stack, folder layout and commands. The rules are in `CLAUDE.md`.

## Machine
Windows 11, i7-13700KF, 32 GB RAM, RX 6800 XT 16 GB (AMD, no CUDA).
Torch models run on CPU. GPU is for the visualizer (WebGL2) and, later, acestep.cpp over Vulkan. Stable Audio 3 Small runs on CPU.

## Stack
- `app/` Electron + electron-vite + React + TypeScript. Three.js + pmndrs `postprocessing` for the visualizer. Zustand for state.
- `engine/` Python 3.12 managed by uv. Package `dj`. Analysis, live mixing, set brain, FastAPI server.
- `contracts/` JSON Schema for everything crossing app <-> engine. `npm run codegen` makes TS types (`app/src/shared/contracts.ts`) and pydantic models (`engine/dj/contracts.py`). Never hand-edit generated files.
- Electron main spawns `uv run python -m dj serve --port 0 --token <random>`, reads `READY <port>` from stdout, talks REST + one WebSocket on 127.0.0.1. Phone request page is a separate LAN listener with request endpoints only.

## Layout
```
contracts/            schemas + fixtures (lead)
engine/dj/analysis/   beats, key, phrases, energy, vocal-free spans, loudness
engine/dj/engine/     decks, scheduler, transitions, fx, audio output, telemetry
engine/dj/brain/      library db, playlist import + matcher, set builder, chaos dial
engine/dj/art/        cover extraction, palette, vibe
engine/dj/server/     FastAPI control API, WebSocket, LAN request page
engine/dj/ai/fxbank/  Stable Audio 3 effects + bridge bank, made offline (wave 2)
engine/dj/ai/         acestep.cpp bridges, whisper lyrics (wave 3)
tools/sa3/            separate venv that runs Stable Audio 3 (its torch stays apart from the engine's)
app/electron/         main + preload (lead)
app/src/ui/           dark shell, panels, controls
app/src/viz/          visualizer
app/scripts/mock-engine.mjs   replays contract fixtures so UI work needs no Python
```

## Commands
```
npm run dev                  # app + real engine
npm run dev:mock             # app + mock engine
npm run codegen              # contracts -> TS + pydantic
pwsh scripts/check.ps1       # lint, typecheck, tests, codegen drift, banned-code scan; full output in logs/check/
uv run python -m dj analyze <file>
uv run python -m dj blend <a> <b> --out mix.wav
uv run python -m dj match-playlist <playlist-url-or-id>
uv run python -m dj serve --port 0 --token dev
```
