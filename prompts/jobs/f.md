# Job F: UI shell and dark theme

You are job F (UI shell) on branch job/f-ui. Read prompts/jobs/every-job.md, then only docs/CONTRACTS.md section 4, docs/VISUALIZER.md "Dark theme and layout". Look at docs/visualizer-reference.png for the mood.
You own app/src/ui/, app/src/styles/, app/index.html. Develop against `npm run dev:mock`.
Build the layout, tokens, panels and controls exactly as "Dark theme and layout" says. The visualizer is a full-bleed layer owned by job G: mount `<Visualizer />` from app/src/viz (stub until G merges) behind your panels and never render per frame in React.
- Zustand store fed by the WS client in app/src/shared (lead) or your own thin hook over it.
- Now playing bar with cover, title, artist, BPM, Camelot key, countdown to next mix.
- Two deck waveforms (canvas 2D, precomputed peaks from /tracks/{id}) with beat grid, phrase markers, playhead, vocal spans tinted.
- Queue + requests drawer, chaos dial 0-3, Go crazy button, skip, lock, play/pause, grid nudge dialog.
- Accent colour = live palette core/edge with the contrast guard, as CSS variables, eased over 600 ms on track change.
- Keyboard: Space play/pause, N skip, L lock, 0-3 chaos, G go crazy, F full-screen visualizer, Esc exit.
Done when: every control hits the mock engine, the layout holds at 1100x700 and 2560x1440, and the accent follows the 3 fixture palettes.
