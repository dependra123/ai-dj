# Job F · UI shell and dark theme

## Implemented
- Drag bar and connection status, full-bleed visualizer host, glass now-playing panel, live palette and mix countdown.
- Two canvas waveforms with beat and phrase markers, vocal tint, grid editor and crossfader. Playheads and beat glow use refs and animation frames.
- Transport, chaos, library search and queue actions, requests with votes and QR, playlist review, decision log and settings.
- Folder picker passes paths unchanged, displays engine messages and can recheck unavailable folders. Valid libraries with no tracks poll every 1.5 s. Incomplete track details poll every 6 s.
- Playback follows fresh clock samples and command acknowledgments. Background state refreshes keep the session visible. Grid edits stay with their original track.
- Search renders at most 150 hits. The request QR retries on demand and reconnect. Full-screen mode wakes on pointer movement. Reduced motion suppresses UI pulses and transitions.

## Checked
- From the repo root, `npm.cmd run lint`, `npm.cmd run typecheck` and `npm.cmd test` passed (23 tests in 3 files).
- Testing Library runs the Node mock engine directly for REST and WebSocket integration, including transport, grid edits, both queue positions and fuzzy acceptance.
- Regression tests cover scan completion, stale clocks, focus, countdown remounts, pause/resume, 10,000 search hits, analysis polling, folder recovery, pinned edits, shortcuts, QR recovery and expanded mode.

## Lead checks and open items
- The lead reviewed the original UI at 1100×700, 1600×960 and 2560×1440. These review fixes still need the lead's Electron check and `scripts/check.ps1`.
- Try Space, N, L, 0–3, G, Q, F and Esc. Check the countdown, playheads, focus rings and full-screen wake in Electron.
- The shell passes quality, backgroundCover, reducedMotion and expanded for job G. Tests check the props with a stand-in. This worktree still has the scaffold visualizer.
- The mock returns a fixture image for QR and acknowledges grid saves without changing the analysis. Phone scanning, persisted grids and real audio remain unverified.
- The lead committed everything on `job/f-ui` and made the last small fixes after the second review.
