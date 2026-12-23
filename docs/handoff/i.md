# Job I: Visualizer events

## Works (`app/src/viz/events/`, picked up by the visualizer on its own)
- fx: backspin (reverse spin, trail pass, snap), brake (freeze, dim, flash on the slam), stutter (motion loops
  per roll), echo (3 ghosts per tap), tag (ring), riser (tighten, burst), impact (punch, rim flash), ai_bridge
  (dissolve, reform on a downbeat), go_crazy (1 bar RGB split + slices, doubled ripples).
- A brake inside a transition slams on that transition's `peak`; outside one, on the sound coming back.
- A double drop holds the outgoing colours and vibe until `peak`, then splits, flashes and merges.
- A paused engine (silence and a standing beat) holds every cue and move where it is.
- At most 3 brightness pulses in any second (`pulses.ts`). Stutter and echo get 2 of them, so the hit they
  build to still shows. Line gain, bloom and exposure are clamped (`LIGHT` in `director.ts`).
- `stage.ts` estimates the refresh rate from the median frame, skips hitches and can raise it after 15 s.
- transitions: acapella_over_beat (incoming colours creep in from the left), double_drop (two orbs merge in 2 bars).
- Timed on `at_ms` / `starts_at_ms` against `ctx.audibleMs`; redrawn from scratch each frame, so hidden window,
  reconnect, clock restart, 0.5 s of silence, skip or dispose leave nothing behind. No timers.
- Reduced motion: only the palette changes of the two transitions. Cloud size follows the quality level.

## Measured (RX 6800 XT, 180 Hz display, mock engine, events fired by the dev script)
- First frame 0.2 to 5.5 ms after the audible time on the engine clock (one frame is 5.6 ms).
- High at 2560x1440 (emulated): 180 fps during every effect (one run dipped to 172 in echo), GPU under 4.1 ms.
- Auto (Medium) at 1600x960: 175 to 180 fps. One run had a single 166 ms hitch and Auto stepped to Low;
  cause unknown (other jobs and the user were on the PC), not seen in the earlier full run.
- Not checked against speakers.

## How to test
- `npm run test`. In a worktree without the Electron binary set `ELECTRON_EXEC_PATH` to another copy's.
- `npm run dev:mock`, then in the console `__vizfx.run()`, `__vizfx.fire('riser', 8)`,
  `__vizfx.move('double_drop', 4)`, `__vizfx.starts` (dev builds only).
- Vite doesn't watch `.worktrees`: restart the app after edits there.

## Stubbed and known issues
- Never run against the real engine or job H's moves. `brake`, `stutter` params and bridge timing are assumed
  as written in `docs/contract-requests/i.md`.
- `drop` and `filter` fx are left to job G; `drop` only ends a brake. `horn` or unknown names draw nothing.
- `move()` in the dev script doesn't change the mock's song, and the fixture's own bass swap (30 s of each
  minute) cuts a fired move short.
- Stutter strobe is outline brightness only (no white flash). Rolls faster than the pulse limit skip some.
- The pulse limit covers these effects only, not the stage's own beat glow or hard-cut flash.
- The stage's own scheduled tasks and cover background are not held by a pause or a double drop.
- A display that really changes to a slower refresh without changing size is noticed only after 15 s.
- Spec readings: the backspin snap only happens if the stage already began that transition. "3 ghosts per echo
  tap" means three at staggered radius each tap. Go crazy lasts 1 bar, not the event's 2000 ms.
