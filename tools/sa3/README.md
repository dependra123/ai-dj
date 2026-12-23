# Stable Audio 3 Small (SFX and Music), CPU

Offline text-to-audio for the effects bank. Its own uv project (Python 3.12, CPU torch), apart from the
engine's venv. Code: https://github.com/Stability-AI/stable-audio-3 (MIT), pinned in `pyproject.toml`.

```
uv run --project tools/sa3 python -m sa3 --model sfx --prompt "hip hop DJ riser" --seconds 8 --seed 1 --out x.wav
uv run --project tools/sa3 python -m sa3.batch jobs.json --threads 4   # many clips, one model load
uv run --project tools/sa3 python -m sa3.download     # once, needs `hf auth login` done by you
```

- `--model` is `sfx` or `music`; `--seconds` up to 120. Output is 44.1 kHz stereo 24-bit WAV.
- A clip whose peak is above -1 dBFS is turned down to -1 dBFS. Quieter clips are left as they are.
- The official `generate()` clamps to full scale first; we keep the output from before that clamp, so
  loud clips are turned down instead of flattened.
- `sa3.batch` takes a JSON list of `{model, prompt, seconds, seed, out}`, runs at below-normal priority and
  writes each clip under its final name only when complete. The effects bank (`engine/dj/ai/fxbank`) uses it.
- Generation is offline (`HF_HUB_OFFLINE=1`).
- No BPM or key control: stretch and pitch-shift clips afterwards.
- Weights are under `%LOCALAPPDATA%\ai-dj\models\sa3\` (`sfx\`, `music\`, and one shared
  `t5gemma-b-b-ul2\`). Licenses: Stability AI Community License and Gemma terms (`LICENSE*.md` beside
  the weights).
