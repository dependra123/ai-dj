import type { Pass } from 'postprocessing'
import type { Scene } from 'three'
import type { EngineClient } from '../shared/engine-client'
import type { LookDirector } from './look'
import type { Orb } from './orb'
import type { Particles } from './particles'
import type { Frame } from './sampler'

/** Neutral values. They come back at the start of every frame, so an effect that stops just lets go. */
const NEUTRAL = {
  /** Speed of all motion that isn't the beat: 0 freezes the orb. */
  time: 1,
  /** Extra rotation in radians per second. */
  spin: 0,
  /** Added to the radius. */
  size: 0,
  punch: 0,
  /** Multipliers. */
  amp: 1,
  lineWidth: 1,
  lineGain: 1,
  fillGain: 1,
  particles: 1,
  bloom: 1,
  exposure: 1,
  /** 0..1 toward white-hot. */
  flash: 0
}
export type Modifiers = typeof NEUTRAL

export const neutral = (): Modifiers => ({ ...NEUTRAL })
export const relax = (mod: Modifiers): Modifiers => Object.assign(mod, NEUTRAL)

/** What an effect can reach. `audibleMs` and `at()` use engine time, like every event stamp. */
export interface VizContext {
  readonly client: EngineClient
  readonly scene: Scene
  /** Also `orb.shell()` for ghosts, and the uWipe / uDissolve uniforms. */
  readonly orb: Orb
  readonly particles: Particles
  readonly look: LookDirector
  readonly frame: Frame
  readonly mod: Modifiers
  readonly dt: number
  /** The engine time of the sound playing when this frame reaches the screen, or null before sync. */
  readonly audibleMs: number | null
  readonly reducedMotion: boolean
  /**
   * Run on the frame where `engineMs` becomes audible, or the next frame if that has passed. Waits while
   * the clock is unknown. A disconnect, clock restart or hidden window drops what it missed, so an effect
   * must not rely on a second task to end it.
   */
  at(engineMs: number, run: () => void): () => void
  /** Insert a post pass before bloom and tone mapping. Returns its remover, which disposes it. */
  addPass(pass: Pass): () => void
}

export interface VizEffect {
  /** Every frame, before uniforms are written. Change `ctx.mod` here. */
  frame?(ctx: VizContext): void
  dispose?(): void
}
export type VizEffectFactory = (ctx: VizContext) => VizEffect

const factories = new Set<VizEffectFactory>()

/** Register from app/src/viz/events/index.ts. Each mounted visualizer builds its own instance. */
export function registerVizEffect(factory: VizEffectFactory): () => void {
  factories.add(factory)
  return () => factories.delete(factory)
}

export const mountEffects = (ctx: VizContext): VizEffect[] => [...factories].map((build) => build(ctx))
