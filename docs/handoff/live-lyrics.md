# live-lyrics

The real engine now sends `lyric_word` and `lyric_reset` (wire rules: docs/CONTRACTS.md section 4).

## The one line for the visualizer
    const off = client.onLyrics((words) => { this.words = words })
`client` is the EngineClient the stage already gets; call `off()` in dispose. `words` is the whole live list
(`LyricWordEvent[]`, by `start_ms`), so the renderer keeps only the latest. Compare `start_ms`/`end_ms` with
`client.audibleMs()`. Words stay up to 2 s after they end. It is called once per arriving word.

## How it works
- `engine/dj/engine/lyric_events.py`. Cached words are read when a song is loaded (control thread); a
  transition's words are worked out from its clips when it is put on the timeline; the events thread maps them
  onto the mixer's segments. The audio callback is untouched, and so are the mix rules and the audio.
- A voice counts as heard from clips of the whole mix or the vocal stem, above -15 dB (gain plus mid cut), not
  filtered away, for at least half the word. Loops give a new line each pass.
- Clips with an effect function (stutter, backspin and so on) send nothing for that stretch.
- No events for: no cached words, or more unreadable voice than readable lines (the reading of "bad lyrics";
  there is no other marker). Errors are logged by type only, never with text.
- Server: keeps the words since the last reset for new connections.

## Notes for the lead
- The EngineEvent union lives in `protocol.schema.json`, not `engine.schema.json` as docs/OWNERSHIP.md says.
- `lyric_reset` is an addition to the two requests: the simplest way to invalidate stale words.
- `punch` needs tags.json (energy_words); without it there is none, and the renderer uses the last word.

## Test
    PYTHONPATH=<worktree>/engine python -m pytest engine/tests/engine/test_lyric_events.py engine/tests/server/test_lyrics.py
    cd app && npx vitest run src/shared

## Not verified
- Nothing was heard or seen with a real device and a real library: sync by ear is open.
- Not run (memory limit): the rest of engine/tests (test_live, server, mixplan) and scripts/check.ps1.
- The first words of a set can arrive less than 5 s ahead if a song starts with its voice.
