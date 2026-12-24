# Job H handoff: wild moves

How a change is chosen, all tables and older rounds are in `h-details.md`.

## What works
- 19 tricks in `transitions/wild/`, six clean moves. `enable("line_trade", False)` turns a trick off.
- A clean mix that passes `rules.veto` on its audio is ready first. Then up to three tricks are tried.
- `lines.heard` finds where a voice may be left: measured sentence ends, and weak ones where a wait is over 8 bars.
  A weak end needs a full stop, or two of: comma, capital, 0.5 s to the next word, a two-bar line. A dip in a voice that
  never stops needs 150 ms too, and no held note or missed words around it. The planner takes a measured end first and
  logs "on a weak line end at ...".
- A song comes in on measured ends only (`lines.sure`).
- Chaos 3: about every second mix is a trick (35 / 75 / 100% after 0 / 1 / 2 normal mixes). The last trick is never next,
  also with normal mixes in between and in Go crazy. If only that one fits, the mix stays clean.
- Songs leave by about 100 s when a passing exit exists. Clean moves are compared, so `echo_out` is no longer nearly all of them.
- Entries are weighed on level, bass and first words 4 to 8 s after the drop.
- `replay(ctx, settings(ctx))` gives the same mix.

## How to test
From `engine/`: `pytest tests/engine` (about 9 minutes at low priority).
A silent live session: `python tests/engine/wild/session_run.py --go-crazy`, with `DJ_LIBRARY` and `DJ_DATA_DIR` set.
A pair to listen to: `python -m dj render-moves <a> <b>`.

## Known limits
- `bass_swap` and `drop_on_4` came up 0 times in 33 clean pairs of the old songs (4 before).
- **Weak ends are still used in 80 of 240 line-ups** (111 before), all logged. Of the ten new songs it is 63 of 120, because
  Taste, Mask Off, Gold Digger, Get Low and F Problems have no measured end in the usual window. Old songs: 17 of 120.
  They rest on Whisper's words and nobody has listened to them. Shortest: Taste 63.4 s, Mask Off 77.1 and 97.0 s.
- Exits, median / 90% / worst: new songs 80 / 91 / 99 s (no change), old songs 87 / 103 / 140 s (was 81 / 103 / 106).
  The 140 s is What You Know, with no safe end before it. Longest stretch without an end: Gold Digger 135 s.
- Get Low now comes in at 134 or 153 s, not at 20 s: its measured ends start there.
- Tricks at chaos 3: 42 of 100 mixes in a simulated run of the old songs, 22 of 60 of the new. On 13 of 24 new pairs no trick fits at all.
- Yeah! is still entered at 1.5 s, 29 s before its first verse.
- `beat_repeat` is about half or more of the tricks when each pair is taken alone.
- Songs without stems or lyrics get fewer entries and exits.
- Nobody has listened to this round.

## What other code must know
- `dj.engine.lines` is new. Use `lines.voice_map(track_id, analysis)` to leave a song and `entering=True` to come in, not `lyrics.voice_map`.
  `mixplan` doesn't yet.
- `points.MAX_PLAY_S` is 100 (was 120), `live.WILD_PREP_S` 12 (was 20). `points.landing_cost`, `thinned`, `bass` are new.
- `rules.build_db` is new and part of the `tempo_jump` check. `Part.landing` now weighs `weak_landing`.
- `planner.last_trick(recent)` is the trick that may not come next. At chaos 3 the pace counts every trick, at 1 and 2 only
  the wild tier, and the falling-energy gate is off at 3.
- A clean recipe must store `exit_beat`, `carry` and `voice_beat`.
- `plan_transition` without history gives a different move per pair, always the same one for the same pair.
