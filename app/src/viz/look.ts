import type { Palette, Vibe } from '../shared/contracts'
import { DEFAULT_PALETTE, paletteToLab, ROLES, type Lab, type PaletteLab } from './color'
import { clamp, lerp, smoothstep } from './smooth'

export const VIBE_KEYS = ['brightness', 'saturation', 'warmth', 'contrast', 'texture'] as const

/** Everything a track changes about the picture. */
export interface Look {
  trackId: string | null
  lab: PaletteLab
  vibe: Vibe
  cover: string | null
}

/** Tuned so the no-cover look matches docs/visualizer-reference.png. */
export const DEFAULT_VIBE: Vibe = {
  brightness: 0.5,
  saturation: 0.5,
  warmth: 0.1,
  contrast: 0.35,
  texture: 0.75
}

export const defaultLook = (): Look => ({
  trackId: null,
  lab: DEFAULT_PALETTE,
  vibe: DEFAULT_VIBE,
  cover: null
})

export const makeLook = (
  trackId: string,
  palette: Palette | null,
  vibe: Vibe | null,
  cover: string | null
): Look => ({ trackId, lab: paletteToLab(palette), vibe: vibe ?? DEFAULT_VIBE, cover })

const copy = (look: Look): Look => ({
  ...look,
  lab: Object.fromEntries(ROLES.map((role) => [role, [...look.lab[role]]])) as unknown as PaletteLab,
  vibe: { ...look.vibe }
})

/** Moves are cuts when the audio cuts: the picture snaps with them instead of gliding. */
export const isHardCut = (transition: string) => /^(drop|tempo_jump|backspin|vinyl_brake)/.test(transition)

/** The part of a transition the picture blends over. */
export const BLEND_FROM = 0.35
const BLEND_TO = 0.65

/** Blends the current look toward the next one in OKLab. */
export class LookDirector {
  /** The look on screen now. */
  readonly live: Look
  from: Look
  to: Look
  /** Blend position between `from` and `to`. */
  t = 1
  private elapsed = 0
  private duration = 0

  constructor(start = defaultLook()) {
    this.live = copy(start)
    this.from = start
    this.to = start
  }

  /** Blend over a fixed time, for changes with no transition to follow. */
  glide(to: Look, seconds: number): void {
    this.begin(to)
    this.duration = seconds
    this.elapsed = 0
  }

  /** Aim at the next look and let `follow` drive the blend. */
  begin(to: Look): void {
    this.from = copy(this.live)
    this.to = to
    this.t = 0
    this.duration = 0
  }

  /** Replace the target's details without restarting the blend. */
  retarget(to: Look): void {
    this.to = to
  }

  /** Never backwards, so a glide that got there first isn't undone. */
  follow(progress: number): void {
    this.t = Math.max(this.t, smoothstep(BLEND_FROM, BLEND_TO, progress))
  }

  /** A timed blend is still running. */
  get gliding(): boolean {
    return this.duration > 0
  }

  snap(): void {
    this.t = 1
    this.duration = 0
  }

  update(dt: number): Look {
    if (this.duration) {
      this.elapsed += dt
      this.t = smoothstep(0, 1, clamp(this.elapsed / this.duration))
      if (this.t === 1) this.duration = 0
    }
    const { live, from, to, t } = this
    for (const role of ROLES) {
      const a = from.lab[role]
      const b = to.lab[role]
      const out: Lab = live.lab[role]
      for (let i = 0; i < 3; i++) out[i] = lerp(a[i]!, b[i]!, t)
    }
    for (const key of VIBE_KEYS) live.vibe[key] = lerp(from.vibe[key], to.vibe[key], t)
    live.trackId = t < 0.5 ? from.trackId : to.trackId
    live.cover = t < 0.5 ? from.cover : to.cover
    return live
  }
}
