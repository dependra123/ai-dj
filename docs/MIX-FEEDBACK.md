# Mix feedback

What the listener said about each sample, in DJ terms, what was wrong, the fix, and whether the fix worked.
**Read this before building or changing a transition.** The listener's ears outrank any measurement here.
The history per sample is in docs/MIX-LOG.md. After every listening round add the details there and the rule here. Never delete a
failed idea: mark it, so it isn't tried again.

Status: ✅ approved by ear · 🔁 idea approved, execution rejected · ❌ rejected · 👂 fix made, not heard yet

## Rules so far

1. **No awkward cuts** (Dec 24, every transition). A voice cut fails if it is any of these: inside a word; in the
   middle of a syllable (louder than the quiet between the words); a chop off the 1/8 or 1/16 grid; a stray piece of a
   word; a click, with no fade; a word cut short and left hanging; two voices at full level at once. Only a move that
   declares its chops may cut inside a word, and only on the grid. Normal transitions cut between lines: cutting
   mid-line costs them points in the ear score, it isn't a veto. Limits: `transitions/wild/limits.py`.
   *Replaced on Dec 24:* "Cut on lines, not only on beats. Every vocal edit starts and ends in a gap between words, at
   the end of a phrase where possible. A cut on the beat but inside a word is wrong."
2. **Something must carry across every change:** a steady beat, a vocal, an echo throw or a melody. No bare hard cuts.
3. **Keep blends short.** Two full songs never play over each other. One owns the vocal, one owns the bass.
4. **A tempo change needs a job.** Bring the next song in during it, in time. Never slow down, stop, then start again.
5. **A sampled vocal needs a clean, sustained, in-key note,** and should come from the song about to drop.
6. **No air horns.** AI effects are glue (risers, sweeps, sub hits, rewinds), quiet and behind the music.
7. **Hand over vocals between sentences:** the last word gets a delay throw, then the next rapper starts their own line.
8. **Nothing just stops.** Before a song leaves, the next one is already audible, and at least one part of the old one
   (voice, note, drums) plays on past the change. Bass and vocal never leave on the same beat the new part enters
   quietly. This has been the most repeated complaint.
9. **Check that a voice is really there.** Lyric timings can be wrong, so measure the vocal level before using a line.
10. **Choose pairs by key, tempo and mood first,** then the trick. No pitch shifting to force a pair.
11. *Replaced on Dec 24 by rule 1 as a veto; still how the planner picks its spots:* **A voice starts and stops only at a breath** (20 dB down for 150 ms) and at the end of the sentence. A line never ends on "now",
    "but", "cause" or "and" when the next word follows within about 0.5 s.
12. **A trick that slows or spins leaves the drums alone.** The groove never stops.
13. **Judge the first 4 to 8 s of the new song,** not only the drop: level, bass, time to the first vocal. Skip thin or long intros.
14. **A build grows.** It may lose 2 to 3 dB at most and keeps a kick or bass to the last beat.
15. **Check for holes above 300 Hz too.** A phone plays nothing else.
16. **Vary.** No trick three times in eleven changes, no lines used twice within a few minutes, a song on air for about 100 s at most.
17. **End at full energy** on a finished line with an echo-out. No slowed ending.
18. **Samples are unbroken.** Never put silence between clips.
19. **A drop is louder than the bar before it,** in LUFS and above 300 Hz. True peak stays under -1 dB.
20. **Let the speech model read every voice cut and chopped word** before a sample goes out. A dip in level isn't the end of a sentence.

## What works

| Move | Song pair | Why it works | Status |
|---|---|---|---|
| Acapella over another instrumental (mashup) | The Motto vocal over Just A Lil Bit | 101 and 97 BPM, compatible keys (11A, 12B), one vocal and one beat | ✅ "amazing" |
| Phrase-aligned drop, then a beat-repeat fill (vocal chop) | High Fashion | Clean entry on the phrase; 1/2 and 1/4 beat repeats that resolve on the next bar | ✅ "great" |
| Fake drop (beat drops out, solo vocal, then the drop) | into 2 MUCH $ | Real contrast in level, and the line leads into the drop | ✅ |
| Vocal handover with a delay throw | 2 MUCH $ into Hello | Full sentence, echo on the last word, next rapper starts on their own line, melody fades up on a filter | ✅ "great" |
| Tone play from a sung note (the sound itself) | 2 MUCH $ note in the build | Long, steady, in key, simple rhythm. Its exit was the problem, see sample 5 | ✅ sound |
| Reverse reverb swell | into 2 MUCH $ over Hello | The line's own echo, backwards, announces it without a cliché riser | ✅ |
| Reggaeton (dembow) flip | High Fashion | 99 BPM is already dembow speed; original vocal and bass, new drums | ✅ "loved it" |
| House flip | Hello | Four-on-the-floor kick with the bass and melody pumping | ✅ "loved it" |
| Jersey club flip | 2 MUCH $ | Five-kick pattern under a natural bass break, with chopped vocals | ✅ |

## For the app

| Need | Where | Job |
|---|---|---|
| Word timings for every song, cached by track id, not only the first and last lines | Whisper on vocal stems | H needs them; planned for J, so bring forward |
| A "safe cut" check that rejects any vocal edit inside a word | shared by every move | H |
| Stems for every song | overnight Demucs pass | H |
| Blend length limit and covered cuts | basic transitions | B follow-up |
| No air horns in prompts or tags; keep effects low | effects bank | L |
| Pick sampled notes by pitch: 0.5 s or longer, steady, near the scale | tone play | H |

## Method notes

- Word timings: faster-whisper `medium.en` on Demucs vocal stems, about 10 s per 25 to 35 s excerpt on this PC. The job
  spec says the `small` model; they weren't compared.
- **It can fail.** On Praise The Lord it repeated a few words endlessly. Treat repeated or zero-length words as "no
  lyrics known", and then don't cut that vocal.
- Notes: librosa `pyin` on the vocal stem; keep the longest stretches with little pitch movement.
- The stretcher only covers about 0.84x to 1.18x. For bigger drum tempo climbs, chop beat by beat.
- Samples 3 to 6 are hand-made prototypes. Their scripts and audio are in `out/`, which isn't in git.

## Dec 24, 2026: recipe renders, first round (the user's words)

My ratings on the recipe renders are in. Save this feedback to docs/MIX-FEEDBACK.md word for word as a new dated section, then fix and rerender. Don't merge anything without my OK.

CORE PROBLEM: the recipes are hard cuts at the chosen points. Nothing transitions. The live app's transition engine does this much better. Fix:
1. Every recipe is a creative LAYER on top of the existing live transition engine, never a replacement. The engine still does the blend (phrase-aligned overlap, bass swap, EQ/filter, echo-out) and the recipe adds its moment inside or before that blend. If a recipe currently bypasses the engine, rework it to call the engine.
2. After any creative moment, the switch into the new song must use a proper engine blend, never a hard cut, unless the recipe is quick_cut_double_drop and the cut lands on a downbeat.
3. Renders: include at least 20 s of song A before the moment and 20 s of song B after the transition finishes, so I hear the setup and landing.

PER RECIPE:
- quick_cut_double_drop: keep the beat-switch cuts exactly as they are (loved all 3). Fix what follows: vocals into the new song were too sudden. Bring the new vocal in on a phrase start, with a short blend or echo on the outgoing vocal.
- acapella_over_beat: loved all 3, keep the approach. Only change the render length per rule 3.
- rewind_pullup: Rewind 1 (Favorite Lie into Hot In Herre) is the reference, keep it. Rewind 2: move the spot to the Snoop section of Drop It Like It's Hot. Rewind 3: the rewind isn't audible; make the spinback clearly audible (pitch-dropping backspin, then restart on the downbeat).
- teaser: currently nothing happens. Rebuild it: next song's hook comes in over the current beat (filtered, key-matched), plays 4-8 bars, pulls out with an echo/filter sweep, then the real transition happens later via the engine blend. Teaser 2 (HUMBLE. into KEHLANI): use the spot at about 0:35 in the render for the real transition.
- theme_callback: callback 2's "She said" into "Keke, do you love me" moment was perfect, this is the target for wordplay too. But the jump into Die Hard after it was jarring: add a proper engine transition from In My Feelings into Die Hard after the callback. Callback 1 was awful, drop it and explain why it failed.
- wordplay_blend: the line choices were off. Use these: God's Plan "she said" answered by In My Feelings "do you love me"; Hot In Herre "it's getting hot in here so" answered by Just A Lil Bit "clothes off, ass up". Line A finishes cleanly (word edge), line B lands right after on its downbeat, then the engine blends the beds. Re-check all other wordplay pairs against this rule: the answer must sound like a direct reply.

AFTER FIXING:
- Rerender every recipe sample with the same pairs (plus the new wordplay lines) into a new lab section "Recipes v2".
- Report in 8 lines: what changed per recipe, any recipe that still can't use the engine and why, and anything that needs me.
