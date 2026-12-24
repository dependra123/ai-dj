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
| G Visualizer | 1 | Claude `dj-viz-dev` | Sonnet (was Opus) | Shaders, sync and look are the showpiece |
| H Wild moves | 2 | Astra first, else Claude `dj-engine-dev` | gpt-6.3-astra / Opus | Same timing risk as B |
| I Viz events | 2 | Astra first, else Claude `dj-builder` | gpt-6.3-astra / Sonnet | Small, builds on G's bus |
| L Effects bank (Stable Audio 3) | 2 | Astra first for code, else Claude `dj-builder` | gpt-6.3-astra / Sonnet | Offline CPU batch job. The lead runs the generation if the sandbox can't read the models |
| M Mix planner | 2, after H and L | Astra first, else Claude `dj-builder` | gpt-6.3-astra / Sonnet | Offline search and checks on top of H's moves |
| N Favourites | 2, after M | Astra first, else Claude `dj-builder` | gpt-6.3-astra / Sonnet | Ratings: database, routes, buttons |
| J AI layer (ACE-Step bridges) | 3 | Astra | Astra's strongest | Long trial-and-error run on an untested GPU path, needs your input on installs |
| K Packaging | 3 | Astra first, else Claude `dj-builder` | gpt-6.3-astra / Sonnet | Mechanical but fiddly |

Support agents the lead runs around every job:
- `dj-runner` (**Haiku**): before a review it checks owned paths, contract names and banned code. Before a merge it runs `scripts/check.ps1` once. It also regenerates fixtures and codegen, summarises logs and writes gate files from measured numbers.
- `dj-reviewer` (**Sonnet**, read-only): looks for real bugs on every branch. For the live engine, DSP and thread code the lead starts it with `model: opus`.
- Opus is for the live engine and hard bugs only (`dj-engine-dev`). Start a fresh agent after two rounds of follow-ups instead of resuming a long one, and give it the findings, not the history.

**Astra first (user's decision, 2026-12-22).** New jobs, fixes and reviews go to Astra whenever it can do them. Claude takes over when Astra can't, or after it fails twice. Claude jobs already running are left to finish. This overrides the review and fix routing above and in prompts/BUILD.md.

How the lead runs Astra: `codex exec -m gpt-6.3-astra -s workspace-write -C <worktree>`, sandbox always on. The sandbox can't read the user profile, commit or use the network, so the lead commits, runs `scripts/check.ps1` and does anything needing the real app, sound card or models. Python works there through a copy in the git-ignored `.sandbox/` folder: one `venv-<letter>` per worktree, all checks with `.sandbox\check.cmd venv-<letter>`.

Claude jobs: the lead launches the subagent with "read prompts/jobs/<letter>.md and prompts/jobs/every-job.md" plus the worktree path. If an Astra job stalls or fails review twice, tell the lead "reassign job X to Claude" and it reruns it with `dj-builder`.

## Job files
One file per job in `prompts/jobs/`, plus `every-job.md` with the shared rules. An agent reads those two, not this page.

- `a.md` Job A: Analysis
- `b.md` Job B: Live engine
- `c.md` Job C: Brain
- `d.md` Job D: Cover art and palette
- `e.md` Job E: Server
- `f.md` Job F: UI shell and dark theme
- `g.md` Job G: Visualizer
- `h.md` Job H: Wild moves
- `m.md` Job M: Mix planner (wave 2, after H and L are merged)
- `n.md` Job N: Favourites (wave 2, after M is merged)
- `i.md` Job I: Visualizer events
- `l.md` Job L: Effects bank (Stable Audio 3, wave 2)
- `j.md` Job J: AI layer (ACE-Step bridges, lyrics)
- `k.md` Job K: Packaging
