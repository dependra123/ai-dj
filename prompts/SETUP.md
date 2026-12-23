# SETUP (paste into Claude Code, plan mode, in the repo folder)

Set up this Windows PC to build the AI DJ app. Read CLAUDE.md and README-FIRST.md first.

1. Check what's installed and print a table (have / missing / version):
   `git --version`, `py -3.12 --version`, `node -v` (need 26), `ffmpeg -version`, `uv --version`, `pwsh -v`.
2. List the exact commands for what's missing and wait for my OK before running any of them. Use winget:
   ```
   winget install -e --id Git.Git
   winget install -e --id Python.Python.3.12
   winget install -e --id OpenJS.NodeJS
   winget install -e --id Gyan.FFmpeg
   winget install -e --id astral-sh.uv
   winget install -e --id Microsoft.PowerShell
   ```
   Only if a Python wheel later fails to build: `winget install -e --id Microsoft.VisualStudio.2022.BuildTools` with the "Desktop development with C++" workload. Ask first.
3. After installs, open a fresh shell and re-check versions. Then:
   `git config --global core.longpaths true`
4. Ask me for my music library folder path. Save it to `engine/.env` as `DJ_LIBRARY=<path>` and add `DJ_TEST_AUDIO=<absolute path of test_audio>` (the file is gitignored; the music never goes in git). Check `test_audio\` has at least 2 audio files; if not, tell me and wait.
5. Confirm the GPU path for the visualizer: after BUILD scaffolds the app, `chrome://gpu` inside Electron (`app.getGPUFeatureStatus()`) must show WebGL2 hardware accelerated. Note this as a check for later; don't install GPU drivers.
6. Don't install torch, Demucs, ACE-Step, Stable Audio 3 or anything else here. BUILD adds Python deps through uv with the CPU torch index, and prompts/AI-SETUP.md installs the AI sound generators.
7. Print a short summary: what was installed, versions, library path, anything that failed.

Never add a downloader, yt-dlp, or any tool that pulls audio from YouTube or YT Music.
