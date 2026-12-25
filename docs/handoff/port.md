# Port step 2 | sample checks and render pairs

Sample 17 checked against port_src/mix_wild/build.py and lib.py. Beats below count from first downbeat.
- [x] 0:59 call_and_response | Drop It Like It's Hot → Gold Digger (§3–4, 93.4 BPM). Snoop starts, drums 36–60 twice vs 136–184 advance through 8/4/2/half turns and final 2 Snoop beats. Still D.R.E. other 96–144, bass fades in two beats. say() pickups and chops lead to sung intro 12.46–20 then drop.
- [x] 3:21 tempo_pivot | X Gon' Give It To Ya → HUMBLE. (§7). X 128–144 at 100, bass/other fade by 136. HUMBLE. double grid 0–8 then 0–16 at 150, voice 1.5–16, drop 16. Four 4:3 cycles.
- [x] 5:03 tempo_pivot | POWER → Stronger (§10). POWER 192–216 at 156 without chant, last third filtered. Stronger drums 56–72 at 104, voice 0–8.03 halfway, drop 120. Four 3:4 cycles.
- [x] 4:22 argument | HUMBLE. → POWER (§9, follows Mask Off). POWER 63.99–71.82, 71.95–79.95, 80.03–87.93. Replies 146–148.68, 149.9–152.85, 177.85–184.88 enter ~2 beats into alternate 8s. HUMBLE. beds 144/176/336 then drums 96 under POWER 88–96 → 96.

Sample 16 fixed build missing. wild10/11 run the app, wild12/13 only check results. Provisional MIX-LOG pairs and open checks
- [ ] 1:21 beat_juggle | Yeah! → Hot In Herre. Confirm singer, bed phase, switch counts and exit.
- [ ] 0:49 voice_bridge | Get Low → Yeah! with Not Like Us as earlier bed. Confirm chant breath and first incoming line.
- [ ] 2:03 spoken_tag | Bodak Yellow → Bad and Boujee (inferred). Confirm tag pickup, backing and kick phase.
- [ ] 1:39 gear_shift | Hot In Herre → Bodak Yellow (inferred). Confirm ramp, Jersey entrance, repeated word and Nelly's next line.

## Implementation and verification
- Seven registered moves use WildMove settings/replay. Automatic selection off pending comparison. Run python -m dj render-moves with each ordered pair above and compare hand.wav / app.wav.
- Sample 17 selects the lib.py recording ID prefixes only. Source starts use grid marks and script nudges. App stretch, stem sums, fades, echoes and snare builds approximate the mix. Extra percussion, room, mastering and X grid correction aren't reproduced.
- Two decks omit Still D.R.E. and the prior Not Like Us bed (contract-requests/port.md). Call uses the two drum stems alone. Bridge starts on Get Low's own bed.
- Sample 16 drafts assume outgoing voice, advancing 4/4/2/2/1/1/½/½/½/½ beds, an incoming pre-drop line over eight Jersey beats, and a last whole word over a linear 16-beat Jersey climb with incoming snares. Tag speech and word identity unverified.
- Added test_ports.py for marked takes, both clocks, draft timing, JSON replay and fallback. Separate fixtures from the generic song suite.
- Tests, ruff, mypy now run (wild tests pass). Rules unchanged. Nothing listened to.

## Why "no good spot" (Dec 24), renders in logs/render_port2.log
- fx/moves.contexts() omits any_line, unlike the live planner: 0 cues for 4 pairs (contract-requests/port.md).
- Takes searched 4 bars past a cue, cues are 8 bars apart. Now 8 (fixes X Gon -> HUMBLE.).
- With live-planner cues (scratch driver) these render: call_and_response, both tempo_pivot, argument, spoken_tag, gear_shift. Plain render-moves still says no for most until the request lands.

## Blocked by rules, for the user (measured, not loosened)
- beat_juggle Yeah! -> Hot In Herre: pitch rank of the voice over the Nelly bed must be <= 2 of 12. Keys 9A/9A, but measured 12 (8-bar search), at best 3 (16 bars).
- voice_bridge Get Low -> Yeah!: keys 5A vs 9A (clash 3, limit 1); measured ranks 2, 3, 6 on three lines.

## Rendered but breaking rules (rules.check; needs a listen and fixes before enabling)
- call: rule 1 voice cut mid-line ~10 times (beats 10-52), rule 8 holes of 0.2-0.5s at 52-58.
- tempo X Gon: rule 3 two basslines at 32, 0.4s dip at 17; grid -19 ms. tempo POWER: rule 1 at 32, 48; grid 20 ms.
- argument: rule 1 ~12 times, rule 10 at 16 (voice pitch rank 10 of 12), rule 8 at 65.
- spoken_tag: rule 8 holes above 300 Hz 0.3-0.4s, beats 16-21; grid 20 ms.
- gear_shift: rule 8 hole 0.35s at 25, rule 7 at 32 (old voice ends dry).
