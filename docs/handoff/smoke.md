# Smoke phase 2 — ferrofluid

Smoke config defaults materialMix to 0 to preserve the approved Phase 1 image.
In development press F for ferrofluid to cycle 0 → 0.5 → 1 → 0 on the mounted smoke stage.
Any value in [0, 1] blends continuously before wild effects, grain and foreground lyrics.

Both dye channels use the same core luminance, so their sum gives height in units of coreY.
The display shader reuses the four edge samples at ±2 dye texels for the normal.
Relief starts at 8 plus 4 × bass and 6 × hit. Reduced motion suppresses both boosts.
The body uses 5.5% core colour. Highlight powers are 96 and 24 with a squared grazing rim.
Cover accent, core and edge colours follow the existing palette sweep.

Per frame the stage clamps one float and passes it through the existing uniforms.
Zero skips metal shading. Positive mixes add one normal, two specular powers, rim and blend
per display pixel. No added texture reads, targets, passes or React state updates.
The solver still uses five target pairs and 19 draws including display per full step.

Lint, typecheck, 192 tests and capture script syntax passed. Blend tests inspect shader source.
The mock helper adds material-0, material-0.5 and material-1 each suffixed -no-lyrics or -hook.
For live --fps below, select full metal with F twice from default before measuring.
GPU checks remain open for shader compilation, identical zero output on matched inputs,
highlight strength, lyric contrast, motion and effects, and 1080p at 60 fps with audio
and zero frame-driven React commits. GPU time has not been measured.

# Smoke phase 1

Smoke is the default. Set localStorage.VIZ_MODE to "orb" or "smoke" and reload.
Missing EXT_color_buffer_float falls back to the original orb.
Development keys L, R and V toggle fixture lyrics, the centre ring and the stored renderer.
Ctrl+Shift+V still opens the orb panel. Preview defaults on with the development mock only.

## Built and tuned in app/src/viz/smoke/config.ts

- Colour uses coreY 0.045 in linear light with sRGB output, chromaGain 1.35, minChroma 0.04, edgeGain 0.85 and accentGain 0.32.
  Dye input tapers above 0.65 per channel. Only the core gets output encoding.
  The display wipe follows the outgoing deck's crossfader direction. sweepWidth is 0.18 and sweepMs is 450.
  Startup, seeks and ID changes require a live reading within 0.02 of home (A 0, B 1) before tracking.
  Split changes flow and veil dims the body. Only explicit snaps bypass fader gating before landing.
  Without a next palette it waits for the track change. Peak and track changes share a sweep.
- Motion uses baseX, driftX, driftY, rates and vignetteEnd. Alternating jets use energy, jetBass,
  jetEvery, jetGain and jetMs. Two invisible sources use quietScale, mixed bass and beat impulses
  between lines. Drop and double_drop use burstGain and burstMs.
- grain and dust stay in display. denseStart, maxCurl and maxSpeed bound dense flow.
  Limits ramp from 0.9 to 1.15 density. Bridge sparkle uses 2 px cells with independent jitter.
  Five target pairs, 12 Jacobi iterations and 19 draws including display per step. No new solver passes.
  Reduced motion suppresses impulses and sweeps and settles after 0.6 simulated seconds.
- Montserrat Black caps use trackingEm, strokePx, shadowBlurPx and shadowAlpha.
  Verses stay left at verseX 0.05. verseCap is 0.065 and fadeMs is 375. Last word punches by default.
  Hooks use stackedCenterX 0.42, stackedCenterY 0.455, hookCap 0.11 and lineHeight 0.95. Odd repeat_index flips identified lines.
  Single words use heroCap 0.11 at centre. The current ghost uses ghost 0.08 and ghostScale 2.5,
  shrinking below 2.2 when necessary to keep 5% margins.
- enableCenterRing, ringGain, markX, markY, markPx and markMs control lyric accents.
  The 256x144 foreground mask stores per-pixel release coverage and lifetime. wakeMs is 750.
  wordPush is 0.35 for the newest revealed word. Glyph uploads happen on changes only.
- offsetMs and rimMs independently gate go_crazy and impact at 4000 ms. flash defaults off.
  SMOKE_FLASH set to "on" in localStorage opts into three-frame inversion with a 20 s cooldown.

## Lead verification from repository root

Run checks in PowerShell.

```powershell
Push-Location app
npm.cmd run lint
npm.cmd run typecheck
npm.cmd test -- --configLoader runner --no-cache
Pop-Location
```

Start the mock in one terminal. Run the second command in another once playback and next-up are ready.
Keep reduced motion off. The helper switches through orb and leaves smoke selected.

```powershell
npm.cmd run dev:mock -- --remote-debugging-port=9333
node app/src/viz/smoke/capture.mjs
```

scripts/shot.mjs captures before eval, so each invocation arms the next scene.
Ignored output goes under app/src/viz/smoke/captures/<timestamp>/.
Check orb, no lyrics, partial/full verse, two/three-row hook, hero, long ghost, both wipe directions,
switch midpoint, all nine SCRIPT effects, filter, drop, acapella_over_beat, double_drop, filter_fade,
bass_swap, hard_cut, drop_on_1, tempo_jump, vinyl_brake and transition_backspin.
Midpoints and event ages are held for inspection while the fluid evolves.

Stop the mock. Start the real audio engine and local AI, then launch the app and run the helper
in separate terminals. Keep playback active and smoke visible at 1920x1080 throughout.

```powershell
npm.cmd run dev -- --remote-debugging-port=9333
node app/src/viz/smoke/capture.mjs --fps
```

Record GPU status, average FPS, p95 animation frame interval and Visualizer commits for 300 s each
with preview off then on. Target 60 fps, 16.67 ms and zero frame-driven commits.
The commit count includes parent updates. Check unexpected commits with React Profiler.

## Known gaps

Lint, typecheck and 178 tests passed. Lead reviewed 34 captures before this fix round.
Recheck shaders on GPU, especially core contrast, dense shear, bridge weave and hook clearance
at 1280x720. Layout tests estimate cap metrics. Dye readback and live throughput remain unverified.
Live lyrics are wired (0816d8b) and were seen on real songs; sync by ear is open. See docs/contract-requests/smoke.md. The stage detects
large audible clock jumps. Explicitly invalidate before resend on seeks that keep the clock continuous.
