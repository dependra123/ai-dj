# Better voices on an AMD card

This optional tool runs BS-RoFormer in its own Python. It only reads local songs and local model files. There is no setup or download step. **The model's licence is unclear. Keep both the model and its output out of the repository and the installer.** That includes the resulting stems.

## From the engine

Use the existing separator folder under `%LOCALAPPDATA%\ai-dj\separator`. If you set `DJ_DATA_DIR`, the engine looks under that data folder instead.

* `venv-dml\Scripts\python.exe` runs torch-directml and audio-separator 0.49.1. Set the environment variable `DJ_SEPARATOR_PYTHON` to choose another interpreter.
* `models-dml` holds the existing audio-separator metadata, configuration and `model_bs_roformer_ep_317_sdr_12.9755.ckpt`. The tool checks SHA-256 `5b84f37e8d444c8cb30c79d77f613a41c05868ff9c9ac6c7049c00aefae115aa` and loads the checked bytes with `weights_only=True`.
* `voices\<track id>.flac` holds each finished voice at the song's original gain. The engine can reuse the voices made by the earlier batch.

With playback stopped, run `python -m dj.analysis.voices --one` from `engine` using the **engine** Python. Omit `--one` for all previously split songs. It uses the scanned library, or the configured music folder before the first scan. Demucs and Whisper weights must already be cached. A missing separator leaves the usual Demucs path available.

The new stems and measurements appear together in `cache\<track id>\voices-v1`. The previous files stay where they are so open handles keep working. This costs space for a second split. The model names, frame count and measured reconstruction error are in `models.json`. A set with a missing, short or cut-off stem isn't read: the song plays its Demucs stems, and the next upgrade pass makes the set again.

A new or saved voice is compared with the Demucs voice before it is used, and refused if it is silent, unrelated, far louder or quieter, or loses a stretch of about 10 seconds or more, wherever it starts. Where the new voice is quieter and what it left out matches the rest of the music, and the music is about as loud there as what is missing, Demucs was wrong and the voice is accepted. Digital silence is never accepted for a whole song where Demucs hears a voice, nor for about 10 seconds where Demucs's voice is a tenth of what plays or more.

A refused new voice is kept as `voices\<track id>.refused.flac`, and the three refused before it as `.refused.old1.flac` to `.old3`. A saved voice is never written over: one that is replaced is renamed to `<track id>.earlier1.flac` and so on.

If it can't be told who is wrong, the song keeps its Demucs stems. It is tried again a day later, and if refused again it is listed under `listen` in `separator\worker.json`, with the reason. The card isn't used on it again until the model or the check changes. To try it again, delete its entry. If you have listened to the refused voice and want it, run this from `engine` (the next run then makes its stems, without the check)

```
uv run python -m dj.analysis.voices --accept <track id>
```

By default the idle worker leaves the card alone, because it can't tell whether a game is using it, and only makes the quick splits. Set `DJ_VOICES_CARD_WAIT_S` in `engine/.env` (300 means after 5 minutes without music) to let it upgrade songs too. It notes the song it is on in `separator\worker.json`, so one that crashes it goes to the back of the line, also after the whole PC went down. A failed song rests 10 minutes, then twice as long each time, up to a day (an hour if the worker died on it). Closing the app isn't counted as a failure, though that song waits for the others. If `worker.json` can't be written, the server keeps these notes in memory until it closes. With no usable card only the upgrades rest; new songs are still split. Running the command by hand ignores the rests and the card wait. The error must be at or below −50 dB relative to the decoded stereo song at 44.1 kHz.

## Run just the separator

Use a UTF-8 job file like this. Give each song its own output path outside the library. Use unscaled stereo float WAVs at 44,100 Hz. The tool applies and undoes its own gain, so do not pass the already attenuated WAVs from the earlier batch.

```json
{
  "model_dir": "D:/dj-data/separator/models-dml",
  "songs": [
    {"input": "D:/dj-data/work/song.wav", "out": "D:/dj-data/voices/song.flac"}
  ]
}
```

From the repo root in PowerShell, run

```powershell
& "$env:LOCALAPPDATA\ai-dj\separator\venv-dml\Scripts\python.exe" tools\separator\split.py D:\dj-data\job.json
```

Each stdout line is a JSON event. A batch loads the model once. It splits attention into small slices and waits for each one so the card can reuse memory. Outputs are stereo 24-bit FLACs of the same frame count. Peaks outside the FLAC range are limited. The engine subtracts the saved voice and distributes any remaining peaks across the backing tracks.

On error the tool exits with a nonzero status. Check the last event for the missing file, card or memory problem. Fix it and rerun the same job. A complete output of the expected length is reused. Anything else under that name is kept as `<name>.old1.flac` (three at most) when the new one goes in. Use a fresh output path if the input changes. Files ending in `.part` are never treated as finished audio.
