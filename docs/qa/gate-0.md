# Gate 0: scaffold (2026-12-22)

Node 26.15, Electron 45.8.2, Python 3.12.10, torch 2.16.0+cpu.

- PASS `scripts/check.ps1` green in about 4 s. Planted errors made ruff, mypy, eslint, tsc, codegen drift and the banned-code scan fail, as they should.
- PASS `npm run dev:mock` opens the dark frameless window. The orb turns, and the palette went orange, purple, cyan in shots at 3, 24 and 44 s (`out/gate0/sheet.png`).
- PASS WebGL2 is hardware accelerated: ANGLE, AMD Radeon RX 6800 XT, Direct3D 11. Electron 45 reports this under `webgl`; there is no separate `webgl2` key.
- PASS `dj serve --port 0 --token t` prints `READY <port>`. `/state` answers 401 without the token and 200 with it.
- PASS codegen makes no diff. Banned-code scan is clean.

Also checked: 60 Hz telemetry (59.7 measured), 180 fps at 1600x960, one engine restart after a kill, no engine left after closing the window (mock and real).

To look at yourself: the caption buttons and window drag. Screenshots don't include them.
