# ACE-Step 1.5 through acestep.cpp

Local text-to-music that takes a length, BPM and key as input, on the GPU through Vulkan. Used to make bridges.

## Run

```
pwsh tools/acestep/run.ps1 -Caption "hip hop drum break, instrumental" -Seconds 12 -Bpm 95 -Key "A minor" -Seed 1 -Out out/ai-smoke/x.wav
pwsh tools/acestep/run.ps1 -Caption "..." -Out x.wav -Device CPU
pwsh tools/acestep/run.ps1 -Serve            # web UI and API on http://127.0.0.1:8085, Ctrl+C to stop
```

- `-Device` is `Vulkan0` (default) or `CPU`. A log is written next to the WAV. The script fails if the log
  shows a backend other than the one asked for.
- `-Seconds` is 10 to 600 (the model's own range).
- CLI mode runs `ace-lm` (request to audio codes) then `ace-synth` (codes to 48 kHz stereo WAV).
- **Length is not exact.** The language model chooses how many audio codes to emit: two runs asked for 12 s
  gave 11.44 s and 11.20 s. It also seeds itself randomly, so `-Seed` does not reproduce a clip.
  Running `ace-synth` directly on a request that has no `audio_codes` (no LM) gave exactly 12.00 s, the same
  file for the same seed, in about 5 s; how it sounds compared with the LM route has not been judged.
- **Peaks are clipped.** `ace-synth` normalises to full scale and flattens the loudest 10 samples per
  million. The CLI ignores the request's `peak_clip` field (the server reads it). Turn clips down after.
- `-Serve` binds to 127.0.0.1 only. The server has no authentication, so never expose it. The upstream
  `server.cmd` binds to 0.0.0.0: don't use it.

## Where things live

Under `%LOCALAPPDATA%\ai-dj\models\acestep\`:

- `gguf\` models from https://huggingface.co/Serveurperso/ACE-Step-1.5-GGUF:
  `acestep-5Hz-lm-4B-Q8_0.gguf`, `acestep-v15-turbo-Q8_0.gguf`, `Qwen3-Embedding-0.6B-Q8_0.gguf`, `vae-BF16.gguf`
- `bin\` prebuilt Windows binaries

## Binaries: where they came from

https://www.serveurperso.com/temp/acestep.cpp-win64/build/Release/ (linked from the README of
https://github.com/ServeurpersoCom/acestep.cpp), dated 2026-12-17 on the server, fetched 2026-12-22.
They are **unsigned files from the author's personal server**. The folder was scanned with Windows Defender
(`MpCmdRun.exe -Scan -ScanType 3`) before first run: no threats. A scan is not proof they are safe.
`ggml-cuda.dll` was left out. `run.ps1` refuses to start if any file differs from these SHA-256 sums:

```
52b5e0d5ca85226b580e8dba5bdb1cafa4a36ed3f31b6d34f9fa5399cfcfcf99  ace-lm.exe
823b7443f01318dde93d8378878a213cfb57908b2354c580bc4797e093656c2b  ace-server.exe
c61a08e7ca9208ddca362df5ce6fb669f8a5bde6121c5bb50de3158227f5dbd6  ace-synth.exe
5e9307e72737e28961ee658c35a3d37e45d181da26f605495dece05b5db9d3d7  ggml-base.dll
0c05e8d0d7224f7eb23c9491dd26a507a1545beabeb59f4182e57c2bcf9f95aa  ggml-cpu-alderlake.dll
7c0aa120de81df3a8e55ce0f01bc2d711e30f4c8318154ea7944b182a6293a27  ggml-cpu-cannonlake.dll
efdfdc581d7fadc748637822252d003475db7e36bfdbc8e9a1b923b2b353c5e2  ggml-cpu-cascadelake.dll
ffbe622b33e2a84721e204df43bffd45a1830426911ea9f2d11f5bcd78df188e  ggml-cpu-haswell.dll
20d83d152b70d684eb9942a9e450b66d7e5b261d88ff6189b7315e2ce307f501  ggml-cpu-icelake.dll
e45668747ba9f6c8388adb8178f4223088d1df675aabbe11dd49c73d7a60f556  ggml-cpu-sandybridge.dll
811ae36f619b0fd40bf1d8ccc315efa3a0042643b2f9c8d5298abc0357845caf  ggml-cpu-skylakex.dll
beafc6a8aae9e5120d755d17259a4245fde16a457d9d9a0d876d5a21f488db6b  ggml-cpu-sse42.dll
bb5d88f8af148cd63771c9fd9511e3aa4048d9f93222ff2427f21a19b84f50d6  ggml-cpu-x64.dll
2dfb3ee836f8d779a126815226da489f4eb4fe534acff00e3cb46b225705fa06  ggml-vulkan.dll
53270835b2c3fded44a3ee468953fce77e9abcecbeacdb29b44210fafd71178c  ggml.dll
```

If the author rebuilds, download again only with the user's OK, rescan, and replace the sums.
