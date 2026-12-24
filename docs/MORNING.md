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

## Still going (Dec 23, about 18:00)
- **Your mix with the new songs:** 10 of the 29 are being split into vocals and beats, 3 are done. Then it is recorded, checked and sent to your phone.
- **Pre-planned mixes: merged into main** after a clean review and all 8 checks, but the live app doesn't use them yet. On the same 40 song pairs it keeps 100 mixes (90 before), 39 pairs have a calm option (19 before), and all 100 play back identically. Next: a few fixes, connect it to the app, then plan all pairs. For all 61 songs that takes about 15 hours, so it runs over a few nights and starts after the new voices are in.
- **Better voices:** connected on their own branch. Three reviews found real problems in the check that catches broken voices; the last one is being fixed. Your old files stay as they are. The model's licence is unclear, so it stays off GitHub and out of the installer.
- **Rack City leaving too late:** fixed on a branch, but almost every clean mix became an echo, so that is being changed before it goes in.
- **29 more songs (AI DJ set 2):** all measured for speed, key and phrases. 17 have their better voice. The rest of the splitting follows after your mix, then they move into `test_audio`, as you asked.
- Then: favourites, AI bridges, installer

## Needs you
1. Listen to sample 14 (sent at about 15:45: the songs of sample 11 with today's fixes, still the old voices). More than half the clean mixes now start the new song without its voice for a moment. Does that feel good? If you have time, also listen to sample 12 (hype, 8 minutes, the app on its newest code) and write down the times that sound off or go quiet. The dip at 4:00 was real and is fixed since.
2. Open `out/fxbank.html` in your browser and say which effects sound bad.
3. Try the phone request page on your phone, with the app open.
4. Tap along to check the speed of Hello (131), 2 MUCH $ (134), So Easy (70), KEHLANI Remix (159.6) and Going Bad (86).
5. What should Lock do? For now: stay on this song until its last good exit. Skip still works.
6. The plain cut on the first beat (`drop_on_1`) came up too often in the silent run. It is becoming a last resort, covered with an echo or a swell. Say if you want it gone completely.
7. How wild should chaos 3 be? The plan says a 30% chance with at least 4 normal mixes in between. In a simulated 45 minutes that gave 4 tricks in 23 mixes. I'd raise it to about every second mix. Yes or no?
8. Better sound for low quality songs: 31 of your 32 songs have full treble (up to about 19 to 20 kHz). Only Still D.R.E. is cut off, at 16 kHz. Name any other song that sounds bad to you, and where. Planned after the current jobs: matching brightness and bass between songs, with your files left untouched.
9. When you add a new song, it gets the quick split by itself. The better voice needs your graphics card for about 3 minutes, and the app can't tell if you are gaming, so that part is off for now. Should the app do it by itself after 5 minutes without music, or do you want to start it yourself?
10. Listen to Rack City from 2:50 to 3:08 in the new voices when they are in. From 2:56 to 3:02 the new voice is silent where the old split has something faint. No words were found there, so it is probably beat that the old split took for a voice.
11. The planner's rules still refuse 4 of the 7 changes you liked in the samples (they still play live). Tell me if you would like more daring planned mixes.

## Failed or not checked
- This morning 14 of the 992 possible song pairs had no fully clean mix. With today's fixes it is 2, both out of Rack City.
- At about 16:46 the PC ran low on memory because too many jobs ran at once, and they were all stopped. Nothing was lost. Two heavy jobs run at a time now, so things take longer.
- Three effects had no clear hit and were left out.
- Work stopped from about 2:50 to 5:40 because the usage credits ran out. Nothing was lost.
- Astra hit its usage limit at about 6:20, and again at about 12:33 (back at 4:25 PM). It ran out again at about 17:40 and is back at 9:40 PM. Claude agents do its work until then. The Claude limit also stopped the wild moves job from about 14:55 to 15:40; its work was saved.
- The go crazy timing test failed on this busy PC for a while. It was slow line-ups, now fixed.
- You have heard samples 9 to 11 and the new voices. The latest fixes and the 90 planned mixes have only been measured, not listened to.
