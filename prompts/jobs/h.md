# Job H: Wild moves

You are job H (Wild moves) on branch job/h-wild. Read prompts/jobs/every-job.md, then only docs/MIX-FEEDBACK.md (the listener's verdicts outrank this spec), docs/PLAN.md "Transition library" and "When it goes wild".
You own engine/dj/engine/transitions/wild/, engine/dj/engine/fx/, engine/dj/analysis/stems.py.
1. Stem pass: `python -m dj stems <folder>` runs Demucs htdemucs on CPU, 2 tracks at a time, resumable, writes 44.1 kHz FLAC to the cache, marks stems_ready. Meant to run overnight.
2. FX: backspin, vinyl brake, stutter roll (1, 1/2, 1/4 beat), echo with feedback ramp, filter sweep, tag drop. Each is sample-accurate on the grid and emits an fx event.
3. Transitions in REGISTRY: intro_loop, backspin, vinyl_brake, stutter, same_song_switch, acapella_over_beat (key-shift vocal stem to target), double_drop, tempo_jump (hard cut or bridge slot).
4. `python -m dj render-moves <a> <b>` renders every move to out/moves/*.wav for listening.
5. Word timings: `dj.analysis.lyrics` runs faster-whisper on the vocal stem in the same overnight pass, cached by track id. Treat repeated, zero-length or silent words as "unknown". `safe_cut(track_id, beat)` says if a vocal edit is allowed there; every move uses it. You also own engine/dj/analysis/lyrics.py.
6. Also build the moves I approved in docs/MIX-FEEDBACK.md: line trading, beat-repeat chop, fake drop, vocal handover with an echo throw, tone play, Jersey flip. Add others from docs/MIX-LOG.md only once they're marked approved.
7. Every move must be repeatable from plain settings plus a seed. Job M stores and replays them.
Done when: in a logged 45-minute session at chaos 3, at least 9 of 10 wild moves land on the beat by your log's grid check, and I sign off on the WAVs.
