# Contract requests from job B (live engine)

1. `engine/pyproject.toml`: list `numba` as a direct dependency. It is installed today only because librosa needs it.
   The audio callback and the EQ, filter, echo and limiter kernels are compiled with it, so playback can't run without it.
   No new download. PyInstaller (job K) must bundle numba and llvmlite.
2. Please define `lock`. No document says what it does. The engine treats locked as "stay on this song until its last
   phrase start; skip still works". Tell me if it should mean "keep the lined-up next song" instead.
3. `beat.is_phrase` (job G's request): in `Engine._telemetry`, it is `place < 1 and grid.bar_index(number) in analysis.phrases`.
