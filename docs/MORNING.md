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
- **Sample 10** is on your phone: the app mixing by itself, 11 tricks.
- **Blank window fixed:** the first `npm run dev` after an update could stay empty.

## Still going
- Pre-planned mixes: started.
- Small wild moves fixes left over from the last review: some tricks still drop the level too much, a full song can slide into a very quiet intro, and borrowed drums sometimes bring a clashing melody along.
- Then: favourites, AI bridges, installer

## Needs you
1. Listen to samples 9 and 10. For 9, write down the times that sound off. For 10, say which of the 11 tricks you like and don't like.
2. Open `out/fxbank.html` in your browser and say which effects sound bad.
3. Try the phone request page on your phone, with the app open.
4. Tap along to check the speed of Hello (131), 2 MUCH $ (134), So Easy (70), KEHLANI Remix (159.6) and Going Bad (86).
5. What should Lock do? For now: stay on this song until its last good exit. Skip still works.
6. The plain cut on the first beat (`drop_on_1`) came up too often in the silent run. It is becoming a last resort, covered with an echo or a swell. Say if you want it gone completely.
7. How wild should chaos 3 be? The plan says a 30% chance with at least 4 normal mixes in between. In a simulated 45 minutes that gave 4 tricks in 23 mixes. I'd raise it to about every second mix. Yes or no?

## Failed or not checked
- 14 of the 992 possible song pairs have no fully clean mix yet. 11 of them go into In My Feelings. The app uses the least bad spot there.
- Three effects had no clear hit and were left out.
- Work stopped from about 2:50 to 5:40 because the usage credits ran out. Nothing was lost.
- Astra hit its usage limit at about 6:20 (back at 10:43 AM). Claude agents are doing its work until then.
- Nobody has listened to anything made tonight. All checks are measurements.
