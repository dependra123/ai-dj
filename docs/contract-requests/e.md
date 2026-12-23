# Contract requests from job E (Server)

CONTRACTS section 3 additions. No schema, type or dependency changes.

1. `dj.brain.Library(db_path).tracks(q: str = "") -> list[Track]` and `.track(track_id) -> Track | None`.
   Why: `/tracks`, `/tracks/{id}`, covers and phone search/request need them; only `scan()` is listed.
   `q` is a case-insensitive match on artist and title. Until they exist those routes answer 501.
2. `Engine.engine_ms() -> float`, `Engine.output_latency_ms: float`, `Engine.sample_rate: int`.
   Why: `hello` and `clock` must use the same clock as telemetry `engine_ms`. The app keeps the largest
   offset it has seen, so a second clock breaks sync. The server uses these if present, else its own.
3. Say who keeps requests and votes (table `requests`). Today the server holds them in memory
   (`dj.server.book.RequestBook`), so they are lost on restart and the set brain cannot see votes.
4. Say who calls `SetBuilder.next` and `Engine.plan`. The server calls neither.
