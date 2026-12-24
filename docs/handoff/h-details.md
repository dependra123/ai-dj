# Job H details

Newest round first. The older text below is unchanged. Where they differ, the newest round is right.

## Stricter weak ends and chaos 3 (after 13e4f39)
Weak ends per 60 sampled pairs, before to after: new clean 31 to 31, new Go crazy 36 to 32, old clean 20 to 5, old Go crazy 24 to 12.
Forced mixes 0. Tricks with Go crazy: new 37 to 32, old 44 to 40. Line-up median / worst s: new clean 2.3 / 5.8 to 2.2 / 6.8,
old clean 2.0 / 7.4 to 2.2 / 13.8, on a busy PC.
Longest wait for an end, s: Mask Off 26, F Problems 82, Taste 65, Get Low 83, Heartless 99, Gold Digger 135, POWER 72.
Gone: F Problems 64.7 and 89.8 s, Yeah! 46.8 s, Mask Off 89.8 s.
The text below about weaker ends (bar position, dips of 60 ms) and the longest waits is out of date.

## Line ends and spread (c799c31), against f643ced
Same pairs in the same shuffled order, no history, no sound. A sample, not all 992 pairs. "Out" is the exit cue in the old song.
"Words" is the time from the drop to the first voice, sung shouts included.

| Set, mode | Pairs | | Moves | Tricks | Out median / 90% / worst s | Over 100 s | Words 90% / worst s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Old 32, clean | 33 | before | echo 28, bass_swap 3, drop_on_4 1, filter 1 | - | 93 / 120 / 137 | 16 | 14.5 / 22.2 |
| | | after | echo 19, filter 11, last_line 3 | - | 81 / 103 / 106 | 5 | 5.0 / 9.1 |
| New 10, clean | 27 | before | echo 27 | - | 91 / 182 / 207 | 13 | 16.5 / 17.2 |
| | | after | filter 14, echo 11, last_line 2 | - | 80 / 92 / 99 | 0 | 2.8 / 2.8 |
| Old 32, Go crazy | 22 | before | 7 kinds of trick or layer, echo 7 | 13 | 102 / 131 / 159 | 14 | 14.5 / 22.2 |
| | | after | beat_repeat 9, title_echo 5, 3 other tricks, echo 2, filter 2, last_line 1 | 17 | 81 / 103 / 105 | 4 | 4.0 / 5.1 |
| New 10, Go crazy | 22 | before | echo 18, beat_repeat 4 | 4 | 119 / 182 / 207 | 12 | 2.8 / 16.0 |
| | | after | beat_repeat 9, echo 6, filter 5, fake_drop 1, title_echo 1 | 11 | 72 / 97 / 99 | 0 | 2.7 / 2.8 |

Line-up time, median / 90% / worst s: old clean 1.5 / 3.9 / 5.2 to 2.1 / 3.4 / 6.8, new Go crazy 1.6 / 2.3 / 3.3 to 2.4 / 4.2 / 6.0.

Live sessions, the 10 new songs in the order of `e.log`, Go crazy, seed 3:
- Limits 20/32/55 s: 7 of 9 changes were tricks (6 of 9 in an earlier run of the same code, the choice depends on render time).
  Landings 26 to 64 s apart, last one at 418 s. Before: 17 to 20 minutes with 1 to 3 tricks.
- The app's own limits: 7 of 9 tricks, 26 to 115 s apart. POWER was the 115 s one. Cause not found.
- Both: no underruns, missing frames, holes or late starts. New drums within 20 ms in 7 of 7.

`tempo_jump`, median loss in the last 4 s, full / bass / bass on the last beat: new set 3.0 / 3.2 / 2.7 dB to 1.2 / 1.1 / 0.4, old set
4.4 / 4.5 / 11.3 to 2.5 / 1.4 / 3.4. F Problems into Yeah! found no spot in this check, so the reported pair was not reproduced.

Longest wait for a line end, s: Mask Off 147 to 18, F Problems 142 to 68, Taste 108 to 53, Get Low 165 to 83, Heartless 154 to 98,
Gold Digger 188 to 149, POWER 72 to 72.

Why it was all echo: f643ced let `echo_out` try every breath, and it was first in the list and taken as soon as it passed.
`filter_fade` lost to the song's own breakdown and `last_line` to its own high-pass on the drums. Why songs stayed long: too few
measured sentence ends.

How it works now:
- `lines.heard` drops ends on a pickup word when the next word follows within 0.55 s. Inside waits of over 8 bars it adds weaker ends:
  breaths at the end of two bars, before a capital, after a 0.5 s gap, and dips of about 9 dB in a voice that never goes silent.
  Those dips are looser than the 20 dB breath rule below.
- With no plan, skip or lock, all clean moves are compared: exit quality, then variety, then a cost (recency, distance from 75 s,
  a toss seeded by the pair, a bonus per move, a weak landing).
- `bass_swap` fits for Laugh Now Cry Later and 2 MUCH $ into No Idea, but loses on cost to moves that enter at 90 s.
- A song's own stop of up to 0.65 s near a change is no hole, unless it lies on the drop.
- `tempo_jump` may lose 3 dB, 4 dB of bass and 6 dB of bass on the last beat, against the old song.


## Sag follow-up
32 cached songs, no history or sound. Review baseline and serial rerun, 992 ordered pairs.
Forced mixes fell from 2 to 0 and exit cues past 120 s from 167 to 61. Rack City went from 27 late to 0,
Ballin' from 1 to 0. Line-up median / p90 went from 1.59 / 3.79 s to 1.15 / 1.78 s under different loads.
In eight matched stretch attempts, skipping drafts saved 3.66 s overall. One rejected stretch cost 2.69 s more.
Ballin' into DIE TRYING now rolls 3.2 dB over the preceding bar, bass 8.5, down from 5.5 and 12.1.
The three liked rolls passed unchanged. Remaining limits include 939 echoes and 211 drops after 120 s.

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
- A mix also fails when the new song opens more than 10 dB under the old one's last two bars, over any two of its first
  four bars. The planner then tries a phrase with a fuller opening. A sparse intro is used only when nothing fuller fits.
- `rules.losses` holds the mix against the two songs left alone, in full, above 300 Hz and below 150 Hz: 0.4 s that is
  15 dB down, two bars that lost 6 dB (9 dB of bass), or a new song that is 9 dB down for over a beat after the drop.
- `rules.silences`: 0.3 s of near silence anywhere in the mix fails, unless the song is silent there for all of it. A muted
  voice used to uncover a rest that its next line fills. `clean.uncovers` finds those rests in the stem levels, so no
  trick mutes the old voice across one and no entry holds the new voice back over one.
- A dip over 7.5 dB fails if it exceeds the song's own dip by over 2 dB at the drop. The last beat still has a 9 dB limit.
  Exceptions are fake drop, reverse swell, tone play and songs without stems. Prefer level exits within 45–120 s,
  then natural dips in that window. Explicit plans, locks and skips keep their timing.
- A beat repeat may be 6 dB over either the last bar or the last two, its bass 9 dB. Louder parts come down first.
- Every entry is on a phrase start of the new song's own grid, never at 0.0 s as such. When a line runs over that
  phrase start, the song comes in without its voice (`ctx.voice_beat`) until just before the next line, at most 8 bars, and
  only over a full beat (`Part.voice_in` for tricks). A clean move may also lay the old drums over a thin one, for up to
  4 bars. All of this needs stems; without them only quiet phrase starts count.
- A full bar inside a phrase (`plan_transition(any_bar=True)`) is tried after 12 failed spots, before the least bad mix.
- No change leaves within two bars before a hook or a line with the title, if another spot fits. A comma no longer ends a line.
- A clean move played twice in the last five changes waits while another passes.
- When the new song rests after the drop, the mix is rendered again with old drums on its beat (`ctx.carry`, up to 3 bars).
  The old melody comes along only when the keys fit.
- Every trick in `rules.KEEPS_LEVEL` may take at most 5 dB off the old song's last beat. A loud drop is fine. Fake drop and
  reverse swell are left out: there the dip is the point.
- A skip compares the landing times of every clean move and `last_line`, and takes the soonest that passes.
- A trick lost to a pause is looked at again on play, unless chaos is 0 and Go crazy is off. The mix that is ready stays:
  only a trick that lands no later replaces it.
- A trick played twice in the last nine changes waits if others fit.
- Line-ups render once per attempt at full quality, four clips at a time. Stretched clips stay cached up to 120 MB
  until `Engine.stop()`. A fault in the old song alone (`Fault.old`) rules out that exit
  for every entry. A failed mix whose exit has gone by is dropped, and near the end of a song the search stops in time
  to use the best one left.
- `last_line` is the last resort: any bar line, the old line finishes and echoes over the old drums, which play on into
  a new song with an empty opening. It tries 12 spots, then the least bad one and logs `last_resort`.
- Without lyrics the vocal stem's levels are used, then the analysed spans with a margin, else it counts as singing.
- An entry leaves 60 s of the new song (75% of a short one).
- Tricks keep the old groove: brake and backspin are one beat, melody only, high-passed. Both are refused when
  the old drums or bass are thin there. The stutter rolls over a full bar of old drums and bass, with no gap between chops.
- The beat repeat is one hit of the old song, 1 beat down to 1/8 over its last 1 or 2 bars, over its kick and bass. The last
  hit is the drop. The voice has finished its line before the roll.
- The filter fade is 2 bars, on the melody only. Kick and bass play up to the drop.
- `echo_out` and `last_line` run the old drums through the stop and a quieter bar past the drop.

## Earlier live check
From `engine/` with `DJ_LIBRARY` on the test library and `DJ_DATA_DIR` on this worktree's `out/full`:
`python tests/engine/wild/session_run.py [--go-crazy]`. 32 songs by tempo, chaos 3, seed 3, no sound, 45 minutes each.

| | Natural | Go crazy every pair |
| --- | --- | --- |
| Changes | 28 | 25 |
| Tricks | 3 | 13 |
| New drums within 20 ms of the grid | 3 of 3 | 12 of 13 |
| Crashes, late, underruns, holes | 0 | 0 |
| Mixes rejected after rendering | 55 | 44 |

The miss is stutter into Dark Thoughts, 33 ms. That song's own hits measure 26 ms there without any mix: they are
too dense for the measure.

Moves in the natural session: `echo_out` 9, `filter_fade` 7, `last_line` 7, one each of `drop_on_4`, `bass_swap`, `beat_repeat`,
`title_echo`, `intro_loop`. Twice a move came three times within six, `echo_out` and `last_line`: the others failed there and
only a bare cut was left.

All 992 ordered pairs with clean moves only, before and after the phrase rule:

| | Before | After |
| --- | --- | --- |
| No passing mix, least bad spot used | 3 | 0 |
| Entered inside a phrase | 29 of 331 sampled | 0 |
| Entered with the voice held back until a line begins | 0 | 597 (60%) |
| `echo_out` | 792 (80%) | 806 (81%) |
| `last_line`, `drop_on_4`, `filter_fade`, `bass_swap` | 32, rest 168 together | 87, 36, 34, 29 |

The pairs have no history, so `echo_out` stays the first choice there. The variety rule only shows in a session.

Skip, seconds from the press to the drop:

| | Median | 90% | Worst |
| --- | --- | --- | --- |
| Planned, 992 pairs, before rendering | 16.0 | 55.0 | 145.2 |
| Rendered and checked, 170 random skips | 17.4 to 22.9 | 55 to 62 | 147.7 |

The 90% was 48 planned before: a comma no longer counts as the end of a line. None was late and none used a mix that broke
a rule. The planned row was measured one step earlier, before the old drums could cover a thin entry.

## The weak changes, before and after
Loudness in dB for the 2 s before and 4 s after the drop, real songs, Go crazy.

| Pair | Before | After |
| --- | --- | --- |
| In My Feelings, Mood Swings | handover -10.3 / -17.0 | refused; clean `last_line` -16.6 / -15.9 or `echo_out` -15.7 / -15.9 |
| Die Hard, Just A Lil Bit | title echo -15.8 / -15.1, last beat -23 | beat repeat -14.8 / -14.8; title echo -15.0 / -14.8, last beat -16 |
| Just A Lil Bit, DIE TRYING | brake -16.6 / -15.7 | brake refused; title echo -15.6 / -15.6, beat repeat -14.7 / -15.7 |
| DIE TRYING, Favorite Lie | beat repeat after the drop -15.9 / -15.2 | no trick passes; `echo_out` into 86.7 s -16.0 / -15.0 |
| KEHLANI, Hello | stutter -20.1 / -15.1 | stutter refused; beat repeat -15.0 / -15.1 |
| Hello, The Box (reported later) | beat repeat, voice held back 7.4 s, up to 14 dB under the original above 150 Hz | refused; `echo_out` at the same phrase with the old drums over it, -15.4 / -13.1 |

## Changes other code sees
- `TransitionContext.voice_beat` (new, last field). A clean recipe has to store it with `exit_beat` and `carry`.
- `Side.weak` and `Side.marks` (new, last fields) only steer choosing. Replay doesn't need them.
- `plan_transition(..., any_bar=False)` (new, last keyword). `recent` now also holds back a clean move played twice in five.
- `filter_fade`: `min_bars` 2, `max_bars` gone, `old_until` includes the wait for `exit_beat`.
- `beat_repeat` settings have a new `bed`, the level of the kick and bass (missing means 1): `land, roll, hit, groove, lift, bed,
  voice_end, last, src, voice_from, snare_bar`. Ones from before `last` don't replay.
- `mixdown(..., draft=False)`, `mixdown.stretches`, `planner.leaves_at` and `planner.ANY_WAY` are new. Stem loaders are now
  called from several threads at once.
- `rules.losses(made, old, new, before, split)` is new and part of `veto`. "starts without a breath" now reads "starts inside
  a line": a new voice needs the end of the sentence before it.

## Limits
- Over half of the entries open without their voice for up to 8 bars. Nobody has heard how that feels in a row.
- Fuller entries can be deep in a song (In My Feelings into reincarnated enters at 155 s).
- Silent checks only. Nobody has listened to the reworked tricks, `last_line` or the two-bar filter fade.
- `echo_out` is still most of the clean changes, because the others need a gap in the voice or close tempos.
- Go crazy pressed while playing still renders the clean mix again, so it can move a mix that was close.
- A skip still waits long where the singer has no finished sentence for a while.
- The hole check is broken up by any 10 ms tick, so a rest with a lone click in it can pass. On 225 pairs with ticks
  ignored, one had such a rest (0.45 s, after the drop).
- Songs without stems can't borrow drums, so `echo_out` there still fades to near nothing before the drop.
- A song with up to about 15 s left when the next one arrives still just runs out, and the next one starts.
- `line_trade`, `melody_join` and `same_song_switch` rarely or never find a spot in these songs.
- `tempo_jump`'s `bridge` slot (acestep clip) and `pieces.sound` / `tag_drop` have no real sounds yet.
- The pitch score is noisy (a song's own voice passes over its own melody 55% of the time). It errs towards no.
