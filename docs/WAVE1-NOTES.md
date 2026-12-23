# Lead notes for wave 1

Read this with your job block. Where it differs from prompts/JOBS.md, this file wins.

## Everyone
- Use the scaffold helpers in `dj.config` and `dj.files` for settings, folder walks, track ids and long paths. See "Library folder" in docs/CONTRACTS.md. The library can be any folder; never hardcode or write to it.
- Tests that touch data set `DJ_DATA_DIR` and `DJ_ENV_FILE` to a temp folder. Other jobs share the real `%LOCALAPPDATA%\ai-dj`.
- `scripts/check.ps1` runs in seconds. Keep it that way: mark anything that loads a model or takes over 5 s with an opt-in environment variable, and run it yourself before you report.
- Other jobs are using this PC at the same time. Don't stop processes you didn't start, and don't use more than 4 worker processes.
- App work: `npm run dev:mock -- --remote-debugging-port=<port>`, then `node scripts/shot.mjs --port <port>` for screenshots, sizes and page scripts. Ports: E 9341, F 9342, G 9343. Close your app when done.

## A Analysis
- All 20 test songs are `.opus`. soundfile reads them; keep ffmpeg as the fallback for formats it can't.
- On the click fixture beat_this gets the beats right but misplaces some downbeats near the start. Pick the bar position by vote over the whole track.
- Build `waveform()` too, cached as `waveform.json`.
- The CLI loop in `__main__.py` is mine. Expose `analyze_many(paths, force=False, workers=4)` with the progress bar and table, and I'll wire it in at merge.

## B Live engine
- `Engine.state()` feeds `GET /state` and the deck positions in the 1 Hz `clock` event.
- A 30-minute run is for your final check only. Use short runs while you work.

## C Brain
- Follow the scan rules in "Library folder". Test them: unplugged folder, unreadable subfolder, duplicates, renamed file, switching to another folder and back.
- When the library folder changes, tracks outside it leave the library but their plays and cached analysis stay.
- There is no playlist URL yet, so test with a saved metadata sample and leave the real one for the gate.

## D Cover art
- Opus and Ogg covers are base64 FLAC pictures in the `metadata_block_picture` tag.
- The fixture covers are flat colour blocks. The palettes in `now_playing_*.json` were chosen by hand for looks; where docs/VISUALIZER.md gives a different role, the spec wins. Say so in your handoff.

## E Server
- Keep `READY`, `--exit-with-parent`, CORS and `/library` working as they do in the scaffold.
- Build against the `Engine` stub, turning `NotImplementedError` into a 501.

## F UI shell
- `app/src/shared/engine-client.ts` already has the REST calls, store, clock and reconnect. Covers need the token, so load them with `imageUrl()`.
- The empty state's folder picker calls `window.dj.pickFolder()` then `setLibrary()`, and shows `LibraryInfo.message` when a folder can't be used.
- Extrapolate playheads from `clock.deck_a` and `deck_b`.

## G Visualizer
- Drive everything from `client.telemetry`, `client.history` and `client.audibleMs()`.
- Feed `vizBus` from the client's `transition` and `fx` events inside `<Visualizer />`.
- three is 0.187 because postprocessing doesn't support 0.188 yet.
- The display ran the placeholder at 180 fps, so take the frame budget from the measured refresh rate.
