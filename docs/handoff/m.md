# Job M handoff

From engine with DJ_LIBRARY on test_audio and DJ_DATA_DIR on this worktree's out/full, run
`python -m dj.mixplan.cli --top 6 --limit 40 --workers 1`. Add `--verify` to replay or `--report` to read.
Pair files publish atomically. A stopped worker loses its unfinished pair. Replan the other pairs before use.

## Live integration
1. Call `mixplan.warm()` on a worker at session startup. Lookup returns None until the snapshot is ready.
2. Call `mixplan.refresh()` on a worker after planning, effects, analysis and stem generation changes and
   before exposing library changes including removals. Lookup never checks disk. Replan affected pairs.
3. In `Engine._line_up` outside skip, locked or safe mode, set
   `after = max(self._song_time(on_air) + 10, self._entered_s + points.MIN_PLAY_S)`.
   Ask `mixplan.best_recipe(on_air.song.id, song.id, 0, self._moves, after_s=after, down=thumbs_down)`.
   Offer eligible tricks to the dial and honor the exact move it approves.
4. Off the audio thread call `played = mixplan.replay(recipe, on_air.song, song, self._stems)`.
   Fall back to live planning on None or `DoesNotFit`. Replay checks samples and both joins.
5. Pass `planner.Choice(recipe.transition, played.ctx, False, recipe.reason)` and `ready=played.made` to
   `_place`. Skip drum locking, fitting and mixdown. `lands_at_s` is file resume time, `mix.entry_s` is entry.

## Engine and stems
- Rebuild old plans. Save exit_beat, carry and voice_beat. Beat repeats require last, missing bed means 1.
- Both cues and the chosen source stay on phrases. Use full renders. Filter fades run two bars after any wait.
- Job V's generation selects stems, levels, chroma and lyrics. Analysis stays at the track root. Pin measurement,
  planning and replay, including loader threads. The live engine store must honor the pin and evict old stems.
- Keep H's check and veto. Mixplan also checks drum timing (20 ms), clipping, a one-bar level step and loss
  against each original in full and above 300 Hz. It catches 12 dB over 0.5 s and 6 dB integrated over two
  bars, including after or across the drop. The loss check alone rejected 20 rendered spots.

## Same 40 pairs
- Replanned 960 moves in 1,198 s on one process. 100 kept (90 before), one empty pair (7), 39 with calm (19).
  All seven old empties now have calm mixes. DIE TRYING into Favorite Lie is empty this time.
- 167 passed, 67 lost on selection. 317 rendered spots failed. Overlapping reasons were hole 313,
  silent_voice 68, cut_word 1, key_clash 1 and off_grid 1. 715 pair/move combinations never reached rendering.
  Their first reasons were no spot 552, tempo 56, off phrase 34, overlapping voices 31, missing pickup 30,
  no room 8 and drum alignment 4.
- All 100 loaded into the live book and replayed identically, one fresh process each. 47 delayed the new voice.
- All 7 listener-approved renders matched and passed mixplan alone. Engine rules reject 4 (see contract requests).
- 12 regression tests failed against HEAD and passed here. Job V simulated. No listening or live app test.
- check.cmd venv-m passed lint, types and 141 app tests. Pytest had 1,091 passes, 20 skips and one failure
  in test_no_measuring_process_stays_behind. The sandbox denied tasklist even for the current shell.
