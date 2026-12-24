# Requests from job N (favourites)

## 1. Hooks: apply `n-hooks.patch`
`git apply docs/contract-requests/n-hooks.patch` from the repo root. It was made against df32035 and tested
there. Job H is editing `live.py`: if a hunk fails, place it by the function named below. Until the patch is
in, the thumbs show errors or nothing to rate, and no favourite plays in a set.

| File | Where | What |
| --- | --- | --- |
| `server/app.py` | `create_app` | `app.state.ratings = register_ratings(app, engine, writes.track)` |
| `tests/server/test_control.py` | route count | 17 to 23 |
| `engine/live.py` | `Engine.__init__` | `on_mix`, `_thumbs`, `_carried`; `BLOCKED_TRIES` |
| | `_mixdown` | remember the carry it rendered with |
| | `_line_up` | read the thumbs; favourite first; `settle` skips thumbed-down spots |
| | new `_read_thumbs`, `_place_favourite` | |
| | `_place` | `ready=` and `recipe=` (no lock, fit or mixdown), then `on_mix(...)` |
| | `_roll` | leave out thumbed-down tricks, nudge each fit by the move's ratings |
| `brain/setbuilder.py` | `_scored` | `+ favourite_bonus(...)` (0.15) inside the no-repeat pool |
| | `__init__`, `_scored` | keeps the last thumbs that could be read (`Thumbs.load_or`), as `_read_thumbs` does |
| `mixplan/plan.py` | `_plan_pair` | drop thumbed-down mixes by place, pass the ratings to `keep` |
| `ui/App, Controls, Drawer, screen` | | rate buttons in the footer, a Favourites tab |
| `scripts/mock-engine.mjs` | | the six routes |

`ready=` is the same hook job M asked H for (m.md, engine item 1). If H adds its own, keep one.

### Must fix when placing (engine part, left until the other `live.py` job is in)
1. A favourite is rendered before any backup exists: place the clean backup first, the favourite as the upgrade.
2. A paused set can still install a wild favourite: add `or calm` to the first condition that guards it.
3. Missing engine test: a thumbed-down spot is never installed by `settle`, `_roll` or the favourite path.

## 2. What the engine hands over (done by the patch; keep it if `live.py` changes)
`engine.on_mix(LiveMix.of(choice, planned_in_s, old_song, new_song, made, recipe))`, once per installed mix,
on the control thread, before its `transition` start event:
- `choice.ctx` exactly as rendered: after `lock_drums`, with the carry `_mixdown` ended on.
- `planned_in_s`: `ctx.in_.cue_s` before `lock_drums`.
- `made`: the installed full render (only its hash is kept), and `recipe` when it was played from one.

Thumbs up renders it once more from the files. Only the same samples are saved, else the app says the mix
can't be saved. A move that starts using bank clips live must also hand over its clip requests
(`mixplan.recipe.bank_clip`); today no live move does (`settings_of(..., [])` in `ratings.rebuild`).

## 3. When the recipe book goes live (m.md, engine item 3)
`best_recipe(down=...)` matches ids only, and a replan changes ids. Ask through
`ratings.allowed_recipe(lambda down: mixplan.best_recipe(..., down=down), self._thumbs)`.

## 4. Schemas (`protocol.schema.json`), then codegen
- `RatingState {mix: string|null, transition, from_title, to_title, rating: "up"|"down"|null, saved: boolean, message}`
- `RateBody {mix: string, rating: "up"|"down"|"undo"}`, `NameBody {name: string}`
- `Favourite` exists already.

Today they are pydantic models in `server/ratings.py` and interfaces in `Favourites.tsx`.

## 5. Docs
CONTRACTS section 4:
```
GET  /ratings                 -> RatingState
POST /ratings {mix, rating}   -> RatingState        # 409 once the next mix has started
GET  /favourites              -> Favourite[]
POST /favourites/{id}/rename {name}    POST /favourites/{id}/delete
GET  /favourites/{id}/audio   -> audio/wav          # 409 with the reason when it can't be played
```
Section 2: tables `ratings(id, at, mix_key, spot, up)` and
`favourites(id, mix_key, name, recipe, files, created_at, broken)`, created by `brain/ratings.py`.
