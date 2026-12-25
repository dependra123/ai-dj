# Recipe integration

In `engine/pyproject.toml`, include both packages under `[tool.uv.build-backend]` with
`module-name = ["dj", "recipes"]`. Keep `module-root = ""`. In `[tool.mypy]`, set
`packages = ["dj", "recipes"]`. The existing dependencies cover the renderer.

In `scripts/check.ps1`, append `recipes ../tests/recipes` to the Ruff paths.
The existing mypy step picks up both packages from the configuration. Add a separate
pytest entry in the engine directory to keep the temporary cache and import path local
to the recipe tests. Leave the existing engine test discovery unchanged.

```powershell
@{ Name = 'recipes'; Dir = 'engine'; Run = { uv run --no-sync python -m pytest ../tests/recipes -p no:cacheprovider } }
```

## Calling from a worker (version 2)

```python
from recipes import REGISTRY, Context, Decks, NotPossible, engine_plan, preview, render
from dj.mixplan.checks import judge

decks = Decks(config.data_dir)
ctx = Context(bpm, earliest_s, latest_s, config.data_dir, tuple(played_ids))
plan = REGISTRY[name](a.id, b.id, ctx, choices, decks)
if isinstance(plan, NotPossible):
    return plan.reason
transition_context, render_plan = engine_plan(plan, leg=0, decks=decks)
for played in render(plan, decks=decks):
    with decks.reading(*plan["sources"]):
        verdict = judge(name, played, played.old, played.new)
```

A plan has one leg, or two for a theme callback (old song into the answering song, that one into the next).
Each leg is an engine move with the engine's own settings, plus the layer that goes on it. Pass each leg's
context and render plan to the live mixdown like any other choice. `legs[i]["bpm"]`, when set, replaces the
tempos of both sides of the restored context (engine_plan does this). `legs[i]["settings"]["move"]`, when set, holds the
choices the engine's own tempo jump made, and engine_plan replays them instead of making them again. Wordplay
and callback plans stored before that have to be made again. A brain that queues a callback has to
queue both legs. Keep planning and rendering off the audio callback.

## Request to the engine (optional)

The time stretcher makes a different waveform of the same voice when the level going in changes. The mixdown
stretches at playing level, the approved clips stretched the record as it is. Applying a song's gain after the
stretch instead of before it would give the approved Acapella 1 back to the wave (match 0.97 against 0.75).
Levels, timing and tone are the same either way.
