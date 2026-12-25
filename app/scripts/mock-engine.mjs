// Stands in for `python -m dj serve`: same READY line, REST routes and WebSocket, fed by contract fixtures.
// node app/scripts/mock-engine.mjs --port 0 --token dev
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { join, resolve } from 'node:path'
import { parseArgs } from 'node:util'
import { WebSocketServer } from 'ws'

const { values: args } = parseArgs({
  options: {
    port: { type: 'string', default: '0' },
    token: { type: 'string', default: 'dev' },
    'exit-with-parent': { type: 'boolean', default: false }
  }
})
const fixtures = resolve(import.meta.dirname, '..', '..', 'contracts', 'fixtures')
const read = (name) => readFileSync(join(fixtures, name), 'utf8')
const telemetry = read('telemetry_120bpm.jsonl').trim().split('\n').map(JSON.parse)
const songs = [1, 2, 3].map((n) => JSON.parse(read(`now_playing_${n}.json`)))
const covers = new Map(
  songs.map((s) => [s.track.id, readFileSync(join(fixtures, 'covers', `${s.track.id}.png`))])
)

const LATENCY_MS = 40
const SONG_MS = 20_000
const FRAME_MS = 1000 / 60
const LOOP_MS = telemetry.length * FRAME_MS
const started = performance.now()
const engineMs = () => performance.now() - started

const state = { chaos: 1, locked: false, playing: true, library: 'C:\\Music\\Fixtures' }
let index = 0
let songStart = 0
let queue = [1, 2].map((n) => ({ track: songs[n].track, source: n === 1 ? 'auto' : 'request', votes: n - 1 }))
const sockets = new Set()

const send = (event) => {
  const text = JSON.stringify(event)
  for (const socket of sockets) if (socket.bufferedAmount < 1_000_000) socket.send(text)
}

const song = () => songs[index]
const next = () => songs[(index + 1) % songs.length]
const otherDeck = (deck) => (deck === 'a' ? 'b' : 'a')
let liveDeck = 'a'

function deck(name) {
  const live = name === liveDeck
  const track = (live ? song() : next()).track
  const position = live ? (engineMs() - songStart) / 1000 : 0
  return {
    track_id: track.id,
    position_s: Math.max(0, position),
    engine_ms: engineMs(),
    rate: 1,
    gain: live ? 1 : 0,
    playing: live && state.playing
  }
}

const clock = () => ({
  type: 'clock',
  engine_ms: engineMs(),
  output_latency_ms: LATENCY_MS,
  deck_a: deck('a'),
  deck_b: deck('b')
})
const nowPlaying = () => ({ ...song(), deck: liveDeck })
const queueEvent = () => ({ type: 'queue', items: queue })
const nextUp = () => ({
  type: 'next_up',
  track: next().track,
  palette: next().palette,
  transition: {
    from_id: song().track.id,
    to_id: next().track.id,
    transition: 'bass_swap',
    out_at_s: SONG_MS / 1000,
    in_at_s: 0,
    bars: 8,
    stretch_ratio: 1,
    tier: 'clean',
    reason: 'Mock: next fixture in the list'
  },
  starts_in_s: Math.max(0, (songStart + SONG_MS - engineMs()) / 1000)
})

function changeSong(reason) {
  index = (index + 1) % songs.length
  mixNumber += 1
  rated = null
  liveDeck = otherDeck(liveDeck)
  songStart = engineMs()
  send(nowPlaying())
  send(nextUp())
  send(queueEvent())
  send({ type: 'decision', kind: 'transition', reason })
}

const peaks = (seed) =>
  Array.from({ length: 2000 }, (_, i) => {
    const phrase = 0.55 + 0.35 * Math.sin((i / 2000) * Math.PI)
    return (
      Math.round(phrase * (0.6 + 0.4 * Math.abs(Math.sin(i * 0.7 + seed) * Math.cos(i * 0.13))) * 1000) / 1000
    )
  })

function detail({ track, analysis_summary: info, palette, vibe }) {
  const beat = 60 / info.bpm
  const beats = Array.from({ length: Math.floor(track.duration_s / beat) }, (_, i) => i * beat)
  const downbeats = beats.filter((_, i) => i % 4 === 0)
  const quarter = track.duration_s / 4
  const span = (from, to) => ({ start: from * quarter, end: to * quarter })
  return {
    track,
    analysis: {
      track_id: track.id,
      version: 1,
      bpm: info.bpm,
      bpm_confidence: 0.95,
      beats,
      downbeats,
      phrases: downbeats.map((_, i) => i).filter((i) => i % 8 === 0),
      sections: ['intro', 'verse', 'hook', 'outro'].map((label, i) => ({ ...span(i, i + 1), label })),
      energy_per_bar: downbeats.map((_, i) => 0.4 + 0.5 * Math.sin((i / downbeats.length) * Math.PI)),
      vocal_spans: [span(1, 1.8), span(2, 2.9)],
      vocal_free: [span(0, 1), span(1.8, 2), span(2.9, 4)],
      vocal_confidence: 0.3,
      key: { camelot: info.camelot, name: info.key_name, confidence: 0.8 },
      loudness_lufs: -9,
      gain_db_to_target: -5,
      grid_override: null
    },
    waveform: {
      track_id: track.id,
      version: 1,
      duration_s: track.duration_s,
      peaks: peaks(1),
      low: peaks(2)
    },
    palette,
    vibe
  }
}

const match = (n, score, id = songs[n].track.id) => ({
  item: {
    position: n,
    title: songs[n].track.title,
    artists: [songs[n].track.artist],
    album: null,
    duration_s: 200
  },
  track_id: id,
  score
})
let report = {
  playlist_id: 'mock',
  matched: [match(0, 98)],
  fuzzy: [match(1, 82)],
  missing: [{ ...match(2, 0, null), item: { ...match(2, 0).item, title: 'Not In Your Folder' } }]
}
const libraryInfo = () => ({ path: state.library, status: 'ok', audio_files: 3, message: '3 audio files.' })
const byId = (id) => songs.find((s) => s.track.id === id)
const OK = { ok: true }

// Thumbs and favourites: enough for the panel. Any mix after the first song change can be rated.
let rated = null
let mixNumber = 0
let favourites = []
const ratingState = () => ({
  mix: mixNumber ? `mock-${mixNumber}` : null,
  transition: mixNumber ? 'bass_swap' : '',
  from_title: mixNumber ? songs[(index + songs.length - 1) % songs.length].track.title : '',
  to_title: mixNumber ? song().track.title : '',
  rating: rated,
  saved: rated === 'up',
  message: mixNumber ? '' : 'Nothing to rate yet.'
})
function rate({ mix, rating }) {
  if (mix !== `mock-${mixNumber}` || !['up', 'down', 'undo'].includes(rating)) return null
  favourites = favourites.filter((f) => f.id !== mix)
  rated = rating === 'undo' ? null : rating
  if (rating === 'up')
    favourites.unshift({
      id: mix,
      name: `${ratingState().from_title} into ${ratingState().to_title}`,
      recipe: { transition: 'bass_swap' },
      created_at: new Date().toISOString(),
      problem: null
    })
  return ratingState()
}
function favouritePost(path, body) {
  const [, root, id, action] = path.split('/')
  const found = root === 'favourites' && favourites.find((f) => f.id === id)
  if (!found) return undefined
  if (action === 'rename' && typeof body.name === 'string') return ((found.name = body.name), OK)
  if (action === 'delete') return ((favourites = favourites.filter((f) => f !== found)), OK)
  return null
}

const isLevel = (v) => Number.isInteger(v) && v >= 0 && v <= 3
const posts = {
  '/play': () => ((state.playing = true), OK),
  '/pause': () => ((state.playing = false), OK),
  '/skip': () => (changeSong('Skipped by you'), OK),
  '/ratings': rate,
  '/lock': ({ locked }) => (typeof locked === 'boolean' ? ((state.locked = locked), OK) : null),
  '/chaos': ({ level }) => (isLevel(level) ? ((state.chaos = level), OK) : null),
  '/go-crazy': () => {
    send({ type: 'fx', name: 'go_crazy', at_ms: engineMs(), duration_ms: 2000, params: {} })
    send({ type: 'decision', kind: 'wild', reason: 'Go crazy pressed' })
    return OK
  },
  '/queue': ({ track_id, at }) => {
    const found = byId(track_id)
    if (!found || !['next', 'end'].includes(at)) return null
    const item = { track: found.track, source: 'request', votes: 0 }
    queue = at === 'next' ? [item, ...queue] : [...queue, item]
    send(queueEvent())
    return OK
  },
  '/grid': ({ track_id, offset_s, downbeat_index }) =>
    byId(track_id) && Number.isFinite(offset_s) && Number.isInteger(downbeat_index) ? OK : null,
  '/library': ({ path }) => (typeof path === 'string' ? ((state.library = path), libraryInfo()) : null),
  '/playlist/import': ({ url }) =>
    typeof url === 'string'
      ? {
          import: {
            playlist_id: 'mock',
            name: 'Mock playlist',
            imported_at: new Date().toISOString(),
            items: [...report.matched, ...report.fuzzy, ...report.missing].map((m) => m.item)
          },
          report
        }
      : null,
  '/playlist/confirm': ({ position, accept }) => {
    const entry = report.fuzzy.find((m) => m.item.position === position)
    if (!entry || typeof accept !== 'boolean') return null
    const to = accept ? 'matched' : 'missing'
    report = {
      ...report,
      fuzzy: report.fuzzy.filter((m) => m !== entry),
      [to]: [...report[to], accept ? entry : { ...entry, track_id: null }]
    }
    return report
  }
}

function get(url) {
  const [, root, id, leaf] = url.pathname.split('/')
  if (url.pathname === '/state')
    return {
      deck_a: deck('a'),
      deck_b: deck('b'),
      queue,
      chaos: state.chaos,
      locked: state.locked,
      playing: state.playing,
      library_count: songs.length
    }
  if (url.pathname === '/library') return libraryInfo()
  if (url.pathname === '/ratings') return ratingState()
  if (url.pathname === '/favourites') return favourites
  if (url.pathname === '/tracks') {
    const q = (url.searchParams.get('q') ?? '').toLowerCase()
    return songs
      .filter((s) => `${s.track.artist} ${s.track.title}`.toLowerCase().includes(q))
      .map(({ track, palette }) => ({ track, palette }))
  }
  if (root === 'tracks' && byId(id)) return leaf === 'cover' ? covers.get(id) : leaf ? null : detail(byId(id))
  if (url.pathname === '/api/qr') return covers.get(songs[0].track.id)
  return null
}

const server = createServer(async (request, response) => {
  const origin = request.headers.origin
  if (origin) {
    response.setHeader('Access-Control-Allow-Origin', origin)
    response.setHeader('Access-Control-Allow-Headers', 'Authorization, Content-Type')
    response.setHeader('Access-Control-Allow-Methods', 'GET, POST')
  }
  const reply = (status, body) => {
    const binary = Buffer.isBuffer(body)
    response.writeHead(status, { 'Content-Type': binary ? 'image/png' : 'application/json' })
    response.end(binary ? body : JSON.stringify(body))
  }
  if (request.method === 'OPTIONS') return response.writeHead(204).end()
  if (request.headers.authorization !== `Bearer ${args.token}`) return reply(401, { detail: 'bad token' })
  const url = new URL(request.url, 'http://127.0.0.1')
  if (request.method === 'GET') {
    if (/^\/favourites\/[^/]+\/audio$/.test(url.pathname))
      return reply(409, { detail: 'The mock engine has no recorded audio.' })
    const body = get(url)
    return body ? reply(200, body) : reply(404, { detail: 'not found' })
  }
  const route =
    posts[url.pathname] ??
    (url.pathname.startsWith('/favourites/') ? (b) => favouritePost(url.pathname, b) : undefined)
  if (request.method !== 'POST' || !route) return reply(404, { detail: 'not found' })
  let text = ''
  for await (const chunk of request) text += chunk
  let body
  try {
    body = text ? JSON.parse(text) : {}
  } catch {
    return reply(422, { detail: 'body is not JSON' })
  }
  const result = route(body)
  return result ? reply(200, result) : reply(422, { detail: 'bad body' })
})

const wss = new WebSocketServer({ noServer: true })
server.on('upgrade', (request, socket, head) => {
  const url = new URL(request.url, 'http://127.0.0.1')
  if (url.pathname !== '/ws' || url.searchParams.get('token') !== args.token) {
    socket.end('HTTP/1.1 401 Unauthorized\r\n\r\n')
    return
  }
  wss.handleUpgrade(request, socket, head, (ws) => {
    sockets.add(ws)
    ws.on('close', () => sockets.delete(ws))
    ws.on('error', () => ws.terminate())
    const hello = {
      type: 'hello',
      engine_version: 'mock',
      sample_rate: 48000,
      output_latency_ms: LATENCY_MS,
      engine_ms: engineMs()
    }
    for (const event of [hello, clock(), nowPlaying(), nextUp(), queueEvent()]) ws.send(JSON.stringify(event))
  })
})

// Windows timers are coarse, so each tick sends every frame that has come due. That holds a true 60 Hz.
let frame = 0
let lastTransition = null
setInterval(() => {
  const due = Math.floor(engineMs() / FRAME_MS)
  if (due - frame > 30) frame = due - 1
  while (frame < due) {
    frame += 1
    const source = telemetry[frame % telemetry.length]
    const at = Math.floor(frame / telemetry.length) * LOOP_MS + source.engine_ms
    const progress = source.transition?.progress ?? null
    // 0 is deck A only, 1 is deck B only, whichever of them is playing.
    const crossfade = liveDeck === 'a' ? (progress ?? 0) : 1 - (progress ?? 0)
    const event = { ...source, crossfade, engine_ms: at, audible_at_ms: at + LATENCY_MS }
    const phase =
      progress !== null && lastTransition === null
        ? 'start'
        : progress === null && lastTransition !== null
          ? 'end'
          : progress !== null && lastTransition < 0.5 && progress >= 0.5
            ? 'peak'
            : null
    if (phase) {
      const ids = { from_id: song().track.id, to_id: next().track.id }
      send({ type: 'transition', phase, name: 'bass_swap', tier: 'clean', ...ids, bars: 4, starts_at_ms: at })
    }
    lastTransition = progress
    if (state.playing) send(event)
  }
  if (engineMs() - songStart >= SONG_MS) changeSong('Mock: 20 seconds are up')
}, 5)
setInterval(() => send(clock()), 1000)

// The app holds stdin open. When it goes away, so do we.
if (args['exit-with-parent']) {
  const quit = () => process.exit(0)
  process.stdin.on('end', quit).on('error', quit).resume()
}

server.listen(Number(args.port), '127.0.0.1', () => console.log(`READY ${server.address().port}`))
