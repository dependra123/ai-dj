# Listening lab

Run from either checkout with Python 3.10+.

- `python tools/listen/build.py` defaults to the main checkout’s output directory.
- `python tools/listen/build.py --out PATH` recursively scans WAVs under PATH.
- Open `tools/listen/index.html` locally. Rebuild if files move. Keep the generated page local because it contains absolute file links.
- Standard Python handles PCM. The engine environment’s soundfile and numpy support float WAVs too.
- The first usable same-stem .json, .wav.json, .log, .txt or .md supplies markers.
- Example JSON is `{"transitions":[{"time":12.5,"move":"echo"}]}`. Text accepts `0:12 Echo`.
- Otherwise a sample number in the relative path selects timed rows in docs/MIX-LOG.md. Untimed entries have no inferred markers.
- Space toggles playback. Arrows and marker clicks cue five seconds early. A/B switches at the same elapsed time in Compare mode.
- 1 love, 2 ok, 3 bad and N note each add a separate row for the cued or most recent move.
- Export before closing. Run `python tools/listen/import.py PATH_TO_FEEDBACK_JSON` for Markdown rows in sample, time, move, rating, note order.

## Checks and limits

Node simulated navigation, playback switching, ratings, notes and export. No browser playback checked.
Run `python tools/listen/test_lab.py` for the temporary PCM fixture, log fallback and importer.
Python was unavailable on PATH and offline uv discovery was denied, so this test remains unrun.
No restricted folder was accessed. Real filenames, sidecar formats and build performance remain unverified.
