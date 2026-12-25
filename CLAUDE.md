# AI DJ
Windows desktop app that mixes my own rap files like an open-format club DJ, with a dark UI and a 3D visualizer that takes its colours from each track's cover art and moves with the sound.

## Where things are
- Machine, stack, folder layout, all commands: `docs/DEV.md`. Windows 11, AMD GPU (no CUDA), so torch runs on CPU.
- `engine/` Python (uv, package `dj`), `app/` Electron + React, `contracts/` JSON Schema (never hand-edit generated files; `npm run codegen`).
- Check everything with `pwsh scripts/check.ps1`; full output lands in `logs/check/`.

## Hard rules
- Audio only from files in the library folder I fill myself. YT Music = playlist metadata through ytmusicapi only. No downloading, ripping or stream-capture code anywhere, ever.
- The audio callback never touches disk, network, models, or locks shared with other threads. Render ahead into ring buffers.
- Every transition starts on a phrase boundary (8 bars). A voice cut may not be awkward (seven checks, `docs/MIX-FEEDBACK.md` rule 1), and normal transitions cut between lines.
- Every transition change must rerender the golden clips (`tests/golden/`, see its README) and show they did not get worse.
- Cache every analysis, stem and palette by track id (content hash). Never redo work.
- `contracts/`, `pyproject.toml`, `package.json` and lockfiles belong to the lead. Jobs request changes in `docs/contract-requests/<job>.md`.
- Each job edits only the paths it owns in `docs/OWNERSHIP.md`. Job routing (Claude subagent or Astra, and which model) is in `prompts/JOBS.md`, job instructions in `prompts/jobs/<letter>.md`; subagents are in `.claude/agents/`.
- Ask me before installing anything not in `prompts/SETUP.md`. If a library won't install on Windows, stop and tell me instead of switching tools silently.
- Long output goes to `logs/` (git-ignored); print a short summary.
- Read only the section of a doc you need: Grep `^## ` first. Rules for sound are in `docs/MIX-FEEDBACK.md`, its history in `docs/MIX-LOG.md`.
- Start a fresh agent after two rounds of follow-ups; give it the findings, not the history.
- Update `docs/TODO.md` after every major change (a job built, reviewed or merged, a long run finished or stopped, a new request from me) and before I clear the session. Read it when picking work back up.
- One phase at a time. Read `docs/PLAN.md` for phases and "done when".

## Testing
Render transitions to WAV and listen. Log every mix decision with its reason. Visual checks against `docs/visualizer-reference.png`. Gates in `prompts/QA.md`.

## Saving tokens
- Read `docs/MAP.md` first. Don't re-read a file you already read this session unless it changed.
- Use Grep to find lines, then read only that range, not whole files.
- Pipe long command output through `tail -50`, or save logs to files and summarize.
- Use an Explore subagent for wide searches so results stay out of the main chat.
- At the end of each task, update `docs/HANDOFF.md` in 10 lines or fewer.
