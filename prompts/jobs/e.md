# Job E: Server

You are job E (Server) on branch job/e-server. Read prompts/jobs/every-job.md, then only docs/CONTRACTS.md section 4.
You own engine/dj/server/ and engine/tests/server/. Wrap dj.engine.Engine (stub until B merges).
1. FastAPI control API + /ws exactly per CONTRACTS section 4, bearer token on every route and the WS query. Bind 127.0.0.1 only.
2. WS fan-out: engine events go through an asyncio queue; telemetry is dropped (latest wins) for slow clients, never buffered without bound.
3. `dj serve --port 0 --token T` prints `READY <port>` first.
4. Separate LAN listener on 0.0.0.0:8765 with only the 4 request endpoints, rate limit, and a single mobile HTML page (dark, matches docs/VISUALIZER.md tokens): search, request, upvote, "your request is #N". Serve a QR code PNG of the LAN URL at /api/qr on the control API (not the LAN one).
Tests: auth rejects bad token; LAN listener has no control routes; WS survives a client that never reads.
Done when: `npm run dev` with the stub engine shows live data in the app, and a phone on the same Wi-Fi can search and request.
