# V · Better voices

## Works
* `tools/separator/split.py`: BS-RoFormer in its own Python (README there). Hash check, `weights_only`, offline,
  resumable, no half files.
* `dj.analysis.voices`: `available`, `upgrade`, `pending`, `run_when_idle`. New stems and measurements appear in
  `cache/<id>/voices-v1` with one folder rename. Old files stay, so open or held stems stay valid.
* Real run on No Idea (saved voice): stems sum to the song at -134 dB (plain Demucs set: -34.5 dB), worst second
  -92 dB, no gaps, all 6,810,108 frames. Words 232 to 300, unknown 35 s to 17 s (not checked by ear).

## After review
* New songs are split before the next upgrade; failures rest per song; one worker at a time. No card: only
  upgrades rest. The card waits for 5 quiet minutes. A song cut off by a closed app or a dead PC goes last.
* Saved voices are never written over. A refused one is kept (`voices/<id>.refused.flac`); `--accept <id>` takes it.
* "Needs a listen" (`separator\worker.json`, `listen`) takes two refusals a day apart; Demucs stems kept.
* All 32 saved voices pass the voice check; silent, noise, holed and whole-song versions are refused.
## Connected
* Stems, words, the stem store, line-ups and offline renders read the new set; one mix is pinned to one set, also
  on mixdown's four threads and for readers that look in another data folder. The store keys on the publication.
* A damaged new set isn't read (Demucs stems instead) and is made again by the next pass; a held (locked) one is left alone.
* The server starts the worker while nothing plays (never under pytest, never without the separator). It only
  uses the card when `DJ_VOICES_CARD_WAIT_S` is set; the manual command may use it without.
## Run it on real songs (with nothing playing, from `engine`)
```
uv run python -m dj.analysis.voices --one    # first song only
uv run python -m dj.analysis.voices          # every split song
```
It reuses the voices in `%LOCALAPPDATA%\ai-dj\separator\voices`; the card is only needed for songs without one.
Songs with no Demucs stems yet are left to `python -m dj stems` (or the idle worker).
## Tests
`tests/analysis/test_voices.py` (fake separator, no card), `tests/engine/test_stem_sets.py` (publish mid-mix),
`tests/core/test_session.py`. Only the touched files were run after connecting; no `check.ps1` by me since.
## Known issues
* Disk: about 90 MB more per song (24-bit), and the old stems stay. About 3 GB for 32 songs.
* `split.py` has not run on the real model (slicing 8 and 128, as the batch). The worker needs the Demucs and
  Whisper weights already cached; it blocks the network.
* No card priority: music starting kills the separator. Packaged builds skip the worker.
* Where Demucs took music for voice and the new voice agrees, it is judged by a match of 0.5 with a backing
  about as loud. Digital silence is never taken there, so some instrumentals will wait for a listen.
* Made-up audio only for bleed: a near-silent (not all-zero) answer under very loud bleed could still pass.
