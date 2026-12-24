# Job G: Visualizer

You are job G (Visualizer) on branch job/g-viz. Read prompts/jobs/every-job.md, then only docs/CONTRACTS.md section 4 (telemetry, now_playing, transition, fx), docs/VISUALIZER.md. Match docs/visualizer-reference.png.
You own app/src/viz/. Develop against `npm run dev:mock`.
Export `<Visualizer />` (fills its parent, owns its canvas and render loop) and `vizBus` (an event emitter for transition/fx events; job I extends it in wave 2).
Implement docs/VISUALIZER.md sections "Orb", "Sound mapping", "Colour", "Vibe mapping", "Post", "Particles", "Background", "Transitions (wave 1 part)", "Sync" and "Performance" exactly.
Ship a dev panel (Ctrl+Shift+V): FPS, frame time, quality level, live band meters, palette swatches, sliders for every mapped parameter.
Done when: with the default palette it looks like the reference, it swaps cleanly through the 3 fixture palettes, beat flashes line up with the click fixture, and it holds 144 fps at 2560x1440 on High (or reports which step it drops to).
