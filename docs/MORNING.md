# Morning list (night of Dec 23, 2026)

## Done
- **The app plays by itself.** On your real library it finds new songs, measures them in the background, picks what comes next and mixes it. Start it with `npm run dev`.
- **Live mixing** is in the app, reviewed and tested.
- **Effects bank:** 204 sounds made on your PC, 201 good enough to keep. No air horns.
- **Beat bug fixed:** No Idea, For The Night, goosebumps and Rack City were counted at the wrong speed. They are measured again.
- **Sample 9** with your new songs is on your phone.
- **30-minute silent run:** 17 songs mixed on your sound card with the volume at zero, no dropouts.
- **All 32 songs are split** into vocals and beats, with word timings.
- **Visual effects** for every wild move are in. Checked in the real window: each starts within 5 ms of its moment.
- **Wild moves are in the app:** 19 tricks plus the Go crazy button. In two simulated 45-minute sessions all 16 landed on the beat, with no holes or dropouts. Vocals now leave at the end of a sentence, and skip takes the soonest good way out (about 15 to 20 s, at worst about 2.5 minutes).
- **Sample 10:** you said most changes are fine and the weak ones were the ones listed. The quiet spots at 0:30 and 1:04 were gaps left between the clips when the sample was put together, not the app.
- **Sample 11** is on your phone: the app mixing by itself for 9 minutes with no gaps, with the weak changes replaced.
- **Blank window fixed:** the first `npm run dev` after an update could stay empty.

## Still going (Dec 23, about 16:45)
- **Last wild moves fixes: merged.** All 8 checks passed on the branch and the review was clean: no uncovered silent gap in more than 600 test mixes, and line-ups are about twice as fast (median 1.4 s clean, 2.2 s with Go crazy, worst 9.4 s). Main is being checked again before it goes to GitHub.
- **Leftover from that review:** Rack City now stays on far too long (165 s), and two of its pairs have no passing mix. Astra is fixing it.
- **Better voices:** the voice check for songs you add later was made stricter, because a broken voice could slip through on a stretch with only vocals. Being checked. Your old files stay as they are. The model's licence is unclear, so it stays off GitHub and out of the installer.
- **Pre-planned mixes:** the review fixes are done. On the same 40 pairs it now keeps 90 mixes instead of 70. Astra is matching it to the new wild moves now. Then another review, and a full new plan on the new moves and voices.
- **29 more songs (AI DJ set 2):** all readable, none doubled, all with cover art. Their voices are being split on the graphics card now. Next they are measured for speed, key and phrases, and used as a fair test: the mixing was tuned on the first 32 songs and has never met these. When they are processed, they move into `test_audio`, as you asked.
- Then: a new sample with the new voices, favourites, AI bridges, installer

## Needs you
1. Listen to sample 14 (sent at about 15:45: the songs of sample 11 with today's fixes, still the old voices). More than half the clean mixes now start the new song without its voice for a moment. Does that feel good? If you have time, also listen to sample 12 (hype, 8 minutes, the app on its newest code) and write down the times that sound off or go quiet. The dip at 4:00 was real and is fixed since.
2. Open `out/fxbank.html` in your browser and say which effects sound bad.
3. Try the phone request page on your phone, with the app open.
4. Tap along to check the speed of Hello (131), 2 MUCH $ (134), So Easy (70), KEHLANI Remix (159.6) and Going Bad (86).
5. What should Lock do? For now: stay on this song until its last good exit. Skip still works.
6. The plain cut on the first beat (`drop_on_1`) came up too often in the silent run. It is becoming a last resort, covered with an echo or a swell. Say if you want it gone completely.
7. How wild should chaos 3 be? The plan says a 30% chance with at least 4 normal mixes in between. In a simulated 45 minutes that gave 4 tricks in 23 mixes. I'd raise it to about every second mix. Yes or no?
8. Better sound for low quality songs: 31 of your 32 songs have full treble (up to about 19 to 20 kHz). Only Still D.R.E. is cut off, at 16 kHz. Name any other song that sounds bad to you, and where. Planned after the current jobs: matching brightness and bass between songs, with your files left untouched.
9. When you add a new song, the better voice split needs your graphics card for about 3 minutes. It waits until no music has played for 5 minutes. Is it fine if that happens while you play a game with the app open, or should it wait until you say so?
10. Listen to Rack City from 2:50 to 3:08 in the new voices when they are in. From 2:56 to 3:02 the new voice is silent where the old split has something faint. No words were found there, so it is probably beat that the old split took for a voice.

## Failed or not checked
- This morning 14 of the 992 possible song pairs had no fully clean mix. With today's fixes it is 2, both out of Rack City.
- At about 16:46 the PC ran low on memory because too many jobs ran at once, and they were all stopped. Nothing was lost. Two heavy jobs run at a time now, so things take longer.
- Three effects had no clear hit and were left out.
- Work stopped from about 2:50 to 5:40 because the usage credits ran out. Nothing was lost.
- Astra hit its usage limit at about 6:20, and again at about 12:33 (back at 4:25 PM). Claude agents do its work until then. The Claude limit also stopped the wild moves job from about 14:55 to 15:40; its work was saved.
- The go crazy timing test failed on this busy PC for a while. It was slow line-ups, now fixed.
- You have heard samples 9 to 11 and the new voices. The latest fixes and the 90 planned mixes have only been measured, not listened to.
