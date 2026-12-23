# Job E: Server
## Works
- Control API and `/ws` per CONTRACTS section 4. Token on every route (a blank one is refused at start);
  127.0.0.1 only; READY first. Engine exceptions are JSON 500 with CORS headers.
- WS: bounded queue per client, newest telemetry only; other events in order or the client is dropped and
  its socket closed. A new client gets a snapshot, then only what the snapshot didn't already show.
- LAN page on 0.0.0.0:8765: search, request, upvote, "#N". Titles escaped, no paths. Port taken: 503 on
  `/api/qr`, `error` event, app runs.
- One vote per browser (cookie, else address). 10 requests/min and 24 connections per *address*, so phones
  behind one address share both. A request is not listed or votable until the engine has accepted it.
- Shutdown refuses new changes (503) and gives running ones 3 s before `engine.stop()`.
- `/grid`: 422 for the engine's ValueError (beat outside the grid), 404 for LookupError.
- Old-version caches are ignored. Both listeners use a selector loop (`server/guard.py`).
## Stubbed (501 until B and C merge)
Play controls, queue, grid (B). Tracks, search, requests, playlist (C). Analysis and waveform need A.
## Lead: still to wire
- `dj/session.py`: build one `Engine`, then `serve(..., engine=engine, on_library_changed=fn)` from
  `__main__.py`. `fn(folder)` runs on a request thread, so scan in the background.
- Session and `SetBuilder` must expect a phone request to be both in `engine.queue(id, "end")` and in
  `Library.requests()`. The server marks it `played` on `now_playing`, `rejected` if queue fails.
  Nothing sets `scheduled`.
- B: publish now_playing, next_up, queue from `subscribe`. If it publishes clock, the server stops its
  own. `start()` runs on a background thread. `stop()` is skipped when the app dies (`os._exit`).
  Subscribers may read SQLite (now_playing, queue), so don't emit those from a timing-critical thread.
- B: `app.py Events` still falls back if `engine_ms/output_latency_ms/sample_rate` are missing; once B
  is in, call them directly. `engine.config` keeps the old folder after `POST /library`.
- C: the server builds `Library(db_path)` per call, from several threads. F: show the `lan_unavailable`
  error event, and the QR from `imageUrl('/api/qr')`.
## Test: `cd engine; .venv\Scripts\python.exe -m pytest tests/server` (64 tests, about 25 s).
## Not tested
- A real phone on Wi-Fi; the page's script and cookie in a real browser since these fixes. Windows Firewall
  may ask about Python on first launch; without "allow on private networks" phones can't connect.
- Anything against the real engine or library, or `dj serve` from Electron since these fixes. A long run.
## Known limits
- `now_playing` carries no start time: the same song starting again on the *same* deck counts as a repeat.
- Clearing cookies gives another vote (still rate limited). Votes are forgotten on restart.
- A failed desktop queue refresh after a phone request is only logged; the next queue event corrects it.
- A call stuck past the 3 s drain may outlive the engine. Many addresses could still keep the page busy.
- The QR uses the default-route address (a VPN would win). A taken port is not retried.
