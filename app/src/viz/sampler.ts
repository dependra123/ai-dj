import type { TelemetryEvent, TransitionProgress } from '../shared/contracts'
import { clamp, lerp } from './smooth'

const STALE_MS = 250
const BEATS_PER_BAR = 4
const level = (value: number) => (Number.isFinite(value) ? clamp(value) : 0)
const validStamp = (ms: number) => Number.isFinite(ms) && ms >= 0
const ONSET_THRESHOLD = 0.35
const ONSET_GAP_MS = 90
const LEVELS = ['bass', 'mid', 'high', 'rms', 'energy', 'crossfade'] as const

export interface Frame {
  /** False when no telemetry covers this moment: paused, disconnected or not started. */
  live: boolean
  bass: number
  mid: number
  high: number
  rms: number
  energy: number
  crossfade: number
  bands: Float32Array
  bpm: number
  /** Beat number and position in it at the moment being drawn. */
  beatIndex: number
  beatPhase: number
  barPhase: number
  /** True on the one frame where a new beat starts. */
  beat: boolean
  downbeat: boolean
  /** This downbeat starts a phrase. */
  phrase: boolean
  /** Beats elapsed since the last frame. */
  beatDelta: number
  /** Strength of an onset that landed since the last frame, else 0. */
  onset: number
  transition: TransitionProgress | null
  transitionProgress: number
}

/** Reads telemetry at the moment being heard, between the two samples around it. */
export class TelemetrySampler {
  readonly frame: Frame = {
    live: false,
    bass: 0,
    mid: 0,
    high: 0,
    rms: 0,
    energy: 0,
    crossfade: 0,
    bands: new Float32Array(16),
    bpm: 90,
    beatIndex: -1,
    beatPhase: 0,
    barPhase: 0,
    beat: false,
    downbeat: false,
    phrase: false,
    beatDelta: 0,
    onset: 0,
    transition: null,
    transitionProgress: 0
  }
  private lastMs = -Infinity
  private lastOnsetMs = -Infinity
  private lastOnset = 0
  private wasLive = false
  private phraseIndex = NaN // the last beat known to start a phrase

  reset(): void {
    this.lastMs = this.lastOnsetMs = -Infinity
    this.lastOnset = 0
    this.wasLive = false
    this.frame.beatIndex = -1
    this.phraseIndex = NaN
  }

  at(history: readonly TelemetryEvent[], ms: number | null, dt: number): Frame {
    const f = this.frame
    f.beat = f.downbeat = f.phrase = false
    f.onset = 0
    // Only interpolate between adjacent valid samples in this clock epoch.
    let i = history.length - 1
    if (ms === null || !validStamp(ms)) i = -1
    while (i >= 0 && (!validStamp(history[i]!.engine_ms) || history[i]!.engine_ms > ms!)) i--
    const a = history[i]
    if (!a || ms === null || ms - a.engine_ms >= STALE_MS) {
      this.reset()
      f.live = false
      f.bass = f.mid = f.high = f.rms = f.energy = f.crossfade = f.transitionProgress = 0
      f.bands.fill(0)
      f.transition = null
      f.beatDelta = (dt * f.bpm) / 60
      return f
    }

    if (ms < this.lastMs - STALE_MS || ms - this.lastMs >= STALE_MS) this.reset()
    f.live = true
    const next = history[i + 1]
    const b = next && next.engine_ms > a.engine_ms && next.engine_ms - a.engine_ms < STALE_MS ? next : a
    const t = b === a ? 0 : clamp((ms - a.engine_ms) / (b.engine_ms - a.engine_ms))
    for (const key of LEVELS) f[key] = lerp(level(a[key]), level(b[key]), t)
    for (let n = 0; n < f.bands.length; n++) f.bands[n] = lerp(level(a.bands[n]!), level(b.bands[n]!), t)
    f.bpm = Number.isFinite(a.bpm) && a.bpm > 0 && a.bpm <= 1000 ? a.bpm : 90
    f.transition = a.transition
    f.transitionProgress = a.transition
      ? lerp(level(a.transition.progress), level((b.transition ?? a.transition).progress), t)
      : 0
    this.readBeat(a, ms, dt)
    this.readOnset(history, i, ms)
    this.lastMs = ms
    this.wasLive = true
    return f
  }

  /** The grid is exact, so beats run from the sample's phase and tempo, not from its arrival. */
  private readBeat(a: TelemetryEvent, ms: number, dt: number): void {
    const f = this.frame
    const ahead = Math.max(0, ((ms - a.engine_ms) * f.bpm) / 60_000)
    const position = level(a.beat.phase) + ahead
    const steps = Math.floor(position)
    const index = (Number.isSafeInteger(a.beat.index) && a.beat.index >= 0 ? a.beat.index : 0) + steps
    const beatInBar = Math.floor(level(a.beat.bar_phase) * BEATS_PER_BAR + 1e-3) + steps
    const phase = position - steps
    // A late sample can put us back a hair before the beat we already drew.
    const wentBack = index === f.beatIndex - 1 && phase > 0.5
    if (a.beat.is_phrase) this.phraseIndex = index - steps
    if (index !== f.beatIndex && !wentBack) {
      f.beat = this.wasLive
      f.downbeat = f.beat && (steps ? beatInBar % BEATS_PER_BAR === 0 : a.beat.is_downbeat)
      // Between samples, count on from the last phrase the engine marked.
      f.phrase = f.downbeat && (steps ? (index - this.phraseIndex) % 32 === 0 : a.beat.is_phrase)
      f.beatIndex = index
    }
    f.beatDelta = (dt * f.bpm) / 60
    f.beatPhase = wentBack ? 0 : phase
    f.barPhase = ((beatInBar % BEATS_PER_BAR) + phase) / BEATS_PER_BAR
  }

  /** Scans every sample since the last frame, so a slow frame can't miss a hit. */
  private readOnset(history: readonly TelemetryEvent[], end: number, ms: number): void {
    // Starting or resuming must not replay a buffered second of old hits.
    const since = this.wasLive ? this.lastMs : history[end]!.engine_ms - 1
    for (let i = this.wasLive ? 0 : end; i <= end; i++) {
      const sample = history[i]!
      const { engine_ms } = sample
      if (!validStamp(engine_ms) || engine_ms <= since || engine_ms > ms) continue
      const onset = level(sample.onset)
      const rising = onset > this.lastOnset
      this.lastOnset = onset
      if (!rising || onset < ONSET_THRESHOLD || engine_ms - this.lastOnsetMs < ONSET_GAP_MS) continue
      this.lastOnsetMs = engine_ms
      this.frame.onset = Math.max(this.frame.onset, onset)
    }
  }
}
