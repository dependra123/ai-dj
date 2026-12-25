# Job rules: golden set, two-tier rules, awkward cuts, ear score (Dec 24)

## Merge prep (Dec 24, night): ready for the user's merge OK
- main merged in at 67c10b1 without conflicts. Full check 8/8 at 0b709fb: 1619 passed, 17 skipped. Lowest free RAM 5.8 GB
  on the whole PC, with other jobs running.
- Golden set: 24 of 24 approved pass, 7 of 7 rejected fail (from the stored measurements in golden.json).
- The first full check failed one test: a saved plan came back with `Facts.pair` as a list, so it never equalled the
  plan just made. plan.py now stores the facts as they come back from disk. No limit or test changed.
- The move table below was NOT measured again: that needs the real cache and the scratch driver. main changed nothing in
  the moves, rules or planner since; its live.py change only adds lyric events. So 8 of 8 pairs pass the rules and
  the live gate, 4 of 8 pass the planner's own checks, and the planner itself still offers none of these moves.

## Second round (Dec 24, rules-fixes): newest. NOBODY HAS HEARD THESE
Clips: logs/lab_rate3/ (48 kHz, 16 bit, 22 s of each song around the move). Loved POWER and Drop It: audio identical.
- Spoken tag, spot only: old voice out at 49.24 s (end of a sentence, a 0.5 s breath), tag from the bar at
  50.00, Boujee drops at 53.84 (its 15.24). The old bass is already gone, so the beat is open. The rated spot (186 s)
  cut a hook sentence in half. Unsure: Bodak plays under a minute, the next line rhymes
  with this one, and the drop is 2.2 dB up over 3 s. Other sentence ends tried (45.34, 68.36, 106.84, 137.56, 183.50)
  fail "cut short, then no voice"; Bodak hardly pauses.
- Gear shift, move changed (`sample16.finish`): a swell of the drop's melody into the downbeat, the old melody's last
  beat echoing 3 beats past it, old drums louder over the first bar, and the climb's drums and melody easing down.
  Landing step over 3 s unchanged (-2.9 dB); the hole on the last beat (-16 dB against -11) is now filled.
- Voice bridge, spot only (settings, beat clips untouched): the old line 2 beats earlier (`into` 7.11), the new voice
  at 94.70 s (the start of a full line) instead of 98.28. Step over 3 s -3.2 to -2.8 dB. One old
  planner complaint left (quiet word end at beat 8); the 0.4 s dip is gone. The engine's line map doesn't see 94.82
  as a line start (no measured line end there), so `voice_bridge.choose` alone would still pick 98.28.
- All three pass the seven checks and the live gate. Renders: scratch driver logs/s3/render.py in the worktree.

## His ratings of lab_rate3 and the two follow-ups: newest
LOVE: gear shift, voice bridge. OK: spoken tag ("remove that first huhh"). The tag below is not heard yet.
- Spoken tag: logs/lab_rate4/. The grunt is gone (438 ms; the tag starts at 11.92 of Boujee, stem quiet, words on the
  same beats). `sample16.after_grunt` does this for any tag: a known grunt word plus a quiet stem before the next
  word. Audio differs only from 25.85 to 29.64 s in the clip.
- Voice bridge: the loved spot is now the move's own choice (`sample16.answer`): the new voice starts on a line begun
  after a 0.4 s pause, 0.5 to 2 beats after the old line ends, with the old line half a bar earlier if that sets it up.
  Else as before. Setting: environment variable `VOICE_BRIDGE_ANSWER`, on by default; `off` gives the old spots
  (read in sample16.py, not from engine/.env; config.py was not this job's). On 10 other pairs 4 choose differently and none gains a fault (checked, not heard).
- Bridge, gear shift (lab_rate3) and both lab_rate2 loves: same samples as the files he rated.

## After his ratings (Dec 24, evening)
Loved: juggle, argument, X Gon > HUMBLE (settings unchanged). His yes: +35% for POWER > Stronger only
(`limits.FASTER`; the general limit stays 33.3%), P7's window of 56.8, and the kick or clap excuse in the click check.
Sample 8 "left hanging" is still undecided. No other limit moved. The five renders below pass the rules and the live gate:
- POWER > Stronger: the record's own chant plays over the pivot, 18.25 to 22.25 s, and ends before the new singer. It has
  no word timings (they stop at 59.7 beats and resume at 84.7), so its ends are the quietest spots of the stem. It is on
  the bed's Pulse clock; rules.py now counts a Pulse clip as a voice, or its cuts and overlaps would go unchecked.
- Spoken tag (same spot as he heard): the tag alone over the old drums and bass, the melody low; in the second bar the
  new melody opens up, the tempo glides, and the old drums ring 4 beats past the change. The Jersey kicks are gone. The
  new song is still 2.2 dB quieter after the landing, which is why its ear score didn't move (0.574).
- Gear shift: only from 23.75 s: a quiet echo of the last word over the drop, and 4 beats of thin old drums under it.
- Voice bridge: no echo. Without it a 50 ms rest failed the no-gap rule, so a trace of the old melody covers 6 beats.
- Call and response: the echo was ours (0.5 send on the first line's last word, heard about 18.3 to 20 s; his note is at
  17.3 s). The record's voice falls 30 to 46 dB between words there, with no repeats. Off for that line only.
- Unchanged planner complaints: call (a 0.2 s dip), bridge (a 0.4 s dip, one quiet word end).
Nobody has heard these. The driver is still a scratch script; it writes out/rules and logs/lab_rate2.

Nothing merges until the user has listened. Left out by decision: B1, B3-B7 and all of sample 11.

Sources: LOG = docs/MIX-LOG.md, NOW = the user's request of Dec 24.

## MUST PASS (id, sample and time, move; P1-P10 from NOW, the rest from praise in LOG)
P1 (16 0:07) Get Low chant over Not Like Us beat; P2 (16 0:49) one voice across the beat change into Yeah!; P3 (16 1:21) beat juggle under a constant voice;
P4 (16 1:39) gear shift 106 to 126 with chopped word; P5 (16 2:03) spoken tag over the old song's kicks; P6 (16 2:22) house flip finale;
P7 (17 0:59) call and response; P8 (17 3:21) tempo pivot 100 to 75; P9 (17 4:22) argument lines;
P10 (17 5:03) tempo pivot 78 to 104; P11 (4 0:14) Motto acapella over 50 Cent beat; P12 (4 0:39) High Fashion drop and chop;
P13 (4 1:07) fake drop (see conflict B); P14 (4 1:23) Jersey club flip; P15 (6 0:29, 0:42, 1:57) vocal trade, High Fashion entry, flute join;
P16 (6 0:53) reggaeton flip; P17 (6 1:35) reverse reverb swell; P18 (6 1:44) 2 MUCH $ into Hello;
P19 (6 1:50) house flip; P20 (7 2:03, 2:28, 2:37) tempo climb, garage flip, finale.

## MUST FAIL (clearly bad)
| id | sample, time | move | source |
|---|---|---|---|
| F1 | 2 | bare hard cut, Going Bad into FREAKED OUT | LOG "doesn't match at all" |
| F2 | 4 1:45 | tempo ramp 134 to 80 | LOG "very harsh" |
| F3 | 5 0:45 | Just A Lil Bit into High Fashion | LOG "awful" |
| F4 | 5 1:10 | tone play that stops dead | LOG "ruins the flow" |
| F5 | 5 1:49 | Hello into Praise The Lord | LOG "ruined" |
| F6 | 4 0:24 | both whole songs take turns, wherever a word is | NOW, LOG |
| F7 | 8, every voice part | chopped sentences (only its cuts are judged) | NOW, LOG "sentences were chopped" |

## Result: 24 of 24 approved pass, 7 of 7 rejected fail
The "never cut a vocal line" veto is gone. Every voice cut goes through seven checks (transitions/wild/cuts.py), the same
code for the live gate, the planner and the golden set. The limits were set once from the approved moves; then the
rejected ones were tried. F1-F5 still fail for their old reasons.

| check | worst approved | limit | closest rejected | works? |
|---|---|---|---|---|
| 1 mid-word, how deep | 0.76 s P20b (next P17 0.67) | 0.76 s | F7 0.68, F6 0.16 | NO: catches neither |
| 2 mid-syllable, over the quiet between words | 16.7 dB P15a (next P18 15.6) | 16.7 dB | F2 17.5, F7 19.2, F6 19.7 | yes, 3 dB for F6 |
| 3 chop off the 1/16 grid | 0.08 beats P7 (next P4 0.05) | 0.08 | none: F6 is on the grid | no rejected example |
| 4 piece of a word | 0.07 s P7 (next P3, P13 0.10) | 0.07 s | F4, F6 0.07 | NO: a tie |
| 5 fade; click | 4 ms, most; 2.7 dB P16 (next P5 1.4) | same | F6 3.0, F2 3.6, F4 5.3 dB | yes, 0.3 dB for F6 |
| 6 word cut short, then no voice | 0.87 s P9 (next P15a 0.76) | 0.87 s | F7 0.97 to 3.69 | yes, 0.10 s |
| 7 two voices at once | 0.36 s P3, P9 | per move | none | no rejected example |

Every limit but 5's fade and 7 rests on one sample.

**Conflicts with the rule as he worded it** (he approved these; the limits above let them through):
- Check 1, any cut inside a word: P20b 0.76 s, P17 0.67, P12 and P15b 0.56 (High Fashion's entry), P7 0.40, P10 0.24, P3
  and P13 0.10. P12 and P15b sit 1.2 dB over the quiet, so there the word time may be off. The others weren't settled.
- Check 3 for cuts that aren't chops: approved ones fall anywhere on the grid (up to 0.12 of 0.125 beats), so it only
  holds for declared chops.
- Check 6, "hangs for under 1 beat": P15b 0.15 beats, P20a 0.40, P20b 0.45, P7 about 0.5, P20c 0.80. Sample 8 is the opposite: its
  words are cut and then nobody sings for 0.97 to 3.69 s. So the check is "left hanging too long". This reading is mine,
  chosen after seeing the numbers; an echo doesn't excuse it, because sample 8 has one on most of these.
- An echo on the last word excuses check 2 (needed for P12 and P15b, whose scripts throw exactly that word).
- Many of the old 19 conflicts were soft spots: where the stem is quiet there is no cut, whatever the word times say (P2,
  P5, P19, P15c, most of P9).

**What catches the endings he named.** Sample 4 at 0:24: check 2 (19.7 dB) and check 5 (3.0 dB). Sample 8, by check 6:
0:44 (cut at 42.5 s, also check 2), 0:57 (52.9), 1:06 (64.9), 1:31 (89.5), 2:02 (119.3, also check 2), 2:16 (134.1), 2:28 (147.4),
2:44 (162.2). Not caught: 2:49, where no voice part starts or stops, and 1:16 (75.8 s; the next voice is 0.14 s later).

## Limits (all in engine/dj/engine/transitions/wild/limits.py, each with its sample)
| hard limit | value | set by |
|---|---|---|
| loudest 3 s | -8.0 LUFS | P13 |
| stretch | 16.7% | P20b, P20c |
| dead gap | none | all passes 0; F4 0.14 s |
| no bass and no voice | 0.97 s | P2; F2 2.84, F5 5.05 |
| old song leaves at once | 1 beat apart, or more than a -16.4 dB echo | P12, F3 |
| nothing carries, sample peak, limiter push, off the bar, unbridged 8% | today's values | no sample moves them |

Soft limits per kind of move: window, key, groove tempo, two voices, two basslines; only on the beat, with one voice
96.5% of the time (P3) and at most 2.0 dB quieter after it (P18). Most kinds rest on ONE sample.
- Phrase: approved landings sit 0 to 4 bars from the analysed phrase, so only "on the bar" is a hard limit here. The
  planner still starts new songs on phrase starts, as before.
- True peak: 17 of 24 approved moves go over -1 dBTP (P1-P6 only from an mp3) and five over 0: P19 +0.55, P15c +0.24,
  P16 +0.10, P20b and P20c +0.07. The ceiling is sample peak, as today; a true-peak ceiling would fail these.
- Two voices are limited in seconds whatever their key: P3 and P9 overlap most (0.36 s).
- Stretched drums: the most approved is 5.4% (P8), voices 16.7%. One limit covers both; a drum limit is the user's call.
- Tighter than before: tempo_jump over +16.7%, and house_flip and other listed kinds over 8%, are now refused live.

## Ear score: dj.mixplan.ear.ear_score(audio=None, known=None, *, begin, land, beat_s) -> (0..1, reason)
Call it with rules.facts(...) for app renders, or with audio (plus whatever facts exist) for AI bridges. It ranks and
doesn't gate: run veto() too. The planner's quality() uses it for its base. golden/agree.py prints this report.
- Rejected 0.00-0.25, approved 0.60-1.00. Known pairs in his order: 224 of 240 (tau 0.87, Spearman 0.89); among
  approved moves only 56 of 72 (0.68). P1-P10 have no degree of praise, so they are only compared with the rejected.
- Misranked (liked more, scored lower): P12 under P14 P15a P17; P13 under P15a P15b P15c; P17 under P15a; P18 under P13
  P14 P15a P15b P15c P17; P16, P20b, P20c under P11.
- Leave one out: 438 of 480 pair checks right (91%), 27 of 31 on the right side of 0.5. Wrong: P1, P2, P13, P20a (too
  low when they teach nothing).
- An awkward cut is a full fault. A cut in the middle of a line costs a normal (clean-tier) move a quarter of a fault
  each. That quarter is my number: no sample has a normal move judged for this alone.
- Trust: good for throwing out faults like those seven. A new kind of bad mix can score high. The order among good ones
  is weak evidence: it is only "louder after the landing"; the best of 24 measures would do as well by luck 16% of the
  time, and "loved" is mostly one sample. The faults to measure were picked knowing the rejected moves, so the leave-one-
  out figure flatters it. More thumbs will help more than more tuning.

## The 7 ported moves (8 pairs), against the hand versions
Files: out/rules/<move>/app.wav and hand.wav (POWER > Stronger: "app 2 - ..." and "hand 2 - ..."). Best of up to 3 spots.
| move, pair | rules and live gate | planner's own checks | ear, app / hand | gap to hand |
|---|---|---|---|---|
| beat_juggle, Yeah! > Hot In Herre | PASS | pass | 0.84 / 0.81 | old voice doesn't overlap the new one (hand 0.36 s) |
| gear_shift, Hot In Herre > Bodak | PASS | pass | 0.76 / 0.84 | no Bodak pickup: too quiet at this landing. 0.7 dB softer after it |
| spoken_tag, Bodak > Boujee | PASS | pass | 0.57 / 0.90 | 2.2 dB quieter after the landing (hand 0.6 louder) |
| call_and_response, Drop It > Gold Digger | PASS | FAIL, 0.2 s dip | 0.83 / 1.00 | no Still D.R.E. bed (third song); drop 2.6 dB weaker |
| argument, HUMBLE > POWER | PASS | FAIL, bass and voice leave together | 0.94 / 1.00 | drop 1.2 dB weaker |
| tempo_pivot, X Gon > HUMBLE | PASS | FAIL, 0.4 s and 0.2 s dips | 0.78 / 0.83 | old kick filtered from 120 Hz, the script starts at 40 |
| voice_bridge, Get Low > Yeah! | PASS | FAIL, 0.4 s dip, one quiet word end | 0.89 / 0.84 | drums and bass are Get Low's, not Not Like Us's; bass stays longer |
| tempo_pivot, POWER > Stronger | PASS since his yes to +35% for this pair | pass | 0.82 / 0.98 | the hand mix first sped POWER up to 78; the app plays it at 77 |

- All 8 pass the rules, but the planner would refuse four: call, argument, X Gon > HUMBLE and the bridge.
- The call failed on its window (56.0 beats) until I moved P7's start to its first words, 0.8 beats ahead of the bar, and
  its limit to 56.8. The words do start there, but I only looked because the port failed.
- Two decks can't play a third song: the Still D.R.E. bed, and Get Low over Not Like Us and Yeah! together.
- The hand mixes were levelled section by section, so their drops are louder than the app's.
- The spots come from a scratch driver (any_line=True): the planner itself still offers these moves none. All stay off.

## Measuring faults fixed on the way
The end of a plan counted as a voice cut; the window counted folded plans in the wrong beats and included the old song
playing without its voice; the move's own clap counted as a click (3.4 dB with the voice taken out; only a generated kick or clap within
5 ms excuses a cut, hats don't); a pivot's lost bass was
counted in half bars. Two allowances grew with corrected placements: acapella_over_beat (0.24 s two voices, 18.0 s off
key, P1) and voice_bridge (0.27 s, P2).

## Tests changed because the rule changed
- wild/test_rules.py: rule 1 tests look for the new wording; a cut between two words is no veto now, only `mid_line`.
- wild/test_moves.py and test_rules.py: the stutter is now checked under its own name, because only a declared chop may cut
  into a word; undeclared, the same plan must fail.
- wild/test_ports.py: juggle, bridge, tag, climb and call follow the scripts' arrangement instead of the guessed one.
- rules/test_golden.py: the 19 xfails are gone; F6, F7 and sample 8's named endings are in. rules/test_ear.py: 224 of 240.
- New: rules/test_cuts.py, wild/test_disk.py (render-moves stops under 30 GB, before a start and between files).

## Leftovers
- Nobody has listened to these renders. Mixes planned before this are stale and need planning again.
- Scratch runs read the real cache and test_audio read-only through the engine, with a copied database.
- Round one: two trial renders were made at 16 GB free, against the limit.
