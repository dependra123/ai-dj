# bridge2: the voice bridge after the listening ratings (Dec 25). NOBODY HAS HEARD THE NEW VERSION

All in `engine/dj/engine/transitions/wild/sample16.py`; tests in `engine/tests/engine/wild/test_ports.py`.
Clips and `list.json` (before and after): `logs/lab_bridge2/`.

## Rules added
- Once the new beat is up, it stays (pair 2). The new song broke off 4 beats before the landing (drums and
  melody under 0.1 of their loud level), leaving the old beat alone. In the second half of the climb such a
  beat now repeats the last one that played at the same place in the bar. Pair 2: +5.6 dB there.
- A climb with no new drums rises (pair 4). High Fashion has no drums before its drop, so the only new thing
  was the added hats and the 4 dB boost on the old drums, all at full from the first beat. Where the new
  song's drums are under 0.25 over the first half, hats start at .5 and the boost at 1.2, full after 8 beats.
- No part of the climb peaks over a song's own peak (`Held`, old chopped drums only). The low cut after the
  1.6 boost had stacked them to nearly twice that. Get Low into Yeah never gets there: same samples.

## Pairs 1 and 3 still fail the gate
Peaks 5.9 -> 4.7 and 3.9 -> 3.8 dB (limit 3), heard change at most 0.2 and 0.4 dB. The rest is old drums,
new drums and the old voice hitting together. It passes with the old drums held at 0.6 (pair 1) and 0.8
(pair 3) of a song's peak, but Get Low's reach 0.93, so either would change the golden clip. Not done.

## Pair 4
Peaks 3.3 -> 2.6, but the gate still refuses it: the groove moves +9% (limit 8). Tempo untouched.

## The 300-pair survey, first 100 pairs, same seed (before -> after)
Refused 86 -> 85 (2 newly accepted, 1 newly refused: the repeated beats put it at 3.2 dB). Peaks as first
reason 37 -> 25, as any reason 47 -> 31; median over among them 4.1 -> 3.7 dB. Other reasons now show first.
On 3 pairs that were refused anyway, the rise or the hold adds a "lost above 300 Hz" or silence reason.

## Silence (58 of 100 before, 59 after; not fixed)
Median 0.04 s. Of 40 located: 27 in the first 8 beats of the climb, 8 just before it, 5 after the drop. At
the climb's start the old melody and voice are gone and the new layers are still filtered, so there are holes
between the drum hits. A fix means more sound in that half bar, which changes the loved clips.

## Checks
Golden 5/5 (match 1.000, +0.0 dB). Wild tests, ruff, mypy pass. `scripts/check.ps1` not run.

## Unsure by ear
Pair 4: by level its entry is no bigger than in the loved pairs; if "sudden" meant the hats themselves or the
drop, this barely helps (-1.4 dB in the first 4 beats). Pair 2: the repeated bar plays the new melody twice.
`list.json` of the first lab_bridge has `old_line_ends_s` wrong (harness formula); not used here.

## How to rerun
`cmd /c logs\sbx.cmd logs\s3\rn.py <ai-dj data folder> a|b`; survey `bc3.py <folder> 0 3`, then `sum.py`.
