# Golden moments

The transitions the user loved, as references. Every transition change rerenders them and shows they did not
get worse. `specs.json` says which songs, which times and why each one works.

## Run

Rerender the same recipe and pair for each entry in `specs.json` into one folder with a `list.json`
(`file`, `recipe`, `pair`; `moment_s` optional). Then, from the repo root:

    engine\.venv\Scripts\python.exe tests\golden\compare.py <render folder>

Exit code 0 means all 8 passed. `refs/*.wav` is not in git: it is cut on first use from the rated clips in
`logs\lab_recipes` (or `--source <folder>`), and checked against `refs.sha256.json`. `--make-refs` does only that.

## Engine moves

Five loved engine moves (`moves.json`) are checked on their own, so a recipe check never needs them and the
other way round. Put the renders in a folder, named with both songs (a `list.json` is optional), then:

    engine\.venv\Scripts\python.exe tests\golden\compare.py --moves <render folder>

Scored from the start of the move to two bars past the landing. Sources: `logs\lab_rate2`, `logs\lab_loved`.

## What is scored

Only the loved window; whatever comes before or after is free to change. The window is found anywhere in the
new render, then checked for: likeness of each half beat, timing (10 ms), overall level (3 dB), level per beat
in the low (2.5 dB), voice (1.5 dB) and high (2.5 dB) bands, and cut or gap edges (10 ms blocks).

The voice check is the 300-3400 Hz band of the full mix, so it can miss a voice change hidden under a loud bed.

## On a fail

The user's ear decides. Do not tune the limits or replace a reference to make a change pass. Put the old and
new clip in front of them, say what differs, and wait. A reference changes only when they say so
(`--write-hashes` with the new source clip, then commit).

## Tests

    engine\.venv\Scripts\python.exe -m pytest tests\golden
