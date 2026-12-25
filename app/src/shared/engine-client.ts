import { createStore, type StoreApi } from 'zustand/vanilla'
import type {
  AppState,
  ClockEvent,
  DecisionEvent,
  EngineEvent,
  ErrorEvent,
  GridBody,
  HelloEvent,
  LibraryInfo,
  LyricWordEvent,
  MatchReport,
  NextUpEvent,
  NowPlayingEvent,
  Ok,
  PlaylistConfirmBody,
  PlaylistImportResult,
  QueueBody,
  QueueItem,
  TelemetryEvent,
  TrackDetail,
  TrackListing
} from './contracts'

export type EventOf<T extends EngineEvent['type']> = Extract<EngineEvent, { type: T }>
type Listener<T extends EngineEvent['type']> = (event: EventOf<T>) => void
type LyricsListener = (words: readonly LyricWordEvent[]) => void

/** Everything except telemetry, which changes too often for React. */
export interface EngineStore {
  status: 'connecting' | 'online' | 'offline'
  hello: HelloEvent | null
  clock: ClockEvent | null
  nowPlaying: NowPlayingEvent | null
  nextUp: NextUpEvent | null
  queue: QueueItem[]
  decisions: DecisionEvent[]
  lastError: ErrorEvent | null
}

const HISTORY = 64
const DECISIONS = 200
const CLOCK_SAMPLES = 30
const RETRY_MIN_MS = 250
const RETRY_MAX_MS = 5000
/** How long a word that has ended stays in the list, so a renderer can fade it out. */
const LYRIC_TAIL_MS = 2000

export class EngineError extends Error {
  constructor(
    readonly status: number,
    message: string
  ) {
    super(message)
    this.name = 'EngineError'
  }
}

/**
 * Typed REST and WebSocket client. Read `telemetry.current` inside requestAnimationFrame; subscribe to
 * `store` for everything that renders in React.
 */
export class EngineClient {
  /** The newest telemetry event. A ref on purpose: it never triggers a render. */
  readonly telemetry: { current: TelemetryEvent | null } = { current: null }
  /** Recent telemetry, oldest first, for interpolating between samples. */
  readonly history: TelemetryEvent[] = []
  readonly store: StoreApi<EngineStore> = createStore<EngineStore>(() => ({
    status: 'connecting',
    hello: null,
    clock: null,
    nowPlaying: null,
    nextUp: null,
    queue: [],
    decisions: [],
    lastError: null
  }))

  private readonly base: string
  private readonly listeners = new Map<string, Set<(event: EngineEvent) => void>>()
  private words: readonly LyricWordEvent[] = []
  private readonly lyricListeners = new Set<LyricsListener>()
  private socket: WebSocket | null = null
  private retryMs = RETRY_MIN_MS
  private retryTimer: ReturnType<typeof setTimeout> | undefined
  private closed = true
  private offsets: number[] = []
  private latencyMs = 0

  constructor(
    port: number,
    private readonly token: string
  ) {
    this.base = `127.0.0.1:${port}`
  }

  connect(): void {
    this.closed = false
    this.open()
  }

  close(): void {
    this.closed = true
    clearTimeout(this.retryTimer)
    this.socket?.close()
    this.socket = null
    this.setWords([])
  }

  /**
   * The words sung now and soon, by start_ms: compare with audibleMs(). Called at once and on every change
   * with the whole list, so a listener only has to keep the latest one.
   */
  onLyrics(listener: LyricsListener): () => void {
    this.lyricListeners.add(listener)
    listener(this.words)
    return () => this.lyricListeners.delete(listener)
  }

  on<T extends EngineEvent['type']>(type: T, listener: Listener<T>): () => void {
    const set = this.listeners.get(type) ?? new Set()
    this.listeners.set(type, set)
    set.add(listener as (event: EngineEvent) => void)
    return () => set.delete(listener as (event: EngineEvent) => void)
  }

  /** Engine clock time at a performance.now() moment, or null before the first clock event. */
  engineMs(at = performance.now()): number | null {
    // Network delay only ever makes an offset too small, so the largest recent one is the best.
    return this.offsets.length ? at + Math.max(...this.offsets) : null
  }

  /** The engine time you are hearing right now. */
  audibleMs(at = performance.now()): number | null {
    const now = this.engineMs(at)
    return now === null ? null : now - this.latencyMs
  }

  /** performance.now() time at which something stamped with engine time becomes audible. */
  toPerformanceTime(engineMs: number): number | null {
    return this.offsets.length ? engineMs - Math.max(...this.offsets) + this.latencyMs : null
  }

  state = () => this.get<AppState>('/state')
  tracks = (q = '') => this.get<TrackListing[]>(`/tracks?q=${encodeURIComponent(q)}`)
  track = (id: string) => this.get<TrackDetail>(`/tracks/${id}`)
  library = () => this.get<LibraryInfo>('/library')
  setLibrary = (path: string) => this.post<LibraryInfo>('/library', { path })
  play = () => this.post<Ok>('/play')
  pause = () => this.post<Ok>('/pause')
  skip = () => this.post<Ok>('/skip')
  goCrazy = () => this.post<Ok>('/go-crazy')
  lock = (locked: boolean) => this.post<Ok>('/lock', { locked })
  setChaos = (level: number) => this.post<Ok>('/chaos', { level })
  queue = (body: QueueBody) => this.post<Ok>('/queue', body)
  grid = (body: GridBody) => this.post<Ok>('/grid', body)
  importPlaylist = (url: string) => this.post<PlaylistImportResult>('/playlist/import', { url })
  confirmMatch = (body: PlaylistConfirmBody) => this.post<MatchReport>('/playlist/confirm', body)

  /** An object URL for a cover or QR path. <img> can't send the token. Revoke it when done. */
  async imageUrl(path: string): Promise<string> {
    const response = await this.request('GET', path)
    return URL.createObjectURL(await response.blob())
  }

  private async get<T>(path: string): Promise<T> {
    return (await (await this.request('GET', path)).json()) as T
  }

  private async post<T>(path: string, body?: unknown): Promise<T> {
    return (await (await this.request('POST', path, body)).json()) as T
  }

  private async request(method: string, path: string, body?: unknown): Promise<Response> {
    const headers: Record<string, string> = { Authorization: `Bearer ${this.token}` }
    if (body !== undefined) headers['Content-Type'] = 'application/json'
    const response = await fetch(`http://${this.base}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body)
    })
    if (!response.ok) throw new EngineError(response.status, `${method} ${path}: ${await response.text()}`)
    return response
  }

  private open(): void {
    this.store.setState({ status: 'connecting' })
    const socket = new WebSocket(`ws://${this.base}/ws?token=${encodeURIComponent(this.token)}`)
    this.socket = socket
    socket.onopen = () => {
      this.retryMs = RETRY_MIN_MS
      this.offsets = []
      this.store.setState({ status: 'online' })
    }
    socket.onmessage = (message) => this.receive(JSON.parse(String(message.data)) as EngineEvent)
    socket.onclose = () => {
      if (this.socket !== socket) return
      this.socket = null
      this.telemetry.current = null
      this.history.length = 0
      this.setWords([]) // the engine sends what still counts to a new connection
      if (this.closed) return
      this.store.setState({ status: 'offline' })
      this.retryTimer = setTimeout(() => this.open(), this.retryMs)
      this.retryMs = Math.min(this.retryMs * 2, RETRY_MAX_MS)
    }
  }

  private receive(event: EngineEvent): void {
    switch (event.type) {
      case 'telemetry':
        this.telemetry.current = event
        this.history.push(event)
        if (this.history.length > HISTORY) this.history.shift()
        break
      case 'hello':
        this.syncClock(event)
        this.store.setState({ hello: event })
        break
      case 'clock':
        this.syncClock(event)
        this.store.setState({ clock: event })
        break
      case 'now_playing':
        this.store.setState({ nowPlaying: event })
        break
      case 'next_up':
        this.store.setState({ nextUp: event })
        break
      case 'queue':
        this.store.setState({ queue: event.items })
        break
      case 'decision':
        this.store.setState((s) => ({ decisions: [...s.decisions, event].slice(-DECISIONS) }))
        break
      case 'error':
        this.store.setState({ lastError: event })
        break
      case 'lyric_word':
        this.addWord(event)
        break
      case 'lyric_reset':
        this.setWords([])
        break
    }
    this.listeners.get(event.type)?.forEach((listener) => listener(event))
  }

  private addWord(word: LyricWordEvent): void {
    const over = (this.audibleMs() ?? 0) - LYRIC_TAIL_MS
    const kept = this.words.filter(
      (w) =>
        w.end_ms > over &&
        !(w.track_id === word.track_id && w.line_id === word.line_id && w.start_ms === word.start_ms)
    )
    this.setWords([...kept, word].sort((a, b) => a.start_ms - b.start_ms))
  }

  private setWords(words: readonly LyricWordEvent[]): void {
    if (!words.length && !this.words.length) return
    this.words = words
    this.lyricListeners.forEach((listener) => listener(words))
  }

  private syncClock(event: HelloEvent | ClockEvent): void {
    this.latencyMs = event.output_latency_ms
    this.offsets.push(event.engine_ms - performance.now())
    if (this.offsets.length > CLOCK_SAMPLES) this.offsets.shift()
  }
}

let shared: EngineClient | null = null

/** The app-wide client, connected on first use. */
export function engineClient(): EngineClient {
  if (!shared) {
    shared = new EngineClient(window.dj.port, window.dj.token)
    shared.connect()
  }
  return shared
}
