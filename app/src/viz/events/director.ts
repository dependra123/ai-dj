import type { FxEvent } from '../../shared/contracts'
import { vizBus } from '../bus'
import type { VizContext, VizEffect } from '../effects'
import { clamp } from '../smooth'
import { EFFECTS, type Cue, type FxName, type Scene } from './fx'
import { Moves } from './moves'
import { Props } from './props'
import { Pulses } from './pulses'
import { retain } from './retain'

const REWIND_MS = 250
/** This long without telemetry means the sound stopped, so running effects stop too. */
const SILENT_S = 0.5
const MAX_DURATION_MS = 60_000
const KEEP_MS = 90_000
/** Telemetry quieter than this, with the beat standing still, is a paused engine. */
const PAUSED_RMS = 0.001
const SAMPLE_GAP_MS = 250
/** What the effects together may do to the light, so none can black out or blow out the picture. */
export const LIGHT = { lineGain: [0.35, 2.5], bloom: [0.5, 2], exposure: [0.75, 1.25] } as const

export interface FxStart {
  name: string
  /** How far past its audible time the first frame showing it was, in ms. */
  lateMs: number
}

/**
 * Plays wild move visuals. Nothing here relies on a timer or a second event: every frame the screen is
 * cleared and each cue is drawn again from the engine clock, so whatever stops a cue leaves no trace.
 */
export class Director implements VizEffect {
  readonly starts: FxStart[] = []
  private cues: Cue[] = []
  private slams: { at: number; sent: number }[] = []
  private readonly pulses = new Pulses()
  private readonly scene: Scene
  /** Scratch space for frame(). Of two cues with one name, the newer replaces the older. */
  private readonly playing = new Map<FxName, Cue>()
  private ids = 0
  private readonly props: Props
  private readonly moves: Moves
  private readonly cleanups: (() => void)[]
  private wasPaused = false
  private last: number | null = null
  private silent = 0
  private warmed = false

  constructor(private readonly ctx: VizContext) {
    this.props = new Props(ctx)
    this.moves = new Moves(ctx, this.pulses, (name, lateMs) => this.record(name, lateMs))
    this.scene = {
      ctx,
      props: this.props,
      now: 0,
      paused: false,
      slamSince: (ms) => this.slams.some(({ at }) => at >= ms && at <= this.scene.now),
      mix: (from, to) => this.moves.mix(from, to),
      pulse: (key, at, max) => this.pulses.allow(key, at, max)
    }
    // The canvas is out of reach here, and this event doesn't bubble, so catch it on the way down.
    const restored = () => (this.warmed = false)
    document.addEventListener('webglcontextrestored', restored, true)
    this.cleanups = [
      () => document.removeEventListener('webglcontextrestored', restored, true),
      vizBus.on((event) => {
        if (event.type === 'fx') this.add(event)
        else this.moves.on(event, this.heardMs())
      }),
      ctx.client.store.subscribe((state, before) => {
        // A new connection may be a new engine with its own clock.
        if (state.status !== before.status) this.clear()
      })
    ]
  }

  private heardMs(): number {
    const history = this.ctx.client.history
    return history[history.length - 1]?.engine_ms ?? -Infinity
  }

  private add({ name, at_ms: at, duration_ms: duration, params }: FxEvent): void {
    if (!Number.isFinite(at)) return
    const sent = this.heardMs()
    if (name === 'drop' || name === 'impact') this.slams.push({ at, sent })
    if (!EFFECTS[name]) return
    this.cues.push({
      id: ++this.ids,
      name,
      sent,
      at,
      duration: Number.isFinite(duration) ? Math.min(MAX_DURATION_MS, Math.max(0, duration)) : 0,
      params: params ?? {},
      seen: false,
      released: null,
      cycle: -1,
      wound: 0
    })
    this.cues.sort((a, b) => a.at - b.at)
  }

  private clear(): void {
    this.cues = []
    this.slams = []
    this.moves.clear()
    this.pulses.clear()
    this.last = null
    this.wasPaused = false
    this.silent = 0
  }

  private record(name: string, lateMs: number): void {
    this.starts.push({ name, lateMs })
    if (this.starts.length > 100) this.starts.shift()
  }

  /**
   * A paused engine keeps sending telemetry: silence, and a beat that stands still while its clock runs
   * on. Gives the time of the sample that shows it, or null while the music moves.
   */
  private pausedAt(now: number): number | null {
    const history = this.ctx.client.history
    let i = history.length - 1
    while (i >= 0 && history[i]!.engine_ms > now) i--
    const a = history[i]
    const b = history[i - 1]
    if (!a || !b || now - a.engine_ms >= SAMPLE_GAP_MS || a.engine_ms - b.engine_ms >= SAMPLE_GAP_MS)
      return null
    // In a silent gap before a drop the beat stands still too, but the transition moves on.
    const still =
      a.beat.index === b.beat.index &&
      a.beat.phase === b.beat.phase &&
      a.transition?.progress === b.transition?.progress
    return still && a.rms < PAUSED_RMS && b.rms < PAUSED_RMS ? a.engine_ms : null
  }

  /** Move everything sent before the pause later by the time just spent paused. */
  private hold(ms: number, sample: number): void {
    for (const cue of this.cues) if (cue.sent < sample) cue.at += ms
    for (const slam of this.slams) if (slam.sent < sample) slam.at += ms
    this.moves.hold(ms, sample)
    this.pulses.shift(ms)
  }

  frame(): void {
    const { ctx, props, scene, playing } = this
    const now = ctx.audibleMs
    props.reset()
    if (!this.warmed) {
      this.warmed = true
      props.warm()
    }
    if (now === null) return
    if (this.last !== null && now < this.last - REWIND_MS) this.clear()
    // Back from a hidden window: the trail still holds a picture from before.
    if (this.last === null || now - this.last > REWIND_MS) props.trail.fresh = true
    const paused = this.pausedAt(now)
    if (paused !== null && this.last !== null) {
      const since = Math.max(0, now - this.last)
      // Back from a hidden window to a new pause: the music played on for most of that time.
      if (this.wasPaused || since <= SAMPLE_GAP_MS) this.hold(since, paused)
    }
    this.wasPaused = paused !== null
    this.last = now

    this.silent = ctx.frame.live ? 0 : this.silent + ctx.dt
    if (this.silent > SILENT_S) {
      retain(this.cues, (cue) => cue.at > now)
      this.moves.stop(now)
    }

    scene.now = now
    scene.paused = paused !== null
    this.moves.draw(props, now)

    playing.clear()
    for (const cue of this.cues) if (cue.at <= now && now - cue.at < KEEP_MS) playing.set(cue.name, cue)
    // Replaced cues go, and so do old ones, which under reduced motion nothing else would remove.
    retain(this.cues, (cue) => cue.at > now || playing.get(cue.name) === cue)
    for (const cue of playing.values()) {
      // Reduced motion keeps only colour changes, which the moves above handle.
      if (ctx.reducedMotion) continue
      if (!EFFECTS[cue.name]!(scene, cue, now - cue.at)) this.cues.splice(this.cues.indexOf(cue), 1)
      else if (!cue.seen) {
        cue.seen = true
        this.record(cue.name, now - cue.at)
      }
    }
    retain(this.slams, (slam) => now - slam.at < 10_000)
    this.pulses.prune(now)
    // A trail that was off last frame starts clean next time.
    if (!props.trail.enabled) props.trail.fresh = true
    this.limitLight(paused !== null)
  }

  private limitLight(paused: boolean): void {
    const { mod } = this.ctx
    mod.lineGain = clamp(mod.lineGain, ...LIGHT.lineGain)
    mod.bloom = clamp(mod.bloom, ...LIGHT.bloom)
    mod.exposure = clamp(mod.exposure, ...LIGHT.exposure)
    if (!paused) return
    // Held effects keep their shape, but nothing spins on or stays lit white.
    mod.spin = mod.flash = 0
    mod.time = clamp(mod.time)
  }

  dispose(): void {
    this.cleanups.forEach((stop) => stop())
    this.clear()
    this.props.dispose()
  }
}
