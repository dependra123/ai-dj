# Smoke lyric_word request

Please emit one optional WebSocket event per vocal word. Send the complete line before the first audible word for stable layout. Align with job/lyrics-viz and add optional punch and repeat_index.

```json
{"type":"lyric_word","track_id":"demo","word":"Zumei","start_ms":800,"end_ms":1750,"line_id":"v1","punch":true,"hook":false,"title":false,"echo":false,"repeat_index":0}
```

Use the FX engine clock after tempo adjustment for positive half-open intervals [start_ms, end_ms). Use the vocal source track even over another deck. Require nonempty words, unique line_id per occurrence, line flags hook/title and word flag echo. Sort by start_ms and deduplicate by track_id, line_id and start_ms. Invalidate stale cues and resend current and future lines on seek, reconnect, clock reset or timing change.

An occurrence ID alone cannot identify repeated hooks. Supply the same zero-based repeat_index on every word of an occurrence, counting prior appearances of that hook within the track. Flip polarity on odd indices only with a line_id. Omit the index to disable flips. Without a punch flag use the last word. Replace the six-word split with local width-based phrase grouping and a three-row hook limit. Missing events leave live smoke without text.

Lead integration needs schema, generated types, emission and EngineClient routing. SmokeStage now has a local lyricFeed. Add `client.on('lyric_word', this.live.accept),` to its cleanups when routing lands. Call `this.live.accept(null)` before resending after discontinuities that do not reset the audible clock. The development preview uses invented words only.
