# AI DJ

A Windows desktop app that mixes your own music files like an open-format club DJ, with a dark UI and a 3D
visualizer that takes its colours from each track's cover art and moves with the sound.

Work in progress. It plays only audio files you already have: it never downloads or rips music.

## Run it

Needs Windows 11, Node 26 and [uv](https://docs.astral.sh/uv/).

```
npm install
uv sync --project engine
npm run dev:mock             # the app with a stand-in engine
npm run dev                  # the app with the real engine
pwsh scripts/check.ps1       # lint, types and tests
```

Set `DJ_LIBRARY` in `engine/.env` to your music folder, or pick the folder in the app. The plan is in
[docs/PLAN.md](docs/PLAN.md).

## Credits

BPM data provided by [GetSongBPM](https://getsongbpm.com)
