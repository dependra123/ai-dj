# Every job

- CLAUDE.md is loaded already. Read your own `prompts/jobs/<letter>.md`, your row in docs/OWNERSHIP.md, and only the sections of docs/CONTRACTS.md, docs/PLAN.md and docs/VISUALIZER.md that your job names. Find a section with Grep on `^## `, then read just those lines. Never load a whole spec to look something up.
- Rules for sound are in docs/MIX-FEEDBACK.md. The history per sample is in docs/MIX-LOG.md: open it only to look up one sample.
- Edit only your owned paths, plus new files in `docs/handoff/` and `docs/contract-requests/`.
- Never edit `contracts/`, generated types, `pyproject.toml`, `package.json` or lockfiles. Need a change? Write `docs/contract-requests/<letter>.md` (what, why, exact field), stub around it, keep going.
- Test audio lives at `DJ_TEST_AUDIO` and the library at `DJ_LIBRARY` (both in `engine/.env`). "test_audio" means that folder.
- Use only installed dependencies. Need a new one? Put it in the contract request.
- Commit small and often on your branch. Don't merge, rebase or push to `main`.
- Send long output to `logs/` and print a short summary. Don't print whole files, arrays or per-song tables.
- Before you say done: your own tests, ruff and mypy (Python) or tsc, eslint and vitest (app) pass on the files you touched, and your "done when" is met. Don't run the full `scripts/check.ps1`: the lead has it run once before the merge.
- Then write `docs/handoff/<letter>.md`: what works, what's stubbed, how to test, known issues, under 40 lines.
- No downloading, ripping or stream-capture code. Audio only from local files.
