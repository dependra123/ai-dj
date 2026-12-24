# File ownership

A job edits only its paths, plus new files in `docs/handoff/` and `docs/contract-requests/`. Everything else is read-only to it. Tests live inside the owned folder (`engine/tests/<area>/`, `app/src/<area>/__tests__/`).

| Owner | Paths |
|---|---|
| Lead (Claude Code) | `CLAUDE.md`, `docs/`, `contracts/`, `scripts/`, `pyproject.toml`, `uv.lock`, `package.json`, `package-lock.json`, `app/electron/`, `app/scripts/`, `app/src/shared/`, `app/src/main.tsx`, `engine/dj/__main__.py`, `engine/dj/contracts.py`, `engine/dj/config.py`, `engine/dj/files.py`, `engine/dj/session.py`, `engine/tests/core/` |
| A Analysis | `engine/dj/analysis/`, `engine/tests/analysis/` |
| B Live engine | `engine/dj/engine/`, `engine/tests/engine/` |
| C Brain | `engine/dj/brain/`, `engine/tests/brain/` |
| D Cover art | `engine/dj/art/`, `engine/tests/art/` |
| E Server | `engine/dj/server/`, `engine/tests/server/` |
| F UI shell | `app/src/ui/`, `app/src/styles/`, `app/index.html` |
| G Visualizer | `app/src/viz/` |
| H Wild moves (wave 2) | `engine/dj/engine/transitions/wild/`, `engine/dj/engine/fx/`, `engine/dj/analysis/stems.py`, `engine/dj/analysis/lyrics.py`, `engine/tests/engine/wild/`, `engine/tests/analysis/test_stems.py`, `engine/tests/analysis/test_lyrics.py` |
| I Viz events (wave 2) | `app/src/viz/events/` |
| L Effects bank (wave 2) | `engine/dj/ai/fxbank/`, `engine/tests/ai/fxbank/`, `tools/sa3/` |
| M Mix planner (wave 2, after H and L) | `engine/dj/mixplan/`, `engine/tests/mixplan/` |
| N Favourites (wave 2, after M) | `engine/dj/brain/ratings.py`, `engine/dj/server/ratings.py`, `app/src/ui/Favourites.tsx`, and their tests |
| V Better voices (wave 2, asked for on Dec 23) | `tools/separator/`, `engine/dj/analysis/voices.py`, `engine/tests/analysis/test_voices.py` |
| J AI layer (wave 3) | `engine/dj/ai/` except `fxbank/`, `engine/tests/ai/` except `fxbank/`, `tools/acestep/` |
| K Packaging (wave 3) | `build/`, `app/electron-builder.yml`, `engine/dj.spec` |
| listen: Listening lab (Astra, Dec 24) | `tools/listen/`, `docs/handoff/listen.md` |
| port: Port hand-made moves (Astra, Dec 24) | `engine/dj/engine/transitions/wild/`, `engine/tests/engine/wild/`, `docs/handoff/port.md`, `docs/contract-requests/port.md` |
| smoke: Smoke visualizer (Astra, Dec 24) | `app/src/viz/` (with its `__tests__`), `docs/handoff/smoke.md`, `docs/handoff/smoke/`, `docs/contract-requests/smoke.md` |

Wave 2 note: job H takes `fx/` and `transitions/wild/` from B, and `analysis/stems.py` from A, after both are merged; A and B no longer edit those paths.
Job port takes `transitions/wild/` and `tests/engine/wild/` from H (merged at a8b4f20); it does not run while another job edits them.
`tools/sa3/` and `tools/acestep/` are the lead's while prompts/AI-SETUP.md runs; jobs L and J take them over when they start.
Shared dependency changes, schema changes or a path outside your list: write `docs/contract-requests/<job>.md` and carry on with a stub.
