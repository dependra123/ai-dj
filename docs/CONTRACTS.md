# Contracts (lead owns; jobs read only)

The lead turns this into JSON Schema under `contracts/schemas/*.schema.json`, runs `npm run codegen`, and writes fixtures under `contracts/fixtures/`. Changes go through `docs/contract-requests/<job>.md`. Units: seconds (float) for track time, ms for wall/engine clock, 0..1 for levels.

## 1. Track data
```
TrackId      = first 16 hex of sha1(file size + first 1 MB + last 1 MB)
Track        { id, path, title, artist, album, duration_s, sample_rate, added_at }
Waveform     { track_id, version, duration_s, peaks: float[], low: float[] }   # equal time bins, 0..1; low = under 200 Hz
Analysis     { track_id, version, bpm, bpm_confidence,
               beats: float[], downbeats: float[],          # seconds
               phrases: int[],                              # indexes into downbeats where an 8-bar phrase starts
               sections: [{start, end, label}],             # label: intro|verse|hook|bridge|outro|unknown
               energy_per_bar: float[],                     # 0..1
               vocal_spans: [{start, end}], vocal_free: [{start, end}],
               vocal_confidence,                            # low until spans come from the vocal stem
               key: {camelot, name, confidence}, loudness_lufs, gain_db_to_target,
               grid_override?: {offset_s, downbeat_index} }  # downbeat_index: the beat where a bar and an 8-bar phrase start
Stems        { track_id, drums, bass, vocals, other }       # paths to 44.1k FLAC, may be null until stem pass
CoverArt     { track_id, source: embedded|folder|none, path, sha1, width, height }
Palette      { track_id, colors: [{hex, oklab:[L,a,b], weight, role}], is_monochrome }
                                                              # role: core|edge|glow|accent|shadow, exactly one each
Vibe         { brightness, saturation, warmth, contrast, texture }   # all 0..1, from the cover
```
Cache: `%LOCALAPPDATA%\ai-dj\cache\<track_id>\{analysis.json, waveform.json, palette.json, cover.jpg, cover.json, stems\*.flac}`. FX bank: `%LOCALAPPDATA%\ai-dj\fxbank\<kind>\<id>.{wav,json}` plus `index.json`. `palette.json` is `{version, palette: Palette, vibe: Vibe}`. Every JSON carries `version`; bump to invalidate.

### Library folder
`DJ_LIBRARY` can be any folder: other drives, network shares, spaces, any language, paths past 260 characters. These lead-owned helpers are the only way in, so jobs never walk folders, hash files or read `DJ_*` settings themselves:
```
dj.config.load_config() -> Config {library, test_audio, data_dir, db_path, cache_dir, fxbank_dir, out_dir}   # env var beats engine/.env
dj.files.iter_audio_files(folder, on_error=None) -> Iterator[Path]
dj.files.library_info(folder) -> LibraryInfo {path, status: ok|unset|missing|not_a_folder|unreadable|empty, audio_files, message}
dj.files.track_id(path) -> TrackId
dj.files.os_path(path) -> str                              # wrap every open(), soundfile, mutagen and ffmpeg path in this
```
- The library is read-only. Everything we write goes under `data_dir` (`%LOCALAPPDATA%\ai-dj`, or `DJ_DATA_DIR` in tests) or `out/`.
- A scan checks `library_info` first. Unless status is `ok` it changes nothing, so an unplugged drive never empties the database. Rows under a subfolder that failed to read are kept too.
- Two files with the same TrackId are one track. Keep the first path that still exists and count the rest as duplicates.
- Files can be mp3, m4a, aac, flac, wav, ogg, opus or aiff. All 20 test songs are `.opus`.

## 2. SQLite (`%LOCALAPPDATA%\ai-dj\dj.db`)
```
tracks(id PK, path UNIQUE, title, artist, album, duration_s, mtime, analysed_v, stems_ready, palette_v)
playlists(id PK, source, external_id, name, imported_at)
playlist_items(playlist_id, position, title, artists, album, duration_s, track_id NULL, match_score)
plays(id PK, track_id, started_at, ended_at, transition_in, skipped)
requests(id PK, track_id, requested_by, votes, hype, status, created_at)  # status: queued|scheduled|played|rejected
decisions(id PK, at, kind, from_track, to_track, transition, tier, reason_json)
```

The ratings module in `brain/ratings.py` creates `ratings(id, at, mix_key, spot, up)` and
`favourites(id, mix_key, name, recipe, files, created_at, broken)`.

## 3. Python module interfaces
```
dj.analysis.analyze(path: Path, *, force=False) -> Analysis
dj.analysis.waveform(path: Path, bins=2000) -> Waveform    # cached like Analysis
dj.analysis.loudness(path) -> float                       # LUFS
dj.art.extract_cover(path) -> CoverArt | None              # embedded first, then cover/folder.jpg|png
dj.art.palette(cover: CoverArt | None) -> tuple[Palette, Vibe]   # None -> default cyan palette
dj.brain.Library(db_path).scan(folder) -> ScanReport
    .tracks(q="") -> list[Track]      .track(track_id) -> Track | None      # q matches artist and title, any case
    .add_request(track_id, name) -> RequestItem      .vote(request_id) -> RequestItem     # LookupError for an unknown id
    .requests() -> list[RequestItem]                 # queued and scheduled, most votes first, then oldest
    .set_request_status(request_id, status)          # Library owns requests; methods are safe from any thread
dj.brain.import_playlist(url_or_id) -> PlaylistImport     # ytmusicapi get_playlist, metadata only
dj.brain.match_playlist(playlist_id) -> MatchReport {matched[], fuzzy[], missing[]}
dj.brain.confirm_match(playlist_id, position, accept: bool) -> MatchReport   # settles one fuzzy match
dj.brain.SetBuilder(library).next(state: SetState) -> PlannedTransition
dj.brain.ChaosDial.decide(ctx) -> WildDecision {go: bool, move?: str, reason}
dj.engine.Engine(config)
    .state() -> AppState
    .engine_ms() -> float   .output_latency_ms: float   .sample_rate: int      # the one clock behind every engine_ms on the wire
    .start() .stop() .play() .pause() .skip() .lock(bool)
    .queue(track_id, at: "next"|"end", source="auto"|"request", votes=0) .set_votes(track_id, votes) .set_chaos(0..3) .go_crazy()
    .plan(PlannedTransition) .nudge_grid(track_id, offset_s, downbeat_index)
    # lock(True): stay on this song until its last safe phrase start. skip() still works
    # queue() and nudge_grid() raise LookupError for an unknown track
    .subscribe(cb)                                         # receives EngineEvent (section 4), never called from the audio thread
dj.ai.fxbank.FxBank(cache_dir)
    .build(plan: FxBankPlan)                              # offline; runs tools/sa3 as a subprocess
    .pick(kind, bars, bpm, camelot: str | None, seed) -> FxRender
FxClip   { id, kind, model: sa3-small-sfx|sa3-small-music|acestep, prompt, seed, duration_s, sample_rate,
           hit_at_s, pitched: bool, camelot?, bpm?, lufs, path }
                                                          # kind: riser|downlifter|impact|sweep|reverse_cymbal|tape_stop|vinyl|rewind|glitch|drum_bridge|melodic_bridge
FxRender { audio_path, start_offset_s, hit_at_s, stretch_ratio, semitones }   # engine aligns hit_at_s to the target downbeat
                                                          # pick() has already stretched, shifted and turned the file down: don't apply them again
                                                          # LookupError when nothing fits; may take a second, so call it ahead of time
dj.ai.bridges.request(bpm, camelot, bars, energy, deadline_s) -> BridgeJob   # acestep.cpp; .result() -> FxRender | None on miss
dj.engine.transitions.REGISTRY: dict[str, Transition]     # Transition{name, tier, min_bars, render(ctx) -> RenderPlan}
dj.engine.render_offline(a, b, transition, out_wav)       # phase 2 blend and test harness
PlannedTransition { from_id, to_id, transition, out_at_s, in_at_s, bars, stretch_ratio, tier, reason }
dj.analysis.lyrics.safe_cut(track_id, beat) -> bool        # true only at a breath   .load(track_id) -> Lyrics | None
dj.analysis.stems.load_stems(track_id) -> Stems            .stem_levels(track_id) -> dict      # empty until the song is split
move.settings(ctx) -> dict (plain JSON)                    move.replay(ctx, settings) -> RenderPlan   # same settings, same audio
dj.mixplan.best_recipe(from_id, to_id, chaos, recent, *, after_s=0.0, down=()) -> MixRecipe | None    # from the cache, returns at once
dj.mixplan.candidates(from_id, to_id, recent, *, after_s=0.0, down=(), failed=()) -> Candidates {calm, tricks}    # last complete snapshot
dj.mixplan.replay(recipe, old, new, stems) -> Replayed {ctx, made, outgoing}    # control thread; checks the hashes first
dj.mixplan.preview(recipe, old, new) -> (ctx, RenderPlan)    # the plan in milliseconds, nothing rendered
dj.mixplan.stamp(config)    # changes when the saved plans do
dj.mixplan.warm(config=None), refresh(config=None)    # on a worker: at start, and after new analyses, effects, stems, plans or removed songs
MixRecipe { id, from_id, to_id, transition, tier, out_at_s, in_at_s, lands_at_s, bars, stretch_ratio, seed, settings, clips[], versions{},
            checks[] {name, ok, value?, note}, score, reason, audio_hash?, created_at }
Favourite { id, name, recipe: MixRecipe, created_at, problem? }
```

`dj/session.py` (lead, written at merge) joins these up: it scans at startup and after a library change, and on each `now_playing` asks `SetBuilder.next` for a plan and passes it to `Engine.plan`. No job calls another job's code for this.

## 4. Wire protocol (engine <-> app)
Control API on `127.0.0.1:<port>`, header `Authorization: Bearer <token>`. CORS must allow `http://localhost:*`, `http://127.0.0.1:*` and `null` (the packaged app loads from file://). POSTs that return nothing else return `{ok: true}`.
```
GET  /ratings                 -> RatingState
POST /ratings {mix, rating}   -> RatingState        # 409 once the next mix has started
GET  /favourites              -> Favourite[]
POST /favourites/{id}/rename {name}    POST /favourites/{id}/delete
GET  /favourites/{id}/audio   -> audio/wav          # 409 with the reason when it can't be played
GET  /state                    -> AppState {deck_a, deck_b, queue, chaos, locked, playing, library_count}
GET  /library                  -> LibraryInfo
POST /library {path}           -> LibraryInfo               # saves and rescans when status is ok or empty
GET  /tracks?q=                -> TrackListing[] {track, palette}
GET  /tracks/{id}              -> TrackDetail {track, analysis, waveform, palette, vibe}   # null until analysed
GET  /tracks/{id}/cover        -> image
POST /play | /pause | /skip | /go-crazy
POST /lock {locked}            POST /chaos {level}
POST /queue {track_id, at}     POST /grid {track_id, offset_s, downbeat_index}
POST /playlist/import {url}    -> {import: PlaylistImport, report: MatchReport}
POST /playlist/confirm {playlist_id, position, accept} -> MatchReport
GET  /api/qr                   -> image                     # QR code of the phone page URL
WS   /ws?token=                -> EngineEvent stream
```
EngineEvent (`type` field):
```
hello       {engine_version, sample_rate, output_latency_ms, engine_ms}
clock       {engine_ms, output_latency_ms, deck_a, deck_b}       # 1 Hz, for sync and playheads
                                                                 # DeckState {track_id, position_s, engine_ms, rate, gain, playing}
telemetry   {engine_ms, audible_at_ms,                           # 60 Hz
             bands: float[16],                                   # log-spaced 30 Hz..16 kHz, 0..1, pre-smoothing
             bass, mid, high, rms, onset,                        # 0..1; onset = normalized spectral flux
             beat: {index, phase, bar_phase, is_downbeat, is_phrase},   # phase 0..1 within beat
             bpm, energy, crossfade,                             # crossfade 0 = deck A only, 1 = deck B only
             transition: {name, tier, progress} | null}
now_playing {deck, track, analysis_summary, palette, vibe, cover_url}
next_up     {track, palette, transition, starts_in_s}
transition  {phase: "start"|"peak"|"end", name, tier, from_id, to_id, bars, starts_at_ms}   starts_at_ms = when this phase happens, on the engine clock
fx          {name: backspin|brake|stutter|echo|filter|drop|tag|riser|impact|ai_bridge|go_crazy, at_ms, duration_ms, params}
queue       {items: [{track, source: auto|request, votes}]}
decision    {kind, reason}                                       # for the log panel
error       {code, message}
lyric_word  {type, track_id, line_id, word, start_ms, end_ms, title, hook, echo, punch?, repeat_index?}
lyric_reset {type}
```
`lyric_word`: one sung word that will be heard. `[start_ms, end_ms)` is on the same clock as `fx.at_ms`. `track_id` is the song the voice comes from. `line_id` is one occurrence of one line; a whole line is sent in order, about 5 s before its first word (less right after a change). `title`/`hook` mark the line, `echo` the word thrown into an echo, `punch` a hard-hitting word (left out when false), `repeat_index` earlier occurrences of the same hook line in the song (hook lines only).
`lyric_reset`: drop every word held. It goes out when something sent is no longer true (skip, another mix, pause, the clock moved); current and upcoming lines follow again once audio runs. A client also drops its words when the socket closes; a new connection gets the words still to come. No words means no events. `lyric_word` omits absent fields instead of sending null. Deduplicate by `track_id, line_id, start_ms`.

LAN request server on `0.0.0.0:8765` exposes only: `GET /` (phone page), `GET /api/search?q=`, `POST /api/request {track_id, name}`, `POST /api/vote {request_id}`. Rate limit 10 req/min per IP. No control endpoints on this listener.

## 5. Fixtures (lead writes in scaffold)
- `contracts/fixtures/telemetry_120bpm.jsonl`: 60 s of synthetic telemetry at 60 Hz, 120 BPM, kick on every beat, a transition at 30 s.
- `contracts/fixtures/now_playing_*.json`: 3 tracks with different palettes (dark warm, saturated purple/pink, monochrome). Their covers are `contracts/fixtures/covers/<track_id>.png`.
- `contracts/fixtures/analysis_click120.json` + `test_audio/_click120.wav` generated by `scripts/make_click.py` (120 BPM click, accented downbeats) for sync tests.
