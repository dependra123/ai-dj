# Job M handoff
From engine with DJ_LIBRARY on test_audio and DJ_DATA_DIR on this worktree's out/full, run
`python -m dj.mixplan.cli --top 6 --limit 40 --workers 1`. Add `--verify` to replay or `--report` to read.
A worker that dies is replaced (5 a run) and its pair put aside the second time. `--report`, `--verify` and `--wav`
skip plans that are out of date. **All plans made before this round are**, so plan again before use.
## Live integration (functions of `Engine` in engine/live.py and `plan_transition` in engine/planner.py)
1. `mixplan.warm()` on a worker at session start, `mixplan.refresh()` on a worker after planning and after changed
   analyses, grids, effects, library or stems. A song's recipes are stale after job V's publish until planned again.
2. In `_line_up`, not when `skip`, `locked` or `safe`: keep a local set `tried` of recipe ids, and ask
   `mixplan.candidates(old_id, new_id, self._moves, after_s=max(now + 10, self._entered_s + MIN_PLAY_S),
   down=thumbs_down, failed=self._unfit | tried)` anew each time. Ignore moves in `self._broken` for this pair.
   Add an id to `tried` before using it, or the same recipe comes back after `_place` turns it down.
3. The clean backup first: in the backup loop, before `settle(True)`, replay and `_place` `.calm`. `_place` gives True:
   done, on to tricks. None: stop this line-up (`return`), as today. Only False or a failed replay goes on, to the
   next `.calm` and then to `settle(True)`. On `relook` a clean mix is ready, so skip this step.
4. Tricks, past today's gates (`safe`, `calm`, chaos or Go crazy, `_paused()`). `_roll` can only give `roll` in
   planner.py a name, which that turns into a live version of the move, so the recipe takes its own way:
   - `_line_up` makes `picked: list[MixRecipe] = []`, clears it before each `settle(False)`, and `settle` hands it
     and `.tricks` to `_roll`. There each recipe is a `WildCandidate(move=r.transition, fit=r.score)`, instead of
     the live one of that name. `_cuts_vocal` and `lands_at` are for live ones. Allow its name in the last test too.
   - If the dial approves a recipe's move, `_roll` does `picked.append(recipe)` and returns None. `settle(False)`
     then returns its clean choice, which is not used.
   - After `settle(False)` and the `stale()`/`_paused()` test, look at `picked` before the test for a clean choice.
     If it holds one: replay it, then `_place` it with `ready=` and `by_s`. True or None: return. False or a failed
     replay: next round of the `WILD_TRIES` loop, without adding the move to `broken`. If empty: as today.
5. A helper calls `mixplan.replay(recipe, on_air.song, song, self._stems)` and returns None on any Exception, adding
   the id to `self._unfit` (new, emptied after a refresh). Nothing from it may reach `_line_up_failed`, `_errors` or
   `_broken`. Call it on the control thread, inside the `voices.pin` that `_prepare` holds around `_line_up`: the pin
   is a ContextVar and doesn't follow to a new thread. Seconds pass: check `stale()` (and `_paused()`) before and after.
6. `_place(..., ready=played.made)` skips `lock_drums`, `fit` and `_mixdown` and leaves `_sync_prep_s` and
   `_wild_prep_s` alone, but keeps its landing check (`by_s`). Pass `Choice(recipe.transition, played.ctx,
   recipe.settings["mix"]["synced"], recipe.reason, recipe.score)`, which gives `recipe.stretch_ratio` again.
## Checks and stems
- Both cues and a wild move's chosen source are phrase starts, H's check and veto count, renders are full.
  Mixplan adds drum timing (20 ms), clipping, a one-bar level step and losses, in full and above 300 Hz.
## Results
- The 40 pairs, two rounds ago: 100 kept, one empty pair, 39 with a calm mix, all replayed identically.
- Refresh at 3,540 made-up pairs usually holds other threads 3.5 to 13 ms. Now and then a full garbage collection
  falls into one: 119 to 161 ms (239 at worst before). The sound has 2 s in the ring, so it doesn't notice.
- Not done: check.ps1, planning the 40 pairs again, listening, anything in the live engine.
