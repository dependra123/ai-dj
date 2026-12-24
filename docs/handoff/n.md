# Job N handoff (favourites)

## What works (my files)
- `brain/ratings.py`: thumbs, "the same mix", favourites with `problem`, rebuild of a live mix, replay, preview WAV.
- `server/ratings.py`: rate, undo, list, rename, delete, listen. Control API only, none on the phone listener.
- `ui/Favourites.tsx`: thumbs in the footer (keys U, D, Z) and the list. Listening pauses the set.
- Needs `docs/contract-requests/n-hooks.patch` (see n.md) before the app or a set uses any of it.

## Rules chosen
- Same mix: same two songs and move; leaving, entering, dropping, landing and length each within 2.5 s.
  Fixed seconds, so a new recipe id, a grid nudge or a half or double tempo re-analysis still matches.
- A thumb nudges its move by mixplan's own rule (0.05 a mix, at most 0.2). The newest thumb on any same mix counts.
- Favourite first in a set, except on skip, lock, safe mode or Go crazy. It plays at chaos 0 even if wild.
- A live mix is saved only if rendering it again gives the same samples.
- A renamed favourite is kept when its thumb is changed or undone. Unreadable rows are skipped, not deleted.
- A flag is stored only when a replay's sound or settings differ, not on a read or runtime error. File, grid, level and stem changes are checked each time you list.

## How to test (from `engine/`)
`.venv\Scripts\python -m pytest tests/brain/test_ratings.py tests/server/test_ratings.py` and, in `app/`,
`npx vitest run src/ui/__tests__/Favourites.test.tsx`. All on made-up songs in temporary folders.

## Known issues and not checked
- Three engine faults in the hooks patch: see "Must fix when placing" in n.md.
- Nothing was heard or seen: no app window, no sound, no real songs.
- A thumbs up on a live mix loads both songs and renders in the server process. Underruns during a set unmeasured.
- The set builder can lean to a pair whose favourite changed until it is listed or tried once.
- Ratings move wild tricks in a set and every move at the next `plan-mixes`, not live calm moves.
- The recipe book isn't wired into the engine yet (m.md), see n.md section 3.
- Listening does not resume the set afterwards.
- `scripts/check.ps1` not run (lead).
