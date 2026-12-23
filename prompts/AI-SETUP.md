# AI-SETUP (paste into Claude Code after BUILD step 1, while wave 1 runs)

You are the lead. Download, install and set up the two local AI sound generators on this PC, then prove each one works. Run the heavy steps through a `dj-builder` subagent in the background so wave 1 isn't held up. You own `tools/sa3/` and `tools/acestep/` until jobs L and J start; then they take over.

Rules:
- Get software and weights only from the projects' official pages: the ACE-Step 1.5 and acestep.cpp GitHub repos (and the download links their READMEs point to), and the official Stable Audio 3 and ACE-Step model pages on Hugging Face. Read each README first and follow it; don't guess URLs.
- List every download (name, source page, size) and every install before running it, and wait for my OK on the list.
- Models and binaries go under `%LOCALAPPDATA%\ai-dj\models\` (not in git). Check free disk space first; expect roughly 12 to 15 GB in total.
- Don't touch the engine's venv or pyproject. Each generator gets its own folder and environment.

## 1. Stable Audio 3 Small (SFX + Music), CPU
Two steps are mine, because they create an account and accept license terms. Stop and tell me exactly what to do, then wait:
1. Make a free Hugging Face account if I don't have one.
2. On the Stable Audio 3 Small-SFX and Small-Music model pages, accept the Stability AI Community License, and accept the Gemma terms its text encoder needs.
3. Create a read token on Hugging Face, then run `hf auth login` in this terminal and paste the token there myself. Never ask me to paste the token in chat, and never write it to a file in the repo.
Then you:
4. `tools/sa3/`: a separate uv project (Python 3.12, CPU torch from the CPU index) with Stability's official Stable Audio 3 inference code as the model card / repo describes. Download the Small-SFX and Small-Music weights and the text encoder into `%LOCALAPPDATA%\ai-dj\models\sa3\`.
5. Wrap it as a CLI: `uv run --project tools/sa3 python -m sa3 --model sfx|music --prompt "..." --seconds 8 --seed 1 --out x.wav`.
6. Smoke test: a 8 s "hip hop DJ riser, white noise sweep" and a 4 s "boom bap drum fill 90 BPM". Save to `out/ai-smoke/`, report time per clip on my i7-13700KF.

## 2. ACE-Step 1.5 via acestep.cpp, Vulkan first
1. Read the acestep.cpp README. Use its prebuilt Windows Vulkan binaries from the download link the README gives. If none is available, building from source needs Visual Studio Build Tools (C++) and the Vulkan SDK: list both and ask me before installing.
2. Download the model files the README lists (LM, text encoder, DiT turbo, VAE, about 7.7 GB) into `%LOCALAPPDATA%\ai-dj\models\acestep\`.
3. `tools/acestep/run.ps1` and a short README: how to start it (CLI or its local server), where models live, which backend it picked.
4. Smoke test on the GPU: a 12 s instrumental "hip hop drum break" at 95 BPM, key A minor. Confirm in its log that Vulkan picked the RX 6800 XT and didn't fall back to the CPU. Report time and VRAM use.
5. If Vulkan fails: show me the exact error, then run the same test on CPU and report the time. Don't try ROCm nightlies, ZLUDA or other GPU stacks without asking.

## 3. Report
Write `docs/ai-setup.md` and show me: what's installed and where, disk used, smoke-test times for each model and backend, the 3 smoke clips to listen to, and anything that failed. Mark which path job J should use (ACE-Step Vulkan, ACE-Step CPU, or bank only).
