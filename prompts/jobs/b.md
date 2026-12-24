# Job B: Live engine

You are job B (Live engine) on branch job/b-engine. Read prompts/jobs/every-job.md, then only docs/CONTRACTS.md sections 1 and 3, docs/PLAN.md "Transition library".
You own engine/dj/engine/ and engine/tests/engine/. Until job A merges, read analysis from contracts/fixtures/analysis_click120.json and hand-made grids.
1. Offline first (phase 2): dj.engine.render_offline(a, b, "bass_swap", out_wav). Mix-out in A after its first hook on a phrase start (60-90 s), mix-in at B's first phrase. Stretch B to A's BPM with pedalboard's Rubber Band, 16-bar bass swap (B's low cut, swap on bar 8, A out by bar 16), ramp B back to its own BPM over 8 bars. Loudness-match first. Print points and BPMs.
2. Live (phase 3): two decks, 48 kHz float32, sounddevice WASAPI output, block 512.
   - Render thread prepares audio 2 s ahead into a lock-free ring buffer; the callback only copies. Count underruns and expose them.
   - Look-ahead scheduler places transitions on the beat grid in sample time.
   - Clean transitions: bass_swap, drop_on_1, drop_on_4, echo_out, filter_fade, in transitions/ with a REGISTRY.
   - Quick-mix: leave after verse + hook unless the brain says it's a banger.
   - Telemetry thread: reads a copy of the output, 2048-point FFT, 16 log bands 30 Hz-16 kHz, bass/mid/high, rms, onset (spectral flux, normalized), beat phase from the grid, at 60 Hz; stamps audible_at_ms = engine_ms + output latency. Emits transition and fx events per CONTRACTS section 4.
   - Engine methods per CONTRACTS section 3. Never call subscribers from the audio callback.
Done when: `python -m dj blend` renders a bass swap WAV between two test songs at different BPMs, and a 30-minute headless run on test_audio logs 0 underruns.
