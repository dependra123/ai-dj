import type { FxEvent } from '../../shared/contracts'
import type { VizContext } from '../effects'
import { clamp, lerp, smoothstep } from '../smooth'
import type { Props } from './props'
import { REPEATS_PER_S } from './pulses'

export type FxName = FxEvent['name']

export interface Cue {
  id: number
  name: FxName
  /** Engine time the sound starts, and how long it says it lasts. */
  at: number
  duration: number
  params: FxEvent['params']
  /** Engine time of the newest telemetry when the event arrived. */
  sent: number
  /** Set once it has been on screen. */
  seen: boolean
  /** Engine time of the slam or reform that ends a brake or an AI bridge. */
  released: number | null
  /** Stutter: the repeat now playing, and the motion time to wind back at the next one. */
  cycle: number
  wound: number
}

export interface Scene {
  ctx: VizContext
  props: Props
  /** Engine time being drawn. */
  now: number
  /** The music is paused, so the cue clocks are standing still. */
  paused: boolean
  /** A drop or impact has been heard since this time. */
  slamSince(ms: number): boolean
  /** The transition under way somewhere between these engine times, if any. */
  mix(from: number, to: number): { peak: number | null } | null
  /** May this brightness pulse show? Ask once it has started. */
  pulse(key: string, at: number, max?: number): boolean
}

/** A slam or reform this long overdue was missed, and is dropped. */
const LATE_MS = 300
const decay = (ms: number, tau: number) => Math.exp(-ms / tau)
const beatMs = (ctx: VizContext) => 60_000 / clamp(ctx.frame.bpm || 90, 40, 220)
const barMs = (ctx: VizContext) => 4 * beatMs(ctx)
const param = (cue: Cue, key: string, fallback: number, min: number, max: number) => {
  const value = cue.params[key]
  return typeof value === 'number' && Number.isFinite(value) ? clamp(value, min, max) : fallback
}
/** Length to use when an event carries none. */
const length = (cue: Cue, fallback: number) => (cue.duration > 0 ? cue.duration : fallback)

/** Draws one cue at `t` ms after its start. False once it is over. */
type Effect = (scene: Scene, cue: Cue, t: number) => boolean

const backspin: Effect = ({ ctx, props, pulse }, cue, t) => {
  const { mod, look } = ctx
  const dur = length(cue, beatMs(ctx))
  if (t < dur) {
    // The record is thrown back, then loses speed like the pitch does.
    const env = smoothstep(0, 0.08, t / dur) * (1 - 0.75 * (t / dur) ** 2)
    mod.spin -= 16 * env
    mod.time *= 1 - 3 * env
    mod.lineGain *= 1 + 0.3 * env
    props.trail.enabled = true
    props.trail.damp = decay(ctx.dt * 1000, 90) * clamp(env * 1.4)
    return true
  }
  // On the 1: the new palette arrives at once, with a white flick.
  if (cue.released === null) {
    cue.released = t
    if (look.t < 1) {
      look.snap()
      look.update(0)
    }
  }
  if (pulse(`${cue.id}:snap`, cue.at + dur)) mod.flash = Math.max(mod.flash, decay(t - dur, 40))
  return t - dur < 160
}

const brake: Effect = ({ ctx, props, now, slamSince, mix, pulse }, cue, t) => {
  const { mod, frame } = ctx
  const dur = length(cue, beatMs(ctx))
  if (cue.released === null) {
    // Missed altogether, in a hidden window say. Too late to slam.
    if (t > dur + barMs(ctx) + LATE_MS) return false
    // Slam: a drop or impact, or the peak of the transition this brake belongs to. Outside a transition,
    // sound still there once the record has stopped. Failing all that it holds a bar.
    const heard = cue.at + dur / 2
    const mixing = mix(heard, cue.at + dur)
    const peak = mixing?.peak ?? null
    if (slamSince(heard)) cue.released = t
    else if (peak !== null && now >= peak) cue.released = peak - cue.at
    else if (t >= dur + barMs(ctx) || (!mixing && t >= dur && frame.rms > 0.05)) cue.released = t
  }
  if (cue.released === null) {
    const stopped = clamp(t / dur)
    mod.time *= (1 - stopped) ** 1.5
    mod.lineGain *= 1 - 0.65 * stopped
    mod.fillGain *= 1 - 0.6 * stopped
    mod.particles *= 1 - 0.7 * stopped
    mod.bloom *= 1 - 0.5 * stopped
    mod.exposure *= 1 - 0.25 * stopped
    return true
  }
  const since = t - cue.released
  if (since >= 350) return false
  if (pulse(`${cue.id}:slam`, cue.at + cue.released)) mod.flash = Math.max(mod.flash, 0.7 * decay(since, 60))
  mod.punch += 0.09 * decay(since, 90)
  props.throwPoints(clamp(since / 350), 0.9 * (1 - clamp(since / 350)))
  return true
}

const stutter: Effect = ({ ctx, paused, pulse }, cue, t) => {
  if (t >= length(cue, barMs(ctx) / 4)) return false
  const { mod, dt } = ctx
  const roll = beatMs(ctx) * param(cue, 'beats', 0.5, 0.0625, 4)
  const cycle = Math.floor(t / roll)
  if (cycle > cue.cycle && cue.cycle >= 0 && dt > 0) {
    // Wind the motion back to where this slice began, so it plays again.
    mod.time = -cue.wound / dt
    cue.wound = 0
  } else if (!paused) cue.wound += dt
  cue.cycle = cycle
  // A strobe of the outline only. Rolls run past 3 Hz, so not every repeat lights up.
  const lit = pulse(`${cue.id}:${cycle}`, cue.at + cycle * roll, REPEATS_PER_S)
  const strobe = lit ? decay(t - cycle * roll, 45) : 0
  mod.lineGain *= 1 + 0.9 * strobe
  mod.lineWidth *= 1 + 0.35 * strobe
  return true
}

const echo: Effect = ({ ctx, props, pulse }, cue, t) => {
  const delay = beatMs(ctx) * param(cue, 'beats', 0.5, 0.125, 4)
  const dur = length(cue, barMs(ctx))
  const taps = Math.max(1, Math.ceil(dur / delay - 1e-6))
  const tap = Math.floor(t / delay)
  if (tap >= taps) return false
  // Fast taps would flicker, so some stay dark.
  if (!pulse(`${cue.id}:${tap}`, cue.at + tap * delay, REPEATS_PER_S)) return true
  const age = t / delay - tap
  // Each repeat is quieter, but stays visible through the tail.
  const level = Math.max(0.2, param(cue, 'feedback', 0.6, 0, 1) ** tap) * (1 - age) ** 0.7
  const reach = 1 - (1 - age) ** 2
  props.ghosts.forEach((ghost, i) => {
    props.place(ghost, 1.04 + (0.16 + 0.24 * i) * (0.2 + 0.8 * reach))
    ghost.uniforms.uGain.value = (1.2 * level) / (1 + i * 0.5)
  })
  return true
}

const riser: Effect = ({ ctx, props, pulse }, cue, t) => {
  const { mod } = ctx
  const dur = length(cue, barMs(ctx) * 2)
  if (t < dur) {
    const build = (t / dur) ** 1.6
    mod.size -= 0.2 * build
    mod.amp *= 1 - 0.7 * build
    mod.lineWidth *= 1 - 0.5 * build
    mod.lineGain *= 1 + 1.3 * build
    mod.bloom *= 1 + 0.8 * build
    mod.time *= 1 + 2 * build
    return true
  }
  const since = t - dur
  if (since >= 600) return false
  const out = clamp(since / 600)
  mod.size += 0.14 * decay(since, 130)
  mod.punch += 0.06 * decay(since, 90)
  if (pulse(`${cue.id}:hit`, cue.at + dur)) mod.flash = Math.max(mod.flash, 0.8 * decay(since, 70))
  props.throwPoints(1 - (1 - out) ** 2, 1.4 * (1 - out))
  return true
}

const impact: Effect = ({ ctx, props, pulse }, cue, t) => {
  if (t >= 500) return false
  ctx.mod.punch += 0.14 * decay(t, 90)
  if (!pulse(`${cue.id}:hit`, cue.at)) return true
  ctx.mod.flash = Math.max(ctx.mod.flash, 0.12 * decay(t, 50))
  props.place(props.rim, 1.02 + 0.05 * (t / 500))
  props.rim.uniforms.uGain.value = 0.9 * decay(t, 130) * (1 - t / 500)
  return true
}

const tag: Effect = ({ ctx, props, pulse }, cue, t) => {
  const dur = clamp(length(cue, 600), 300, 700)
  if (t >= dur) return false
  const at = t / dur
  const { uAt, uGain } = props.ring.material.uniforms
  props.ring.visible = true
  props.ring.scale.setScalar(1.14)
  uAt!.value = 0.03 + at * 0.75
  uGain!.value = pulse(`${cue.id}:ring`, cue.at) ? 2.2 * (1 - at) : 0
  ctx.mod.punch += 0.04 * decay(t, 80)
  return true
}

const aiBridge: Effect = ({ ctx, props, pulse }, cue, t) => {
  const { mod, frame, orb, particles } = ctx
  const dur = length(cue, barMs(ctx) * 4)
  const melt = Math.min(dur * 0.3, barMs(ctx))
  if (cue.released === null && t > dur + barMs(ctx) + LATE_MS) return false
  // Reform on the first downbeat at or after the end. A bar without one is enough waiting.
  const onBar = frame.barPhase < 0.08
  if (cue.released === null && t >= dur && (onBar || frame.downbeat || t >= dur + barMs(ctx)))
    cue.released = t
  const since = cue.released === null ? -1 : t - cue.released
  if (since >= 160) return false
  const gone = since < 0 ? smoothstep(0, melt, t) : 1 - smoothstep(0, 160, since)
  orb.uniforms.uDissolve.value = 0.97 * gone
  props.throwPoints(gone * (0.55 + 0.15 * Math.sin(t / 700)), 1.1 * gone)
  particles.points.scale.setScalar(1 - 0.25 * gone)
  mod.particles *= 1 + 0.8 * gone
  if (since >= 0) {
    mod.punch += 0.07 * decay(since, 80)
    if (pulse(`${cue.id}:reform`, cue.at + cue.released!))
      mod.flash = Math.max(mod.flash, 0.5 * decay(since, 60))
  }
  return true
}

const goCrazy: Effect = ({ ctx, props }, cue, t) => {
  const bar = barMs(ctx)
  if (t >= bar) return false
  const { frame, orb } = ctx
  const eighth = Math.floor(t / (beatMs(ctx) / 2))
  // Full strength on each eighth note, easing between, so it kicks with the beat.
  const kick = lerp(0.5, 1, decay(t % (beatMs(ctx) / 2), 90))
  props.glitch.enabled = true
  props.glitch.uniforms.uAmount.value = kick * (1 - smoothstep(0.85, 1, t / bar))
  props.glitch.uniforms.uSeed.value = (eighth % 97) + (cue.at % 13)
  // The stage adds one ripple per onset; these double it.
  if (frame.onset) orb.ripple(0.09 * frame.onset)
  if (frame.beat) orb.ripple(0.09)
  return true
}

/** `drop` and `filter` belong to the stage, and an unknown name draws nothing. */
export const EFFECTS: Partial<Record<FxName, Effect>> = {
  backspin,
  brake,
  stutter,
  echo,
  riser,
  impact,
  tag,
  ai_bridge: aiBridge,
  go_crazy: goCrazy
}
