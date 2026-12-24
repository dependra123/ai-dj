# Job M handoff
From engine with DJ_LIBRARY on test_audio and DJ_DATA_DIR on this worktree's out/full, run
`python -m dj.mixplan.cli --top 6 --limit 40 --workers 1`. Add `--verify` to replay or `--report` to read.
A worker that dies is replaced (5 a run) and its pair put aside the second time. `--report`, `--verify` and `--wav`
skip plans that are out of date. **All plans made before this round are**, so plan again before use.
## Live integration (built on job/m-live)
- `Session` has a `mixes` thread. It refreshes the snapshot at the start, and when plans, the effects bank, the library or
  its measurements changed, or play was pressed again (stems are only remade in silence). It looks every 30 s and waits until
  two looks agree, so while `plan-mixes` runs new pairs mostly wait until it stops. Without plans it reads nothing.
- `Engine._line_up` places a planned clean mix first, then the live search as before if there is none. Never on a skip,
  a lock, a relook or a pair that keeps failing. Then tricks: when a planned one is ready, the dial
  gets only those (score and live `fit` are different scales). The picked recipe is replayed, not rendered live.
- `mixplan.preview()` (new) gives a recipe's plan in milliseconds, so what follows is known before anything is rendered.
- What changed against the old steps, because of job H's last round:
  - A planned mix must land within 100 s + 2 bars of the song's entry. A trick may go past that only as far as 2 bars after
    the ready clean mix, as live ones do.
  - A clean move that played last or twice lately stays on the shelf (`planner.tired`).
  - A planned clean mix on a weak line end plays only if the live one is on a weak end too, or before a live last
    resort. A planned trick on one waits for a live trick on a measured end.
  - The last trick is taken out in `_roll` for planned ones too. At chaos 0 they aren't even offered, except on Go crazy.
    No unforced trick, planned, live or the brain's, is installed at 0. Turning the dial to 0 puts the clean mix a trick
    replaced back at once, or takes the trick off and makes a new one. Only a trick that is already in the ring plays on.
  - A change during a replay doesn't throw the finished clean mix away, as with live ones.
- A refresh that fails or meets a locked file is tried again after 30 s, then ever longer, up to 10 minutes.
- A recipe that can't be replayed goes into `_unfit` until the next refresh and is logged as `fallback`. It never counts
  against the pair or the move. "Planned ahead" marks one that plays; `planned` lines say why one didn't.
- `mixplan` uses `lines.voice_map` now, `entering=True` for the new song, and asks for a sentence end there, not any
  breath. `engine/lines` is part of the rules version.
## Checks and stems
- No clean mix is planned that lands later than the live limit, counted from where the song most likely came in.
- Both cues and a wild move's chosen source are phrase starts, H's check and veto count, renders are full.
  Mixplan adds drum timing (20 ms), clipping, a one-bar level step and losses, in full and above 300 Hz.
## Results
- The 40 pairs, two rounds ago: 100 kept, one empty pair, 39 with a calm mix, all replayed identically.
- Refresh at 3,540 made-up pairs usually holds other threads 3.5 to 13 ms. Now and then a full garbage collection
  falls into one: 119 to 161 ms (239 at worst before). The sound has 2 s in the ring, so it doesn't notice.
- Not done: check.ps1, planning any real pair again, listening, a live session with real songs and planned mixes. How long
  a replay takes next to playback isn't measured; it gets 10 s, or longer if live rendering has been slower.
- Thumbs down don't reach the live lookup until job N is merged: pass its ids as `down=` in `Engine._candidates`.
