# Local AI sound generators (set up 2026-12-22)

Both work on this PC. **Job J should use ACE-Step on Vulkan**, with the effects bank as the fallback.

## What is installed

| What | Where | Disk |
|---|---|---|
| Stable Audio 3 Small-SFX and Small-Music weights, one shared t5gemma text encoder | `%LOCALAPPDATA%\ai-dj\models\sa3\` (`sfx\`, `music\`, `t5gemma-b-b-ul2\`) | 5.76 GB |
| Its environment: official code pinned to `4007b6f2987bcb760626c2b4ae3e3541753984e9`, Python 3.12, torch and torchaudio 2.7.1 CPU, PyPI dependencies (`uv.lock`) | `tools\sa3\.venv\` (not in git) | 1.48 GB |
| ACE-Step 1.5 GGUF models (LM 4B Q8, DiT turbo Q8, Qwen3 embedding Q8, VAE BF16) | `%LOCALAPPDATA%\ai-dj\models\acestep\gguf\` | 8.13 GB |
| acestep.cpp prebuilt Windows binaries, Vulkan and CPU (no CUDA DLL) | `%LOCALAPPDATA%\ai-dj\models\acestep\bin\` | 0.06 GB |

Total about 15.4 GB (decimal), not counting uv's own download cache. 90 GiB free on C: afterwards.

Nothing was installed system-wide. Use: `tools/sa3/README.md` and `tools/acestep/README.md`.

## Smoke tests (i7-13700KF, RX 6800 XT)

Other jobs were using the CPU at the same time, so take the times as rough. One run each.

| Clip in `out/ai-smoke/` | Generator, backend | Asked / got | Time |
|---|---|---|---|
| `sa3-sfx-riser.wav` | SA3 Small-SFX, CPU | 8 s / 8.00 s | 42 s wall (first run: load 35 s, generate 6.1 s) |
| `sa3-sfx-drum-fill.wav` | SA3 Small-SFX, CPU | 4 s / 4.00 s | 14 s wall (load 8 s, generate 4.9 s) |
| `acestep-drum-break-vulkan.wav` | ACE-Step, Vulkan | 12 s / **11.20 s** | 13.5 s (LM 7.5, synth 6.0); the first run took 19.9 s and gave 11.44 s |

Extra clips, not asked for:

| Clip | What it shows | Time |
|---|---|---|
| `sa3-music-drum-fill.wav` | the Small-Music model works (same fill prompt) | 14 s wall |
| `acestep-drum-break-vulkan-nolm.wav` | ACE-Step without the LM: exactly 12.00 s | about 5 s |

**Listen to them: how they sound has not been judged by anyone.**

### Measurements

| Clip | Sample rate | Peak | RMS | Samples at full scale |
|---|---|---|---|---|
| `sa3-sfx-riser.wav` | 44.1 kHz stereo | -8.5 dBFS | -26.7 dBFS | 0 |
| `sa3-sfx-drum-fill.wav` | 44.1 kHz stereo | -3.0 dBFS | -23.5 dBFS | 0 |
| `sa3-music-drum-fill.wav` | 44.1 kHz stereo | -1.5 dBFS | -24.4 dBFS | 0 |
| `acestep-drum-break-vulkan.wav` | 48 kHz stereo | 0 dBFS | -17.5 dBFS | 12 (longest run 3) |
| `acestep-drum-break-vulkan-nolm.wav` | 48 kHz stereo | 0 dBFS | -17.6 dBFS | about 13 to 17 (longest run 8) |

None is silent. **The ACE-Step clips are very slightly clipped**: acestep.cpp normalises to full scale and
flattens the loudest 10 samples per million by default, and its CLI ignores the setting that turns this off.

### Vulkan and VRAM

The log (`out/ai-smoke/acestep-drum-break-vulkan.log`) shows
`ggml_vulkan: 0 = AMD Radeon RX 6800 XT (AMD proprietary driver)`, and the LM, text encoder, condition
encoder, detokenizer, DiT and VAE each loading on `Vulkan0`. There was no CPU fallback.

Peak dedicated VRAM, sampled from Windows GPU counters about once a second (short spikes can be missed):
`ace-lm` 6.61 GiB, `ace-synth` 1.60 GiB. The two stages run one after the other.

## For job J

- Use ACE-Step Vulkan through `tools/acestep/run.ps1`, or `ace-server` on 127.0.0.1.
- Don't rely on the LM route for length. It chooses its own number of audio codes and seeds itself randomly.
  Either skip the LM (exact length, repeatable by seed; judge the sound first) or ask for extra and trim.
- BPM and key are passed to the model. **Whether the output really is at 95 BPM in A minor was not measured.**
  Run it through the analysis code before trusting it.
- Lower the level of every clip after generation (the engine's -14 LUFS match does this).
- Stable Audio 3 (CPU) is for the offline bank. It has no BPM or key control.

## Checks

- Every model file matches Hugging Face: sizes for all, SHA-256 for the large weights and tokenizers
  (ACE-Step SHA-256 compared by the first 16 hex digits).
- acestep.cpp binaries: Windows Defender folder scan found no threats. SHA-256 sums are in
  `tools/acestep/README.md`, and `run.ps1` refuses to run if they differ. They are unsigned files from the
  author's personal server; a clean scan does not prove they are safe.
- `ace-server` started, answered `/health`, and listened on 127.0.0.1 only. It was stopped again.
- SA3 with the same seed gave a byte-identical file.
- `ruff check` with the engine's settings passes on `tools/sa3`; no download-tool names found.

## Problems hit, and what was not tested

- The Hugging Face Xet transfer ran at about 0.7 MB/s. The download was restarted with `HF_HUB_DISABLE_XET=1`
  (plain HTTPS, about 33 MB/s).
- SA3 prints harmless warnings (no `flash_attn`, `weight_norm` deprecation).
- Not tested: ACE-Step on CPU (Vulkan worked), generating through the server's API, clips longer than
  12 s, and SA3 near its 120 s limit.
- `scripts/check.ps1` was not run: it runs codegen and syncs the engine's venv, which this task was not to
  touch.
