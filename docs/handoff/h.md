# Job H handoff: wild moves

**Done**
- `python -m dj stems <folder>`: Demucs, then word timings, resumable. `lyrics.safe_cut(track_id, beat)`.
- 19 moves, all on, in `transitions/wild/`. `enable("line_trade", False)` turns one off.
- Every move is `choose` -> plain JSON settings -> `build`, so `replay(ctx, settings(ctx))` gives the same mix (jobs M, N).
- `python -m dj render-moves <a> <b>` writes `out/moves/*.wav` and a JSON with settings, timing and problems.
- `wild/rules.py` measures the feedback rules on any rendered plan. Each has a test on a mix broken on purpose.
- Breath rule: a voice starts and stops only where the vocal stem is 20 dB down for 150 ms. Exceptions: hook chops, echo throws.
- Leaving also needs the end of a sentence (`Lyrics.finished`): a rest of 0.6 s, or a shorter one clearly longer than
  the gaps inside that line. The echoed word follows the same rule.
- Natural pitch: nothing is shifted. A voice goes over another song only with the same, relative or neighbouring key and
  its own pitch ranked 1st or 2nd of 12 against that melody.

## How a change is chosen now
- A clean mix that passes the rules on its rendered audio goes on the timeline first. Only then are tricks scored and
  rendered. A trick that breaks a rule gives way to another, up to three, and the clean mix stays if none passes.
- Rules on the rendered audio (`rules.veto`): one voice at a time, voices cut only at breaths, one bassline, something
  carries over the change, no hole over half a beat from 2 bars before to 2 bars after (also above 300 Hz).
  A rest the song has itself counts. The old side is also held against the 12 bars before it.
- When the new song rests after the drop, the mix is rendered again with old drums on its beat (`ctx.carry`, up to 3 bars).
- Backspin, brake, title echo and stutter may take at most 5 dB off the old song's last beat. A loud drop is fine.
- A skip compares the landing times of every clean move and `last_line`, and takes the soonest that passes.
- A trick lost to a pause is looked at again on play. A trick played twice in the last nine changes waits if others fit.
- `last_line` is the last resort: any bar line, the old line finishes and echoes over the old drums, which play on into
  a new song with an empty opening. It tries 12 spots, then the least bad one and logs `last_resort`.
- Without lyrics the vocal stem's levels are used, then the analysed spans with a margin, else it counts as singing.
- An entry leaves 60 s of the new song (75% of a short one).
- Tricks keep the old groove: brake and backspin are one beat, melody only, high-passed. The stutter rolls over a full bar
  of old drums. The beat repeat is one bar, 1 beat down to 1/8, over the bass and kick.

## Live check
From `engine/` with `DJ_LIBRARY` on the test library and `DJ_DATA_DIR` on this worktree's `out/full`:
`python tests/engine/wild/session_run.py [--go-crazy]`. 32 songs by tempo, chaos 3, seed 3, no sound, 45 minutes each.

| | Natural | Go crazy every pair |
| --- | --- | --- |
| Changes | 23 | 25 |
| Tricks landed within 20 ms | 2 of 2 | 14 of 14, worst 18.8 ms |
| Crashes, late, underruns, bare cuts, holes | 0 | 0 |
| Mixes rejected after rendering | 22 | 33 |

All 992 ordered pairs with clean moves only: 978 got a mix that passes the rules. The other 14 (1.4%) took the least bad
spot, with a rest of 0.33 to 0.62 s: 13 after the drop, one across it (Just A Lil Bit into In My Feelings). 11 of the 14 go
into In My Feelings. 730 (74%) used `echo_out`, 78 `last_line`.

Skip, seconds from the press to the drop:

| | Median | 90% | Worst |
| --- | --- | --- | --- |
| Planned, 992 pairs, before rendering | 15.1 | 47.8 | 145.2 |
| Rendered and checked, 284 random skips | 17.5 to 19.1 | 49 to 59 | 147.7 |

## Limits
- Silent checks only. Nobody has listened to the reworked tricks, `last_line` or the gentler filter fade (300 Hz, was 650).
- `echo_out` is still most of the clean changes, because the others need a gap in the voice or close tempos.
- A skip still waits long where the singer has no finished sentence for a while.
- The hole check is broken up by any 10 ms tick, so a rest with a lone click in it can pass. On 225 pairs with ticks
  ignored, one had such a rest (0.45 s, after the drop).
- Songs without stems can't borrow drums, so `echo_out` there still fades to near nothing before the drop.
- A song with up to about 13 s left when the next one arrives still just runs out, and the next one starts.
- `line_trade`, `melody_join` and `same_song_switch` rarely or never find a spot in these songs.
- `tempo_jump`'s `bridge` slot (acestep clip) and `pieces.sound` / `tag_drop` have no real sounds yet.
- The pitch score is noisy (a song's own voice passes over its own melody 55% of the time). It errs towards no.
