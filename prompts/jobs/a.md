# Job A: Analysis

You are job A (Analysis) on branch job/a-analysis. Read prompts/jobs/every-job.md, then only docs/CONTRACTS.md section 1.
You own engine/dj/analysis/ and engine/tests/analysis/.
Build dj.analysis.analyze(path) -> Analysis per CONTRACTS section 1, cached per section 1:
- Decode with soundfile, ffmpeg fallback for mp3/m4a. Mono 22.05 kHz for analysis.
- Beats + downbeats with beat_this on CPU. Fold BPM into 70-180 for rap (halve/double), keep the grid consistent.
- Phrases: every 8 bars from the first strong downbeat; snap to section changes when within 1 bar.
- Sections: novelty curve on chroma + RMS, label intro/verse/hook/outro by repetition and energy (hooks repeat).
- Energy per bar (RMS + onset density, normalized per track). Key via librosa chroma + Krumhansl profiles, output Camelot.
- Vocal spans: until stems exist, use a mid-band harmonic energy heuristic and mark confidence low.
- Loudness with pyloudnorm, gain_db_to_target for -14 LUFS.
- CLI `python -m dj analyze <file|folder>` with a progress bar, 4 worker processes.
- Support grid_override from a nudge.
Tests: the click fixture gives 120.0 BPM and downbeats within 10 ms.
Done when: all 20 files in test_audio analyse and cache, a second run is instant, and you print a table of BPM, key, first downbeat, phrase count per file.
