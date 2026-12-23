# Job C Brain
## Ready for integration
- Library supports SQLite migrations, scans, search, requests, votes, plays and decision logging.
- Rescans verify TrackId with up to four threads and reuse tags for unchanged files. Corrupt files get a
  ScanError. Read failures keep existing rows. Empty, missing or unreadable roots leave the library intact.
- Ranking is cached per analysis file time. The LRU holds eight full grids per Library.
- Playlist import reads metadata only. Matching and confirmation each hold one immediate transaction.
  Mismatched artists, versions and lengths over 30 seconds apart need review or count as missing.
- SetBuilder plans clean moves. Overlaps fit the outgoing grid. Rough vocal maps favor short blends
  with clear endings.
- A song comes in within its first 45 s and first quarter. If no phrase there is clear, it uses the
  first phrase start and the reason says so.
- It leaves on a phrase 45 to 150 s after coming in (aim 90 s, bangers 135 s): clear of vocals, then
  after verse and hook. A rough map with no clear phrase takes the widest gap. Trusted vocals are
  never cut, so those songs may leave outside the window or play to the end.
## Session integration
- Call `SetBuilder.next` only when unlocked. SetState needs:
  - current_id: the playing track, null for the opener.
  - position_s: the playing deck's playhead in FILE seconds (DeckState.position_s), not time heard,
    and never 0 by default. Heard time is counted from min(position_s, that track's mix-in point).
  - elapsed_s since the set began, target_length_s (null skips cool-down), recent_ids (Library),
    queue_ids, requests, locked and one seed per set.
- Start each song at the plan's in_at_s. A song entered later than that will be left too soon.
- The opener has from_id equal to to_id, bars 0 and out_at_s 0. No playable choice raises LookupError.
- The manual queue comes first, then queued requests, then scoring. Requests respect the two-hour window.
  Small libraries reuse older songs by artist, title and version across copies.
- On now_playing, call end_play(previous_play_id, skipped) then record_play(track_id, transition).
  Mark picked requests scheduled, then played on start. Restore queued status before replanning.
- Give ChaosDial a new seed per decision. Keep Go crazy set until go is true. It bypasses the dial,
  dice, spacing and energy gates. Analysis, stems, phrase and vocal checks still apply.
- Hype doubles nonzero odds and allows a second verse and hook. Wild moves need the stem pass.
- Import raises PlaylistError. Matching and confirmation raise LookupError for unknown selections.
  Repeat requests add a vote. Voting on a finished request has no effect.
## Verification
- `scripts/check.ps1` green. Ten simulated hours on the 20 real songs: median heard 98 s, 52 to 134 s (before: 149, 1 to 211).
## Known issues
- The vocal maps are rough (confidence 0.3). Blends are 85 of 372 moves. On a rough map, 8 bars are allowed over
  a guessed line when a cut there would land mid-line too. Trusted maps never do that. Not judged by ear.
- On trusted maps the out point is picked before checking that a blend fits there, so real stem maps may give
  more cuts than needed. Re-measure once stems exist (job H).
- Listening, playlist spot checks and private playlist sign-in remain open.
