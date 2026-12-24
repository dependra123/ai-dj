# AI DJ plan (condensed from "AI DJ app plan", Dec 20 2026)

A mix engine that plays my own rap files like an open-format club DJ: quick-mixes every 1 to 2 minutes on the phrase, keeps most transitions clean, and now and then throws a planned wild move. My YT Music playlist says what I like and roughly what order; the audio always comes from files on my PC. Friends request songs from their phones on my Wi-Fi.

## How hip-hop DJs mix (rules the engine follows)
- Play part of the song: usually a verse and a hook, bangers get a second verse.
- Never cut mid-line or before the hook. Switch on the 1 at a section join.
- Dropmix is the core move: new song on the 1, or one beat early on the 4 when its vocal pickup starts before the bar.
- Rap songs lack DJ intros: loop a short intro/outro to beatmatch over, use echo, backspins, brakes.
- Tempo range is wide. Big BPM jumps get quick cuts, not long blends (no blend across more than 8% BPM).
- Vibe/production/wordplay link matters more than BPM. Clean mixes before tricks.

## Features
| Feature | Mode | What it does |
|---|---|---|
| Library scan | Core | Tags BPM, key, downbeats, sections, energy, vocal-free spots |
| Playlist taste | Core | Reads YT Music playlist names, matches to local files, lists missing ones |
| Auto set builder | Core | Orders by energy, BPM, key; warm-up, peak, cool-down |
| Quick mixing | Core | Verse + hook then move on the phrase; bangers longer |
| Clean transitions | Core | Bass swap, drop on 1 or 4, echo out, filter fade |
| Loudness match | Core | Every track to -14 LUFS |
| Request page | Core | Phone page on LAN: search library, request, upvote |
| Now playing | Core | Desktop app: waveforms, next song, countdown to next mix, skip, lock, 3D visualizer |
| Chaos dial | Wild | 0 to 3, plus Go crazy button |
| Stem tricks | Wild | Acapella over next beat, drums-only breaks |
| Turntable FX | Wild | Spinback, vinyl brake, stutter loop, scratch-style cuts |
| AI risers/drops | Wild | Stable Audio 3 effects bank (made offline) stretched to the grid; acestep.cpp bridges at exact BPM and key when the GPU allows |
| DJ tags | Wild | My recorded tags on hype moments. No air horns |
| Pre-planned mixes | Wild | Works out and test-renders the best transitions for likely song pairs ahead of time, keeps only those that pass the checks |
| Saved favourites | Wild | Thumbs up or down on a transition. A favourite replays exactly as it was, and ratings steer later picks |
| Wordplay links | Wild | Lyrics so one song's last line sets up the next |

## Transition library
| Transition | How the app does it | Tier |
|---|---|---|
| Bass swap blend | 8 bar overlap (16 dragged, see MIX-FEEDBACK), low EQ swap on a downbeat, outgoing fades before its next vocal | Clean |
| Drop on the 1 | Hard cut at a phrase boundary | Clean |
| Drop on the 4 | Cut one beat early when incoming vocal pickup is on beat 4 | Clean |
| Echo out | 1/2 beat echo tail with feedback ramp, new song lands on next 1 | Clean |
| Filter fade | Filter sweep over 4 to 8 bars into a drop | Clean |
| Intro loop | Loop 1 to 2 bars of incoming intro until outgoing hook ends | Spicy |
| Backspin | Reverse + pitch-down envelope on last beat, new song on the 1 | Spicy |
| Vinyl brake | Slow-down over 1 beat, silence gap, slam | Spicy |
| Stutter loop | Loop roll 1, 1/2, 1/4 beat on outgoing vocal stem, release | Spicy |
| Same-song switch | Crossfade into own remix on matching bars | Spicy |
| Acapella over beat | Demucs vocal, key-shifted, over next beat for 8 to 16 bars | Wild |
| Wordplay blend | Match a closing word to an opening line | Wild |
| Double drop | Drums from one, vocals from the other, same downbeat | Wild |
| Tempo jump | Hard cut or AI riser bridge | Wild |
| AI bridge | acestep.cpp clip at target BPM and key, made while current song plays; falls back to a bank bridge stretched and key-shifted, then a hard cut | Wild |
| Tag drop | Recorded tag on hype moments, never over a vocal line | Wild |

## When it goes wild
1. Gates (all must pass): 4+ transitions since last wild (not at chaos 3); both tracks fully analysed with stems ready; phrase boundary within 8 bars; no vocal line cut.
2. Energy flat or rising. A dip after a peak gets a clean blend (not at chaos 3).
3. Dice roll by chaos dial: 0 never, 1 = 8%, 2 = 15%, 3 = about every second mix (35% right after a trick, 75% after one normal mix, 100% after two).
4. Score each wild move for fit (BPM gap, key, vocal-free spots, wordplay) and pick from the top 3 at random; never the same trick twice in a row, also with normal mixes in between and in Go crazy. If only the last trick fits, the mix stays clean.
5. Go crazy forces the next transition wild. A request marked hype raises the odds for its own entrance.
Every decision is logged with its reason.

## Pre-planned mixes and favourites
1. A **mix recipe** is everything needed to replay a transition: both song ids, in and out beats, the moves in order with their settings, clips, seed, versions.
2. In the background or overnight, take each song's most likely next songs (tempo, key, energy, playlist order), try several recipes per pair and render them offline.
3. Throw out any that fail docs/MIX-FEEDBACK.md: a cut inside a word, a silent vocal, a hole or level jump at the change, drums off the grid, clashing keys, two full vocals at once.
4. Score the rest by the checks and by my ratings of similar moves. Keep the best few per pair, so the same pair doesn't always sound the same.
5. Live order: my favourite for this pair, then the best pre-planned recipe, then a live wild move, then a clean transition. Something is always ready, so planning never delays the music. The chaos dial still decides how often wild recipes play.
6. Thumbs up saves the exact recipe and favours its move and style. Thumbs down stops that recipe and lowers similar ones. I can hear, rename and delete favourites.
7. If a song file, its beat fix or its stems change, its recipes are rebuilt. A favourite that no longer fits is flagged to me, never silently changed or deleted.
Checks catch broken mixes, not boring ones. My ratings are the only measure of taste.

## Tools
beat_this (beats/downbeats, CPU), librosa (key), Demucs htdemucs (stems, CPU overnight, ~1.5x track length), pedalboard (Rubber Band stretch, FX), sounddevice/WASAPI (output), pyloudnorm, faster-whisper (CPU, word timings for safe vocal cuts, and wordplay), Stable Audio 3 Small-SFX and Small-Music (effects and short bridges, CPU, made offline; Stability Community License + Gemma terms, free for personal use), acestep.cpp Vulkan build of ACE-Step 1.5 (bridges with BPM/key control, untested on RX 6800 XT), ytmusicapi get_playlist (metadata only), FastAPI, SQLite, mutagen + Pillow + numpy (cover art and palette). Essentia has no Windows Python package: don't use it.

## Phases (don't start the next until "done when" is true)
0. **Scaffold** (lead). Done when: `npm run dev:mock` opens the dark window with a moving orb, and `scripts/check.ps1` is green.
1. **Setup + analysis.** Done when: `python -m dj analyze` caches a full analysis for all 20 test songs.
2. **Two-song blend.** Done when: `python -m dj blend` renders a WAV that sounds like a real DJ bass swap between two songs at different BPMs.
3. **Live engine + desktop app.** Two decks in real time, look-ahead scheduler, 5 clean transitions, telemetry to the visualizer. Done when: 30 minutes unattended, no clicks or dropouts, orb on beat.
4. **Set brain.** Library DB, playlist import and matcher, scoring, warm-up to peak arc. Done when: it builds a 1-hour set from my playlist and I'd skip fewer than 3 picks.
5. **Spicy and wild.** Overnight stem pass, Stable Audio 3 effects bank, spicy + wild moves, word timings, chaos dial, visual events, then pre-planned mixes and saved favourites. Done when: wild moves land on the beat 9 times out of 10 in a logged session, no vocal is cut inside a word, a favourite replays the same every time, and I like at least 7 of 10 pre-planned mixes I hear.
6. **Requests.** Phone page with QR code, upvotes. Done when: a friend's request plays within 3 songs.
7. **AI layer.** acestep.cpp bridges at exact BPM and key, cached, with the bank as fallback; whisper lyrics for wordplay. Done when: an AI bridge plays at the right BPM and key with no gap.
8. **Polish + package.** Tags, set recording to file, installer. Done when: the installed app runs from the Start menu with no dev tools open.

## Risks
- GPU: AMD's Windows PyTorch lists RX 7900/9000, not RX 6800 XT. Plan on CPU for torch; try acestep.cpp Vulkan. Stable Audio 3 Small runs on CPU, so AI effects work either way.
- Stable Audio 3 has no BPM or key control. Bank clips must be stretched and pitch-shifted onto the grid; prefer unpitched sounds (noise risers, impacts) for anything played over a track.
- AI can't play a song I don't own. Requests only work for files on my PC.
- YT Music is metadata only.
- AI sounds need about one song of warning.
- Beat grids on rap aren't perfect (live drums, triplets, beat switches). Ship a manual grid fix (nudge + set downbeat).
- Wild moves can sound bad; they're gated and logged for tuning.
- Posting recorded sets online can get copyright-flagged.
