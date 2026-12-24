# Job M: Mix planner (wave 2, after H and L are merged)

You are job M (Mix planner) on branch job/m-mixplan. Read prompts/jobs/every-job.md, then only docs/MIX-FEEDBACK.md (the listener's verdicts outrank this spec), docs/PLAN.md "Pre-planned mixes and favourites".
You own engine/dj/mixplan/ and engine/tests/mixplan/.
1. MixRecipe: everything needed to replay a transition exactly. Ask the lead for the schema first in docs/contract-requests/m.md.
2. `python -m dj plan-mixes`: pick likely pairs, try several recipes per pair with H's moves and L's clips, render offline with the live engine's own mixdown code. Resumable, low priority, cached by both track ids and the versions of everything used. Never run it in the process that plays audio.
3. Checks, each with a test on a deliberately broken mix: cut inside a word, silent vocal, hole or level jump, drums off the grid, key clash, two full vocals at once, clipping.
4. Score with the checks plus ratings (N's table, empty is fine). Keep the best 3 per pair and log why each was kept or dropped.
5. `best_recipe(from_id, to_id, chaos, recent)` returns at once from the cache, or None.
Done when: the 20 test songs are planned overnight, live output matches the offline render, and I like at least 7 of 10 I hear.
