# Contract requests from job L (effects bank)

**Lead, Dec 23:** handled in the contract and code unless a line below says otherwise.

## 1. FX kinds (`engine.schema.json#/$defs/FxKind`)
- Remove `horn`: the listener rejected air horns (docs/MIX-FEEDBACK.md). The bank never makes one.
- Add `rewind` and `glitch` (in job L's default plan).

Until then `dj/ai/fxbank/plan.py` widens `kind` to `str` in two subclasses (`PlanItem`, `Clip`), so
`index.json` and the clip JSONs carry `rewind` and `glitch`. Code that reads them with `dj.contracts.FxClip`
will fail on those kinds until the enum changes. Afterwards, delete the two subclasses.
`FxBank.pick` takes `kind: str`.

## 2. What FxRender means (CONTRACTS section 3, a note only, no schema change)
`FxBank.pick` returns a file that is **already** stretched, pitch-shifted and turned down 8 dB. The engine
plays it from `start_offset_s` (always 0) so that `hit_at_s` falls on the target downbeat. `stretch_ratio`
(above 1 is faster) and `semitones` only record what was done: do not apply them again. Files are 44.1 kHz.
`pick` raises `LookupError` when nothing fits, and may take a second (it runs Rubber Band), so call it
ahead of time, never from the audio thread.

## 3. Setting for the Stable Audio 3 environment (`dj/config.py`)
Add `sa3_python: Path | None` (`DJ_SA3_PYTHON`) to `Config` and pass it to `FxBank(..., sa3_python=)`.
For now it is the `SA3_PYTHON` environment variable, else `tools/sa3/.venv/Scripts/python.exe` of the
checkout, which is right on main. Worktrees need the variable.

## 4. Optional: `dj fxbank build --small` (`dj/__main__.py`)
`python -m dj fxbank build` runs the full plan. The 28-clip trial plan is only reachable through
`python -m dj.ai.fxbank build --small`.
