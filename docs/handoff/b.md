# Job B: live engine

## Works
- `python -m dj blend <a> <b> --out mix.wav [--transition ...]`: all five clean moves, prints cue points and BPMs.
- `Engine(config, *, tracks, art, chaos, output, seed)`; all keywords optional. Everything in CONTRACTS section 3, plus `stats()`.
- Threads: render (ring kept 2 s ahead), events (60 Hz, the only one that calls subscribers), control (picks, loads, pre-renders).
- The callback is numba machine code: no Python, GIL, locks or allocation. Pause fades in the callback, so it is instant.
- A transition is rendered to samples beforehand by `mixdown.py`; live and offline use the same code.
- Song choice: queue, then `plan()`, then its own pick after 8 s. Late, stale or missing plans are fine. A plan's `out_at_s` is
  moved to the nearest safe phrase start and the reason says so. Blends over 8% BPM become cuts.
- A sound device that stops is reopened after 3 s or more (tested by aborting the stream). Changing the Windows default isn't followed.
- pedalboard's cheap stretcher ruins bass and its good one drifts up to 2 ms per second. `stretch.py` works around the drift
  with measured hop ratios (pedalboard 0.9.26). Rerun `tests/engine/test_dsp.py` after any upgrade.
- `align.py` shifts the incoming cue by up to 19 ms so the drums hit together, not just the grids.
- `skip` holds until the next song takes over, whatever is queued, planned or nudged meanwhile. If a new render would leave
  later than the lined-up mix, that mix stays. Go crazy holds until a mix made for it plays. A lock beats a plan's exit time.
- A song that won't load is left alone for 60 s. After 3 failures in a row it looks like a lost drive: the queue is kept and
  one song is tried after 5 s, doubling up to 20 s. Play, queue and skip try at once. The first try is a
  song from outside the queue (the plan's, or its own pick). If that loads, the queue goes on and whatever fails again is dropped.
- A move that fails to render is dropped for that pair of songs only. If lining up a pair raises twice (planner, `fit`,
  `old_until`, chaos dial), only echo_out and drop_on_1 are tried; if that raises too, the song is skipped for 60 s.
- A clip keeps its own tempo for the 12 ms before its first beat and past its last, so cuts are never stretched. All 380
  ordered test-song pairs render all four cuts (timing only, on silent audio).
- With `vocal_confidence` 0.5 or more, a blend or fade never overlaps a line. A move tries 3 phrase starts, then the next
  move gets its turn. `python -m dj blend` renders the move you ask for and doesn't check this.
## For job H and the lead
- The plan language is documented in `transitions/__init__.py`. Audio functions go in `fx/`, moves in `transitions/wild/`, then
  `register(...)`. `FxCue` becomes an `fx` event on its frame. `Overlay` lines up an FxRender's hit. Stems load by clip `source`.
- Optional on a move: `synced`, `cut_beat`, `old_until(ctx)`, `fit(ctx)`. Stubs left: `transitions/wild/`, `fx/moves.py`. Go crazy only logs until then.
- `Overlay` and stem clips are tested with synthetic audio only. `semitones` has never been run.
- Lead: pass `chaos=ChaosDial()` to `Engine`. `tracks` defaults to `dj.brain.Library`, art to `dj.art`.

## Test and results
    uv run pytest tests/engine                       # DJ_SLOW_TESTS=1 adds more tempos and real-time tests
    uv run python -m dj.engine.headless --minutes 30 --output silent   # null, silent or wasapi (audible)
- 30 min on the real WASAPI device with the output zeroed (`silent`), 20 test songs: 0 underruns, 0 device underflows, buffer
  never under 1.97 s, 19 mixes, telemetry 60.0 Hz (worst gap 197 ms), 10.5% of one core. All 11,571 checked 0.1 s chunks of solo
  playback matched the source files. Mixes were only bass_swap and echo_out; the drops had 2.5 min on the null output.
- That run used commit a757655. Later: cut rotation in the planner, telemetry stamp fix. Rechecked for 30 s silent, not 30 min.
- filter_fade has only been rendered offline and queued live, never played through live.
- Click track: untouched audio exact to the sample; stretched beats within 1 ms in the overlap, 5 ms in the ramp back.
- Real songs, 8 pairs: drum offset 0 to 1 ms in 6, 7 ms in 2 (11 to 20, 10 to 02), up to 15 ms before `align.py`.
## Open
- docs/MIX-FEEDBACK.md: blends are now 8 bars at most. Ducking the old vocal inside a blend isn't built. A bare drop is
  still in the rotation (`drop_on_1`), and a skip tries it first.
- I haven't heard any of it. Audible WASAPI playback, blends by ear and OBS sync still need checking (gates 2 and 3).
- Not run against job E's server, which merged after my last merge of main.
- Vocal spans are guesses (confidence 0.3). Until stems exist the engine prefers clean points but can cut a line.
