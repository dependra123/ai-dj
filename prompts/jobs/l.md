# Job L: Effects bank (Stable Audio 3, wave 2)

You are job L (Effects bank) on branch job/l-fxbank. Read prompts/jobs/every-job.md, then only docs/MIX-FEEDBACK.md (the listener's verdicts outrank this spec), FxBank, FxClip and FxRender in docs/CONTRACTS.md.
You own engine/dj/ai/fxbank/, engine/tests/ai/fxbank/, tools/sa3/.
1. tools/sa3/: the separate uv project (own venv, CPU torch) that runs Stable Audio 3 Small-SFX and Small-Music as a CLI: prompt, seconds, seed, out path. Never add it to the engine's pyproject.
   prompts/AI-SETUP.md already set this up and smoke-tested it: read docs/ai-setup.md, reuse the tools/sa3 CLI and the weights in %LOCALAPPDATA%\ai-dj\models\sa3\. Don't reinstall. If the weights are missing, tell me; accepting the license and logging in to Hugging Face are mine to do.
2. FxBank.build(plan): runs the CLI as a subprocess, 2 at a time, resumable, overnight-friendly. Default plan:
   - Small-SFX: riser (8/12/16 s), downlifter, impact, sweep, reverse_cymbal, tape_stop, vinyl, rewind, glitch; no air horns; 12 seeds each, prompts focused on unpitched hip hop DJ FX.
   - Small-Music: drum_bridge, 2/4/8-bar hip hop drum fills and breaks at 90, 100, 140 BPM in the prompt; 8 seeds each. Treat the prompt BPM as a hint only.
3. Analyse every clip: real BPM and downbeats (dj.analysis) for musical clips, the hit point (largest transient, or the end of a riser), pitched or not (spectral flatness + chroma peak), LUFS. Normalize to -14 LUFS. Reject clips with clipping, silence or no clear hit. Write FxClip json + index.json.
4. FxBank.pick(kind, bars, bpm, camelot, seed): choose a clip, stretch it with pedalboard so its length fits the bars at the target BPM, pitch-shift pitched clips to the target key (max ±3 semitones, else pick another), return FxRender with hit_at_s for the engine to align on the downbeat.
5. `python -m dj fxbank audition` writes out/fxbank.html with players and metadata for every clip.
Done when: the default bank builds on CPU with build time logged, out/fxbank.html plays, and a test proves a riser's hit lands on the downbeat within 10 ms at 85, 100 and 140 BPM.
