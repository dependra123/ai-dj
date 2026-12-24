# Automatic voices

Session already starts a supervisor on its own thread and reads engine.state().playing.
The first worker now launches after 300 continuous quiet seconds by default.
DJ_VOICES_CARD_WAIT_S still overrides the delay. Invalid values use 300.
Playback resets the timer. Active workers check playback every 25 ms.
Closing the Windows job kills the worker and separator together.
The existing worker lock, pending queue, restart logic and atomic publication remain in use.

Before starting a song the automatic pass checks local RoFormer weights and YAML,
the htdemucs checkpoint and the Whisper cache. Missing files log a warning and skip
the pass without penalizing songs. The offline guards remain enabled.
Packaged builds still skip this worker.

Ruff and git diff checks passed. Python was inaccessible, so tests and live GPU
release remain unverified. The default Torch cache inspected lacked 955717e8-8726e21a.th.
