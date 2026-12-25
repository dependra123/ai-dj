# Add a song (no single command yet)
Put the audio file in your library folder (`DJ_LIBRARY` in `engine/.env`), then run from `engine/`:
1. `uv run python -m dj scan` (adds it to the library)
2. `uv run python -m dj analyze "<file>"` (beat and section map)
3. `uv run python -m dj stems "<file>"` (stems and timed lyrics; slow)
4. `uv run python -m dj tag-lyrics` (tags; needs `TAG_LLM_KEY` in `engine/.env`, or `KIMI_LLM_KEY` for the Kimi backend)
No step needs a GPU; analysis, stems and lyrics run on the CPU.
Missing for one command: a `dj add <file>` that runs these four in order.
