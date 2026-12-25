# TODO (state at Thu Dec 24, 2026)
**Read `docs/handoff/lead-2026-12-24.md` first.** A fresh session starts here. `docs/MORNING.md` is what the user reads; this file is the lead's work list.

## Current work (user, Dec 24 evening)

**job/release (.worktrees/rules-fixes) NOT merged: golden 6/8 (acapella_1, acapella_2 fail), moves 5/5; full check not run.** Code and decision log are committed there. After it passes: merge, then `scripts/superhero.py install <data> <new backup dir> data/audit/allin1/39731104e3504715.json` with the app closed.

**job/release and job/base-carry stopped: Astra usage limit until Dec 26 4:03 PM.** Both unfinished, uncommitted edits in .worktrees/rules-fixes (release) and .worktrees/recipes (base carry); prompts and logs in logs/astra/ (resume with codex exec resume). Nothing checked or merged.
**job/release merged into main (Dec 25).** Acapella recipes off; golden 5/5 (3 skipped), full check 1641 passed. Superhero override NOT installed: the app was open (`scripts/superhero.py`, needs it closed). Rollback `git reset --hard pre-recipes`.

**Blind round rated (Dec 25 13:06, table at the end of `docs/MIX-LOG.md`).** Superhero override confirmed (love). 5 dB loses 3 of 4 newly allowed bridges: keep 3 dB. Entries ramp bad on pairs 3, 4: do not merge. Rewind 2b both love; old is the same file they rated bad at 11:28, ask which. Wordplay handoff: #8 better, #6 worse, rest equal. Acapella 1 both bad. Theme of the notes: the beat change under the voice tricks is awful; use the basic transitions to carry it. Waiting on the user: merge override only + install, next round, `job/golden`.

**Both Astra jobs done, all clips in the lab folders; server started again on the user's OK.** `job/wordplay-handoff` committed (she_said restored, golden 9/12 as before; new callback exists only as a lab clip), `job/entries` bacd39e. To rate: Wordplay handoff, Entries fix, Acapella 1, Voice bridge 5 dB, Superhero click check. After OK: install Superhero override in the real data folder and merge `job/bridge3` (set builder/UI would still read 81 BPM: `brain/library.py`, `server/catalog.py`). `job/golden` waits for OK. Map table: still needs `! cat out/mapcheck/key.json`.

**Wordplay handoff rendered (12 clips in `wordhandoff_wavs`), golden 8/12: `she_said` failed (0.956). Astra resumed to keep theme_callback byte-identical.** Then: lead reruns golden from `.worktrees/recipes/logs/gold_handoff`, commits on `job/wordplay-handoff`, reports in 6 lines. Bridge3 checked: rules/wild/mixplan/override tests, ruff, mypy pass, moves 5/5.

**Entries done, reviewed, committed (bacd39e, golden 9/12 as before and moves 5/5), 6 clips in `entries_wavs`.** The ramp is hard-coded to the two pairs (`RAMP_BRIDGES`), not a general bridge change. bridge3 done (460ac8e; 3 dB 45 of 300 pairs, 5 dB 65; with the right Superhero map pair 3 has no voice bridge, planner plays filter_fade; set builder and UI still read 81 BPM): clips in `bridge5_wavs`, `superhero_wavs`; lead tests running. Wordplay job resumed. Server off.

**12:17: Claude Code stopped both Astra jobs and the lab server, PC low on memory.** `job/entries` resumed (session 01a2ae68-5182-7840-ae29-5ccc0ac0b91e, log `logs/astra/entries_resume.log`). Resume wordplay-handoff after it, one at a time: `codex exec ... -C .worktrees/recipes resume 01a2ae68-5110-7070-b072-da5f1bc10278`. Lab server NOT restarted (servers are not restarted after a low-memory stop): ask the user; `cd logs/lab_recipes_page && python serve.py`.

**Two Astra jobs running (user's brief, Dec 25 about 12:25; reply 6 lines when both are in the lab).** `job/wordplay-handoff` (recipes worktree, from recipes-voices: handoff sound only, no filter) and `job/entries` (bridge2 worktree, main + recipes-voices: ramp for check-2 pairs 3, 4; rewind 2b; rewind 3 untouched). Prompts and logs in `logs/astra/`; lead commits, reviews, runs golden, copies `logs/lab_handoff` and `logs/lab_entries` to `logs/lab_recipes_page/wordhandoff_wavs` and `entries_wavs` (sections already in serve.py, also `bridge5_wavs` for bridge3 and `acapella1_wavs`, up). bridge3 lost part C (moved to entries). `job/golden` still waits for OK. No merges.

**Fix round running (user's OK with changes, Dec 25 about 12:00).** `job/bridge2` merged (ff7cbc5), full check on it passed (1,633 passed, 17 skipped, golden 5/5). `job/golden` waits for the user's OK. Map key: `Read(./out/**)` refused it; the user to run `! cat out/mapcheck/key.json`, then redo the map table. Sonnet jobs: `job/bridge3` (rules-fixes worktree: 5 dB voice bridge + count + 4 blind, beat entry of check-2 pairs 3 and 4, Superhero override, install only after the user confirms) and `job/wordplay-match` (recipes-voices worktree: voice match score, stop if it does not separate; acapella 1). Lab sections old vs new, blind. Do not touch Rewind 3 before the user confirms the clip; rewind 2b: propose only. Reply 6 lines max. wordplay-match reported (024a53b, checked: 101 tests, ruff, mypy, golden 9/12 unchanged): voice score failed its criterion, so no filter; acapella 1 changed (pause 1.4 s, rule 1.0), blind pair in its logs/lab_wordmatch, goes to the lab with bridge3.

**All phone sets rated (Dec 25, 11:28), table at the end of `docs/MIX-LOG.md`.** Loved: acapella 2, 3; rewind 1, 2a; all 3 teasers; 3 of 4 voice bridge fixes (the live gate still refuses pairs 1 and 3 on peaks). Bad: acapella 1 (voice handover), rewind 2b, wordplay 1, 4, #4, voice bridge check 2 pairs 3, 4 (new beat comes in suddenly, both spots). Rewind 3 ok: the wait "stops the vibe", so rewinds 1/2b stay as they are. Map check: keep v1 maps (allin1 wins only Superhero clicks, no hook). Waits for the user: fix round, merges, peak limit.

**Acapella, rewind, teaser v3 to be rated** (`job/recipes-voices` 7988eba, contains the wordplay fixes; golden 9/12, the 3 full acapellas fail as expected; not merged, no full check): phone page. Ask the user: should Rewind 1 and 2b also wait for the line to end (would change golden rewind_1)? If they like the acapellas, ask to use them as the new references. All overnight jobs are done.

**Voice bridge fixes to be rated** (`job/bridge2` 6a5e0b1, golden 5/5, no full check, not merged): phone page section "Voice bridge fixes"; notes in `docs/handoff/bridge2.md` there. Peaks still refuse pairs 1 and 3: going further would change drums the user loved (ask them).

**Phone listening (user, Dec 25):** `logs/lab_recipes_page/serve.py` serves the PC and, by private link (token in `phone_token.txt` there), phones on the Wi-Fi; page `phone.html`, its sections are listed in `serve.py` (`SETS`). Ratings from the phone land in `logs/phone_feedback/feedback.json` (read it when the user says they rated).

**Overnight (Dec 24 to 25): `docs/QUEUE.md` is the work list, results in `MORNING.md`.** An hourly task in this Claude session works through it until 9:00.

**Map check (clicks and hooks), queued behind the full check on main:** `docs/handoff/mapcheck-2026-12-24.md`. Scripts go in `scripts/mapcheck/` (user's OK). Start it when the check on main is done.

**Rules fixes and golden references are merged into main, local only** (e93c063 golden; 64016da rules fixes, squashed so song quotes in older commits stay out). `VOICE_BRIDGE_ANSWER=off` gives the voice bridge its old spots; on by default. Lab page "Voice bridge check": `/lab_recipes_page/bridge/tools/listen/index.html`, rated: new spots of pairs 1 and 3 loved, 2 goes back to the old beat, 4 adds the new beat too suddenly. Fix running since 22:35 (Sonnet, `.worktrees/bridge2`, `job/bridge2` from main), also the peaks the live gate refuses. Full check on main: `logs/check_main.log`; golden renders `.worktrees/rules-fixes/logs/golden_main/`. Then the map check.
**allin1 results are in** (61 of 61, `data/audit/allin1/`, `summary.md`, `compare.json`; against v2 in `against_v2/`). Map test pairs come from there; it waits for the user's ratings of Recipes v2. Differences are not errors: nobody has checked which map is right.

**Recipes v2 is rated** (end of `docs/MIX-LOG.md`): love for quick cut 1 and 3, rewind 2a, teaser 1; the voices are the problem in the rest. Two Opus jobs since 22:30: wordplay and callback in `.worktrees/recipes` (`job/recipes`), acapella handover, rewind 3 and teaser 2 and 3 in `.worktrees/recipes-voices` (`job/recipes-voices`, cut from e581d9d; both change `engine/recipes/planner.py`, so merge them by hand). The acapella golden references start on the voice handover the user calls awful: the user's OK: they now cover only the beat switch (`job/golden`, with 4 new references from 4706348; merge needs an OK). Map test still waits.
New wordplay pairs, page `/lab_recipes_page/wordplay_v2/tools/listen/index.html` (`logs/make_wp.py` in the recipes worktree): #8 and #6 rendered. Refused: #1 In My Feelings > God's Plan (tempo ratio 1.179, limit 1.167), #4 The Motto > Mood Swings (line ends 21 s in, no phrase start at least 8 beats ahead of it), pair 2 What You Know > No Idea (84 against 128 BPM). The user rated #8 (gap before the reply) and #6 (ok, beat switch awful), see the end of `docs/MIX-LOG.md`. Wordplay fixes for all five pairs running since 22:05 (Opus, recipes worktree, renders to `logs/wordplay_v3/`). The 16 clips are still to be rated.
**Newest: the user's reset, `docs/handoff/plan-2026-12-24c.md`** (transitions first; brain and moments paused, `docs/handoff/paused-2026-12-24.md`). Running: recipes v2 (Opus, must pass the golden check), the rules-fixes job is done (`job/rules-fixes` ef569ca, no full check, not merged): spoken tag, gear shift ending, voice bridge lyric spot; the user rated them (`docs/MIX-LOG.md`, last section): gear shift and bridge loved, tag ok. Both follow-ups done (fb2401a): the "huhh" is cut (loved: all five rules moves are now loved), the bridge picks its spot by itself. Full check queued behind track B's (`.worktrees/rules-fixes/logs/check_run.log`), then merge OK. `job/golden` 3167b98 holds 13 references (`compare.py --moves <folder>` for the five rules moves). The bridge's new lyric spot lives only in its render script (`logs/s3/render.py` there): the move itself still picks the old one. The user heard the 5 rules moves (`docs/MIX-LOG.md`, last section): 2 loved, 1 ok, 2 to fix. 
Wordplay done: 7 pairs, 4 hooks, none heard; Yeah! > Die Hard is the riskiest cut. Render the 4 new ones and pair 2 with the v2 recipe.
Done, not merged: `job/golden` c6605fa (8 references, compare script, CLAUDE.md rule); `job/allin1-read` 484483d (ideas; best: per-bar stem levels for sections 4-6 h, ranked boundaries 1-2 h). allin1 does not run on this PC (NATTEN); the user chose Google Colab instead.
**`job/rules` merged into main (ad0f9fd, user's OK).** Planned mixes are stale: plan all pairs again when the PC is free.
Also running since 21:10 (end of `plan-2026-12-24c.md`): track A: notebook and upload folder ready (`job/allin1` 7118d6b, files in `docs/handoff/allin1/` there because a deny rule refused `tools/`; 61 songs, 401 MB in `data/audit/allin1_upload/`), waits for the user's "allin1 done", then run `compare.py` from there; track B is done (`job/analysis-v2` 46f2ac8, full check 8/8, not merged): 59 v2 maps in `data/audit/fixed/`, two songs skipped (Pop Smoke "Hello", Don Toliver "VOGUE", need a model). Songs without a hook went 5 to 14: look at that before adopting v2. Old bug found, not fixed: the manual beat fix (`set_grid_override`) refuses 20 songs with version-1 measurements.
Left for later: pair 2 (What You Know Bout Love > No Idea) rendered with the v2 recipe into the lab, not used until rated.
**The plan before that: `docs/handoff/plan-2026-12-24b.md`** (steps 0-9); it replaces the step table and "Next, in order" where they differ.
**Rules ready (step 1), waits for the user's merge OK:** `job/rules` d692632, 8/8, golden 24/24 pass and 7/7 fail, merges cleanly. The 5 fixed moves are still unheard. After the merge: plan all pairs again, add the listening rounds to MIX-LOG and MIX-FEEDBACK.
**Listening pages** (server `python logs/lab_recipes_page/serve.py`, port 18431): 20 recipe previews at `/lab_recipes_page/tools/listen/index.html`, the 5 rules moves at `/lab_recipes_page/rules/tools/listen/index.html`. Ratings last only until the page closes: the user must export.
**Recipes v2 running** (dj-engine-dev on Opus, `.worktrees/recipes`, brief `logs/astra/recipes_v2.prompt`; Astra hit its usage limit until Dec 25 00:24 and changed nothing; runs code through `logs/sbx.cmd` there, which cannot write outside the worktree). The user heard the first 20 clips (`docs/MIX-FEEDBACK.md`, Dec 24 section): recipes were hard cuts. Now every recipe is a layer on the engine's own blend (`plan_transition` + `REGISTRY`), with 20 s of each song around it. Renders go to `logs/recipes_v2/` in that worktree. Last commit there: the build wiring on top of 5985a0a; no full check has finished (stopped, the code is changing).
**Pairings v2 running** (Sonnet): the user's own lines, and every pair must sound like a direct reply.
When both report: verify, build the lab section "Recipes v2" (a page as in `logs/lab_recipes_page/`), report in 8 lines, wait for the user. Then the full check, then merge OK. Never point `DJ_DATA_DIR` at the live folder to test.
**Pairings done** (step 1): 6 of 110 kept, 4 hooks, 3 explicit, the same 6 as before; in `data/pairings/` (not in git, so nothing to merge). Not heard by ear. Three share the "do you love me" lines: one per set.
**Step 0 done** (`logs/checks.md`). A/B build: code sends nothing beyond 127.0.0.1 (runtime not monitored); lyric tags and pairings it used came from Gemini earlier (lyric text, no audio). Lab label was appended to the built page: a rebuild drops it, put it back with `cat logs/lab_checks/lab_extras.html >> tools/listen/index.html`. Two request renders in `logs/lab_checks/requests/`, 7/7, not heard.
For step 3: the plain echo-out is the old `echo_out` code and passed only 7 of 12 tries (`hole`, `cut_word`), so the fallback needs its own check and a second choice; the brain's plain plan can leave a song after 13 s (minimum 45); both request songs come in mid-sentence.

## Incident Dec 24 01:35 (tell the user first in the morning)
- A reviewer agent's probe overwrote the real `dj.db`. Lost: imported playlists, play history, requests, decision log (whatever was there). Rebuilt by scan: 61 songs, analysis and stems flags. Damaged file kept as `dj.db.broken-20261224` in the data folder.
- Idea 1, build first: in `dj/config.py` never use the real data folder under pytest.
- Done: 61 song names had track numbers removed (`logs/song_renames.txt`).

## The big plan (user, Dec 24 10:35)
Global rules: own worktree and branch per job; commit only there; no push, no merge until the user says so. Sonnet by default, Opus for hard bugs and shader reviews. No polling.
After each job: owned paths, `check.ps1`, report in 5-8 lines. At most 2 Astra jobs. At most 1 GPU-heavy job (planner, ACE-Step, smoke fps): `logs/gpu.lock`.
C: under 30 GB: no install, and all renders stop, in sub-agents too (the check goes into the render code): list big old files in `out/` and `logs/`, delete nothing. Installs only from PyPI, official GitHub, official Hugging Face; log in `docs/INSTALLS.md`.
`.env`: only an HF_TOKEN line may be added. Real lyrics and audio never go into git; fixtures use made-up words; check `git status` before every commit. Hard vetoes are never loosened.

| Step | Job, branch | State |
|---|---|---|
| 0 | status, `dj.db` backup | done 10:39 |
| 1 | test guard + daily backup | done: merged, 8/8, published |
| 2 | rules and ear score, `job/rules` | round 2 running (user, 11:25): the voice-cut veto is replaced by seven awkward-cut checks (mid-word, mid-syllable, off 1/8-1/16 grid, dangling fragment, click, cut tail, voices collide); chop moves declare themselves; mid-line cuts in normal transitions only cost ear score. Must pass 24, must fail 7 (adds sample 4 0:24 and sample 8). Then fix the 7 ports against the original scripts, `out/rules/<move>/app.wav` next to `hand.wav`. Full check after that |
| 3 | AI bridges, `job/bridges` | **dropped by the user (Dec 24): generated audio sounds bad.** Branch kept, never merged |
| 4 | LLM set brain, `job/brain` (spec replaced by the user, 10:50) | install and benchmark running: stock ~8B, stock ~14B, Loyal 6GB (own build in `tools/llama-loyal/`, drop it if it will not run). Live brain: strongest under 45 s a pick with 50/50 valid JSON. Night brain: strongest that does all legal pairs in 8 h. Details below |
| 5 | smoke upgrade, `job/smoke` (Astra) | phase 1 built, review fixes in and seen on the GPU (96375af), 5 shots sent to the user. Next: Opus shader review, fps with the engine (needs `logs/gpu.lock`), STOP for OK. Phase 2 ferro only after that OK |
| 6 | live lyric events, `job/live-lyrics` (user, 11:05) | merged into `job/smoke` (0816d8b), words shown on real songs in the app; app viz and shared tests 158 pass. Recording with real songs sent to the phone. First copy had sound 10.6 s ahead (recording error; when redoing: the engine's played audio starts at Play, not at app start); fixed copy sent. The user tried it in the app (Dec 24): words are on time. Merge not yet OKed. Full check: see `.worktrees/live-lyrics/logs/check` |
| - | lyric pairing in small batches, `job/pair-batches` | built: 110 pairings, 16 score 7 or more. The user liked them (10:55) but then (Dec 24, 12:07): **nothing uses the pairings until the user OKs them** (top 10: `logs/pairings_top10.html`). Check 7/8, then the app tests passed 3 of 3 reruns (a timing-sensitive favourites test under load). Unmerged |
| - | `plan-mixes` on main | finished Dec 24: 3660 pairs, 8361 mixes kept, 489 pairs with no mix that passes (`logs/plan_mixes.log`); `logs/gpu.lock` removed. Plans go stale when the new rules merge |
| - | merge `job/smoke` | the user said yes (Dec 24): main merged into it (233c441), full check queued behind two other test runs; merge only if 8/8 |

**Memory (Dec 24, 11:20).** 32 GB of RAM is not enough for a model, two test runs and the planner at once: the paging file grew to 32 GB and took the disk space. Never run more than one full pytest, or a model next to a full pytest. Disk is fine again: 184 GB free after the user had Baldur's Gate 3 removed; no restart needed. Hibernation was turned off with the user's OK (`powercfg /h on` brings it back).

**No model during a full check (user, Dec 24 12:07).** Never load a model (llama, ACE-Step, separator) while `check.ps1` or a full pytest runs. The 14B benchmark waits for the smoke full check; the 8B GPU run is done. `runner.py` chains every step by itself and was stopped.

**Resume order (user, Dec 24 12:12).** 0 smoke check, merge only on 8/8. 1 pairings clean-up (running, dj-builder, `job/pair-batches`): 8+, or 7 with a phrase echo, hooks once per set, re-timed, explicit flagged, `pairings.clean.json`. 2 after the smoke check: 14B benchmark CPU+GPU, same 50 picks (resume a684; runner must not run the old-pairings step); live model = 14B if over 31/50 and under 45 s, 8B fallback; then brain Phase 1 with the cleaned pairings. 3 after the 14B frees `logs/gpu.lock`: 3 ACE-Step bridge transitions to `out/bridges/`, gen time and peak VRAM, then continue job J (resume a212). 4 rules agent running: golden pass/fail, 7-move table. 5 no full check while a GPU job runs. 5-line report each; one message for all that waits on the user.

**User's answers (Dec 24 12:15).**
- New voice-cut wording in `CLAUDE.md` approved; it goes in with the `job/rules` merge.
- `job/lyrics-viz`: do not merge, keep the branch; the smoke replaces it.
- `job/listen`: OKed to merge into main after a full check passes (merge main into it first; queue behind the smoke check and GPU jobs). Then put rules renders, the 3 bridge clips and the brain A/B sets (WAVs under `out/`) into it with `python tools/listen/build.py` as each is ready. Its own test `tools/listen/test_lab.py` has never run; run it.
- Smoke Phase 2 (ferrofluid): start on Astra once Phase 1 is merged. Spec line in `logs/astra/smoke_up1.prompt` (materialMix float, obsidian/ferrofluid look, dye luminance as heightfield). Same rules, GPU lock for the fps test, STOP for OK with screenshots.
- The user replaces the Gemini key.

**Pairings cleaned (Dec 24).** 6 kept, 4 hooks, 3 explicit (`pairings.clean.json` in the data folder; decisions in `pairings.review.json`; `job/pair-batches` b243199). Brain Phase 1 must read the clean file and call `one_per_hook` (`engine/dj/brain/clean_pairings.py`). Not heard by ear.

**Now (Dec 24, about 12:25).** `job/smoke` merged into main (303c762, 8/8). 14B benchmark running (fresh dj-builder a182b2ce447310dab, GPU then CPU); bridges (resume a212) after it reports, then brain Phase 1. Ferrofluid on Astra: `job/smoke-ferro` in `.worktrees/smoke`, log `logs/astra/ferro.log`; then lead captures, fps with the engine under `logs/gpu.lock`, STOP for OK. Listening lab full check waits for a gap. Explicit lyrics are fine (user): do not filter or rank down pairings for it.

**Rules round two done (Dec 24, `job/rules` 5a71f29, not merged, no full check).** Golden 24/24 pass, 7/7 fail. 7 of 8 port pairs pass rules and live gate, only juggle, gear shift and tag pass the planner. Waiting on the user: listen to `out/rules/<move>/app.wav` vs `hand.wav` (into the lab after its merge); confirm check 6 reading (cut short, then no voice for over 0.87 s); POWER > Stronger (+35.0% vs 33.3% limit); two limits the agent changed: P7 window 56.0 to 56.8 beats, click check ignores a cut within 5 ms of the move's own kick/clap. Ferrofluid committed on `job/smoke-ferro` 8fb33ff (app tests 192 pass), needs captures and fps.

**14B benchmark done (Dec 24, job/brain d37cb4a).** Live and fallback model = 8B. 14B: GPU 28/50, 5.3 s, RAM 16.8 GB, VRAM 9.6 GB; CPU 30/50, 48.0 s median, 35/50 over 45 s, RAM 21.2 GB. 8B: GPU 31/50, 4.5 s; CPU 29/50, 33.8 s median, 4 over 45 s. Phase 1 must apply title requests in code before the model chooses. Bridges resumed (a212) after it; brain Phase 1 after the bridge renders.

**Brain rework (user, Dec 24).** 8B stays live. Hard rules move to code (requests forced, 45 min no repeat, energy window, legal pairs), the model only ranks 3-5 survivors for story (GBNF grammar, 3 worked examples), pick starts 120 s before the switch, fallback to the planner at 30 s. Rerun 50 picks on the 8B; show 5 disagreements with the planner. Running on an Opus agent (high effort), `job/brain`.

**Bridges renders done (Dec 24, `job/bridges` 8fca7da, not merged, no full check, not heard).** 3 passing transitions in `out/bridges/`: c45245-487282, 88f800-5f9139, 1d0053-b7badc. The other WAVs there fail a veto and could not be moved (deny rule): keep them out of the lab. 9.2 s a seed (worst 14.5, CPU 40), VRAM 8.21 GiB; a bridge takes 1-5 min, so it needs the overnight command; key mostly ignored (13 of 60 seeds); 3 of 9 pairs gave a passing mix. Live hook written up in `docs/contract-requests/bridges.md` (lead places it); bank fallback tested with a fake only.

**Brain rework done (Dec 24, `job/brain` 681f95e, not merged, no full check, the app does not call it).** Sensible of 50: model 27, planner top 17, random 17.8, plain highest-story-score rule 30. GPU 7.6 s median (worst 10.8), CPU 29 s (worst 50, 25 picks). Energy and vibe words were made up by the agent (deny rule on the cache tags); it was the judge. Waiting on the user: (a) may A Milli and Bounce Back requests play with a plain transition (no legal mix into them); (b) keep the model or use the story-score rule; (c) may the benchmark use the real tags. Brain Phase 1 waits on (c). Wiring: `docs/contract-requests/brain.md`.

Ferrofluid screenshots done and sent (`logs/ferro_sheet.png`, shots in `.worktrees/smoke/app/src/viz/smoke/captures/1798145802713`): **STOP for the user's OK**. Its fps test with the silent real engine needs 10 minutes with the PC left alone: ask the user. Listening lab: main merged into it (f8b63f1), merged into main (a212159, 8/8), page built with 68 samples from all of `out/` (`tools/listen/index.html`; rebuild after new renders). Brain A/B sets are not made yet. The lab's page was never opened in a browser and not independently reviewed.

**User's decisions (Dec 24, later).**
- Brain approved: plain transitions for A Milli and Bounce Back requests; use the real lyric tags (not fixtures) for the brain and the A/B sets; build the A/B sets (3 on, 3 off, A-F, key in `docs/handoff/brain-key.md`) and add them to the lab. Start after the fps test.
- Ferrofluid approved as planned; fps test running now, then STOP for OK with screenshots and fps.
- Rules: NO decision on sample 8, POWER into Stronger at 35%, or the two loosened limits. Do not merge `job/rules` (nor `job/bridges`, which merged it) or accept the loosened limits until the user answers; they rate the renders in the lab first.
- When the user sends the lab export: read it, 5 lines on which rules renders were loved vs bad and what that means for the three rules decisions.

**Ferrofluid fps done (Dec 24).** 1920x1080, silent real engine, real lyrics, no model running: materialMix 0 / 0.5 / 1 all 180 fps, p95 5.7 ms, worst 6 / 6 / 11 ms, none over 20 ms; 182-199 React commits per 170 s (about 1 a second, not per frame, cause not profiled). Shots `logs/ferro_fps_shots.png`. **STOP for the user's OK**; `job/smoke-ferro` 8fb33ff not merged (full check and shader review not run). Brain follow-up (A/B sets) running: a44f76dca686759b2.

**User (Dec 24, about 18:20): merge the ferrofluid.** main merged into `job/smoke-ferro`; full check queued behind the brain job's model runs; merge into main only on 8/8. Lab rebuilt (68 clips) and opened for the user to rate.

**Lab export (Dec 24, `Downloads/feedback (1).json`): all 3 ACE-Step bridges bad.** "ok" means only less bad than the others. Generated audio sounds low quality and ruins the transition; POWER should stay over the switch and fade out slowly, not stop suddenly. No rules renders rated, so the three rules decisions stay open. **Decided (user): drop the generated bridges.** Do not merge `job/bridges`, do not wire its live hook or run its overnight command, do not remake the pairs. Branch and renders kept.

**Ferrofluid merged (Dec 24, 8/8 at fe67a33).** Off by default (F key in development). Shaders never separately reviewed. Listening lab now shows only the 8 rules renders (`logs/lab_rate/`, built with `build.py --out logs/lab_rate`); brain A/B sets go into that folder, rebuild only after the user has exported.

**Lab export on the rules renders (Dec 24, `Downloads/feedback (3).json`).** Loved: gear shift, beat juggle, argument, X Gon into HUMBLE, call and response. OK: POWER into Stronger (let the "yeah" part play over it), Get Low into Yeah! (echo awkward). Bad: spoken tag (sudden jump; play the producer tag over the old beat, then move the beat over smoothly). Also: gear shift's very end a bit smoother. Lead's advice: allow 35% for POWER into Stronger, keep both loosened limits. Sample 8 still open. Waiting on the user's answer; nothing applied or merged.

**User (Dec 24): yes to all three.** 35% allowed for POWER into Stronger only, both loosened limits kept, fix the moves from the lab notes (fresh dj-engine-dev running, new versions to `logs/lab_rate2/`). Sample 8 still open. `job/rules` still unmerged until the user has rated the fixes. App opened from main for the user.

**Rules fixes done (Dec 24, `job/rules` ff0b17e, not merged, no full check).** Five changed renders in `logs/lab_rate2/` (1, 2, 3, 4, 7), all pass rules and live gate. Not heard. Switch the lab to them with `build.py --out C:/dev/ai-dj/logs/lab_rate2` after the user has exported the A/B ratings (lab now shows `out/brain_ab`). This listening round is not yet in `docs/MIX-LOG.md` / `MIX-FEEDBACK.md`: add at merge. Brain f03eaad: with real tags model 22/50, planner 23, random 18.4, story-score rule 26; A/B sets A-F built (key `docs/handoff/brain-key.md` on job/brain, do not reveal).

**Step 4 details.** The LLM only chooses from lists the engine gives; the rules, vetoes and planner decide.
- Phase 1, after the ear score (2b), overnight and resumable: `data/brain/songs.json` (energy role opener/builder/peak/breather/closer, vibe words, one line); `data/brain/pairs.json` (story score 0-1 and hook words for every legal pair). Gemini 3.5 Flash Lite (fallback 3.1) rechecks the top 100 by story plus the top 100 by planner score, one pair per request, under 90% of the day's limit, saved after each, resumes next day. Keep both scores; Gemini's wins where it exists. Merge `pairings.json`. Top 100 pairs by planner score: 3 variants each, ear-scored, best kept with a reason. STOP: candidate table, winners, counts, top 15 story pairs with hook words and whether local and Gemini agreed.
- Phase 2 live: request parser (song|artist|vibe|tempo|energy|shoutout|other), honest "not in library", merge duplicates, drop spam, shoutouts as a visualizer text event. Routing over legal paths with 0-2 bridge songs, now/soon/later, honest ETA. Next song: planner top 8, final = planner x 0.7 + LLM x 0.3 (config), reason 12 words at most. Decision log and one HUD line. STOP.
- Phase 3: every 10 min a target energy for the next 10, HUD override buttons.
- Guardrails: schema on every reply; bad JSON, late (60 s before the switch) or server down: planner's top pick, logged "fallback". No internet live. `engine/dj/brain/config.py`: BRAIN (on), LIVE_MODEL, NIGHT_MODEL, GPU offload (off). Never stalls audio; nothing on the GPU while `logs/gpu.lock` is held.
- Tests: fake LLM (schema, fallback timing, no repeat within 45 min, 20 made-up requests, 0/1/2 bridges). Blind A/B: 3 sets on, 3 off, labelled A-F at random in the listening lab; key in `docs/handoff/brain-key.md`, not told before the user rates. Reports 8 lines at most.

STOPs waiting on the user are listed together in one message. Unmerged on purpose: `idea/weak-ends-log`, `job/smoke` (merge OKed), `job/listen` (merged), `job/lyrics-viz` (keep, never merge), `job/port`.

## Next, in order
1. Planned mixes, Gemini tagging, favourites and automatic better voices: done, merged and published (Dec 24). All pairs get planned again after the new rules merge.
6. Mix with the new voices, fresh-eyes review, then send to the user's phone.
7. **Record button:** MP4 of the visuals with the song, visuals only, 1080p. Engine writes its own mix to WAV on a writer thread (nothing new in the callback, no loopback capture); canvas recorded with MediaRecorder; joined with ffmpeg on the engine's sample clock. Done when sync is checked by ear and measurement, a long take has no dropouts. ffmpeg must ship with the installer (check licence).
8. **Installer** (job K). Spec in `prompts/jobs/`.

## Waiting on the user
- Listening to the rules renders before anything merges.
- The questions and listening list in `docs/MORNING.md` under "Needs you".

## Decisions to build from (Dec 23)
- Chaos 3: a trick about every second mix, never the same twice in a row (in job H, done).
- Chaos 0 is safe every time: a favourite with a wild move plays only when picked by hand (with favourites).
- After a hand-picked favourite the set resumes by itself (with favourites).

## Rules for Astra jobs
- The user said to start them through the Astra MCP tool; none is connected, so they OK'd `codex exec` (sandbox on).
- The lead does not do the job's work. Commits only on its branch, never pushes or merges. No polling loop; read the handoff and diff summary only. Then check owned paths, `check.ps1`, 5-line report. Nothing merges until the user says. At most 2 at once.
- Before a job: C: needs 30 GB free. If under, list the oldest files in `out/` by size and ask.

## Improvement ideas (most useful first)
1. Test guard and 2. daily backup: merged Dec 24.
3. Live lyric events from the engine, so smoke lyrics show on real songs (needs contracts and engine work).
4. A button for smoke or orb, and the flash setting (UI).
5. Pair lyrics in smaller batches: running on `job/pair-batches`.
6. Faster checks: pytest takes 16 to 18 min. Running it in parallel needs a new package: ask the user.
7. Log the swallowed error in `planner.weak_ends`: `idea/weak-ends-log`.
8. Phrase grid fix for Hot In Herre (2 bars early); `mixplan` to use `dj.engine.lines`.

## Smaller
- Timing-sensitive test: `Favourites.test.tsx`, "a rating that comes too late": the second read needs `waitFor` (failed once under load, Dec 24).
- Job H leftovers: user to hear the weak line ends; `mixplan` should use `dj.engine.lines` (`docs/contract-requests/h.md`, `entering=True`); log the swallowed error in `planner.weak_ends`; re-time line-ups on an idle PC.
- `analyze`, `stems`, `plan-mixes`: per-song or per-pair lines to `logs/`, short summary on screen.
- Hot In Herre's phrase grid looks 2 bars early. A same-size damaged stem doesn't fall back to Demucs until restart (`engine/dj/engine/tracks.py`).
- Match brightness and bass between songs (send the user a sample first).
- Hourly loop only if the user asks. They may want to replace the Kimi and Gemini keys, since both were pasted in chat.
