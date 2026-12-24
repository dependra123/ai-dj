# Requests from job M (mix planner)

The existing schema fits. Please update the settings description and wire up the following calls.

## Lead
1. `engine/dj/__main__.py`: a `plan-mixes` command.
   ```python
   cmd = commands.add_parser("plan-mixes", help="work out the best mixes between songs ahead of time")
   from dj.mixplan.cli import add_arguments; add_arguments(cmd)      # cheap import, no torch
   ...
   case "plan-mixes":
       from dj.mixplan.cli import run as plan_mixes
       return plan_mixes(args)
   ```
   `main()` already calls `freeze_support()`, which the worker processes need in the packaged app.
2. Done on job/m-live. Suggested `MixRecipe.settings` description is "move (what move.settings(ctx) returned), mix (both cues, tempos,
   bars, seed, exit_beat, carry, voice_beat, gains) and clips (bank request, clip id,
   source and fitted file hashes, hit and offset)". It says "Replayed as is" now.
3. Done but for the docs: add `preview(recipe, old, new) -> (ctx, RenderPlan)`, `stamp(config)` and the optional `config` of
   `warm()` and `refresh()`. `docs/CONTRACTS.md`: `best_recipe(from_id, to_id, chaos, recent, *, after_s=0.0, down=())`,
   `candidates(from_id, to_id, recent, *, after_s=0.0, down=(), failed=()) -> Candidates {calm, tricks}`, plus
   `warm()`, `refresh()` and `replay(recipe, old, new, stems) -> Replayed {ctx, made, outgoing}`.
   Session startup calls `warm()` on a worker. The library, analysis, effects and planner completion handlers
   call `refresh()` on a background worker before exposing updated selections. Refresh on library removal and
   on publication of new stems too. Queue affected pairs for replanning.
   Lookup only sees the last complete snapshot. Replay checks the audio hash before placement.
4. Job N: give `cli.run(args, ratings)` a list of `dj.mixplan.Rating(recipe_id, transition, up)`, oldest first, and pass
   the ids with a thumbs down to `candidates(down=...)` so one is never played again before the next planning run.

## Engine (job H or B)
1. Done on job/m-live. A way to put an already rendered mix on the timeline. docs/handoff/m.md has the exact steps. `Engine._place` would take
   `ready: Rendered | None` and skip `lock_drums`, `fit` and `_mixdown` when it is given. Lining the drums up a second
   time would move the cue and change the sound.
2. A shared `render_and_check(name, ctx, old, new, stems) -> (Rendered, Fault | None)` outside `Engine`. The loop that adds
   old drums (`Engine._mixdown`) and `_entered_at` are private to live.py, so mixplan has its own few lines of each around
   the shared `mixdown()` and `rules.veto()`.
3. Please expose the deck, edge type and source frame on rule 1 findings so mixplan can identify a true file
   start directly. Today mixplan matches the observed beat to the incoming clip and rejects ambiguous edges.
4. Keep the one-beat overlap gate pending listening review. The review's `overlap.py` reproduced these
   `echo_out` rejections with audible carry as the only overlap issue. The message could give the measured
   duration and required beat length.

| Old song | New song | Outgoing cue (s) | Overlap (ms) | Required (ms) |
| --- | --- | ---: | ---: | ---: |
| Dark Thoughts | DIE TRYING | 129.4105 | 230 | 540 |
| Dark Thoughts | KEHLANI (Remix) (feat. Kehlani) | 129.4105 | 220 | 750 |
| No Idea | Laugh Now Cry Later | 150.0355 | 260 | 450 |

5. Please review these four engine findings on the seven listener-approved renders in
   `out/review_m2/bl.pkl`. All seven reproduce exactly from the archived plans and pass mixplan's own checks.

| Change | rules.check | rules.veto |
| --- | --- | --- |
| Just A Lil Bit into DIE TRYING, filter_fade | Pass | 8 dB lost over 3 bars |
| DIE TRYING into Favorite Lie, echo_out | Bass and voice leave together, 0.2 s dip, old song gone too early | Pass |
| Praise The Lord into KEHLANI, beat_repeat | Old line cut at 86.66 s | Same |
| Hello into 2 MUCH $, house_flip | Bass and voice leave together at beat 14.1 | Sinks 8 dB before drop |

6. Done by job V's merge: the engine's `StemStore` honours the pin, and its key has the publication in it.

## Packaging (job K)
`mixplan.versions.code` hashes source as a syntax tree. The packaged app has only compiled modules and hashes those
instead, so the same code gives other versions there: plans made from source are out of date in the packaged app and
the other way round. It would need the source hashes written into the build. Nothing is changed for this yet.
