# Contract and engine requests from job H (wild moves)

The engine now handles preparation time, the decoded stem budget, measured breaths and the clean backup.
The no-moves test is fixed. The session uses the existing ChaosDial interface.

## Brain and session

- Keep `drop_on_1` last in the set builder too. The live engine treats even a planned one as a last resort.
- `filter_fade` is now 2 bars, not 4 to 8. A planned `bars` of 8 is harmless, but 2 is what plays.
- `last_line` is a new clean move the engine falls back to. The set builder needn't plan it, but may see it in history.
- For history and simulation use the final `next_up.transition.in_at_s` for the transition that played.
  A clean backup can be announced first and then replaced. The rendered entry may be many bars past the
  original cue. Keep the original cue separately for replay.
- Pick neighbours by key before choosing tricks. `wild.song.fits_over` checks natural pitch over the actual span.

## Lead and replay

1. Document `dj.analysis.lyrics.safe_cut(track_id, beat) -> bool` (true only at a breath),
   `.load(track_id) -> Lyrics | None`
   and `dj.analysis.stems.stem_levels(track_id)`. Cache files: `lyrics.json`, `transcript.json`, `stems/levels.json`,
   `stems/chroma.json`.
2. Save wild settings including `mute_from`, both original cues, BPMs, `bars`, `fold` and `seed`.
   For clean echo plans preserve `ctx.exit_beat`.
   For every plan keep `ctx.carry` (bars of old drums after the drop) and `ctx.voice_beat` (song beats the new song plays
   without its voice). Clean plans can't be replayed without them. Missing lyrics now produce a rule 1 problem.
3. The approved samples used Whisper `medium.en`. The job prompt still says `small`.

## Analysis and mixplan

- `dj/engine/lines.py` corrects `Lyrics.ends` when a mix is planned: no ends on pickup words, more ends in long waits.
  It belongs in `dj.analysis.lyrics`, so every caller gets the same ends. Until then `mixplan` calls `lines.voice_map` (with `entering=True` for the incoming song), done on job/m-live.
