# Job G: Visualizer

## Works
- Orb, particles, fog, blurred cover, bloom/ACES/vignette/SMAA/grain, OKLab palette and vibe blending, bass swap pulse, filter fade dimming, hard cut with 80 ms flash, idle orb, quality auto-step.
- `<Visualizer quality backgroundCover reducedMotion expanded />`, all optional; type `VisualizerProps`. Changes never rebuild the renderer.
- The orb sits between the panels (200 px top, 280 px bottom, `layout.ts`). It grows to full size when `expanded` is true, or on page full screen if `expanded` is left out. If F's full-screen mode only hides panels, pass `expanded`.
- Dev panel: Ctrl+Shift+V. In dev, `window.__viz` is the live stage.

## For job I
- Add `app/src/viz/events/index.ts`; it is imported automatically. Call `registerVizEffect(ctx => ({ frame(ctx) {}, dispose() {} }))`.
- `ctx.mod` (time, spin, size, punch, amp, lineWidth, lineGain, fillGain, particles, bloom, exposure, flash) resets every frame. `ctx.at(engineMs, fn)` runs on the audible frame. `ctx.addPass`, `ctx.orb.shell()` for ghosts, `uWipe`/`uCore2`/`uEdge2`, `uDissolve`. Ghosts, wipe and dissolve were tried on screen; `addPass` was not.

## Timing and recovery
- `ctx.at` waits while the engine clock is unknown. A disconnect or clock restart drops all tasks, and waking a hidden window drops the missed ones, so an effect must not rely on a second `at` to end it.
- Reduced motion resets `mod`, ripples, punch, flash and bursts after effects run. Uniforms or passes an effect writes itself are not covered: check `ctx.reducedMotion`.
- An unknown next track holds the current look, then blends over 0.4 s once `now_playing` names it. Hard cuts flash only when the incoming look is known. Joining a hard cut midway never guesses its moment.
- Phrase starts are guessed every 32 beats in `isPhraseStart` (`stage.ts`) until `beat.is_phrase` exists.

## Measured (RX 6800 XT, 180 Hz 1080p display, other apps running, mock engine)
- High with a 2560x1440 canvas (emulated size, the display is 1080p): 180.0 fps over 20 s, p99 5.8 ms, worst 6.5 ms, GPU 3.5 ms.
- Same in page full screen: 179.8 and 179.6 fps over 10 s each. An earlier 8 s run right after switching gave 136 fps; four repeats (two windowed, two full screen) did not show it again.
- Beat flash, from before the review fixes: 4.3 to 10.1 ms after the beat on the engine clock. Never checked against speakers.

## Differs from the spec
- Auto caps the level so mesh cells stay above 4.8 px, or the lines merge into a skin. That gives Medium at 1600x960, High at 1440p, Ultra at 4K. Manual settings ignore it.
- Extra glow-coloured fog (`fog`), because 25% shadow alone is far darker than the reference. Line colours get 1.25x saturation (`vivid`) to offset ACES.
- Every beat brightens the lines a little, and ripples spread from their source instead of starting everywhere.

## Test
- `npm run test`, then `npm run dev:mock -- --remote-debugging-port=9343` and `node scripts/shot.mjs --port 9343`.
- Vite doesn't watch files under `.worktrees`, so restart the app after edits there. A covered window pauses the loop; add `--disable-features=CalculateNativeWinOcclusion` for screenshots.

## Open
- Not run with the real engine, the real shell, or for longer than a few minutes. Filter fade and echo out were not viewed on screen.
- Auto learns the refresh rate while drawing. A GPU that never once reaches the display rate would be taken for a slower display, so Auto would not step down.
- A window hidden briefly between a hard cut's start and its peak loses that cut's flash; the colours still change over 0.4 s.
