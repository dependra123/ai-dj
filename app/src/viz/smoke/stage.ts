import { lyricFeed } from './live'
import { Sample, lyricAt } from './fixture'
import type { EngineClient } from '../../shared/engine-client'
import { vizBus } from '../bus'
import type { Palette } from '../../shared/contracts'
import { DEFAULT_PALETTE, paletteToLab, type PaletteLab } from '../color'
import { mockScript, SCRIPT } from '../events/script'
import type { VizOptions } from '../options'
import { TelemetrySampler } from '../sampler'
import { config as c } from './config'
import { Cues } from './cues'
import { Fluid } from './fluid'

export function reducedStep(u: ReturnType<Cues['update']>['u'], time: number, dt: number) {
  u.accentAge = 1
  u.kick = u.burst = u.hit = u.flash = u.offset = u.white = u.impact = 0
  u.ring = u.echo = u.tag = 3
  return Math.min(dt, Math.max(0, 0.6 - time))
}

declare global {
  interface Window {
    __smoke?: SmokeStage
  }
}
const scenes: Record<string, number> = {
  partial: 0.6,
  verse: 2,
  hook: 5.5,
  hero: 20.5,
  long: 29,
  stack: 38.4
}
export class Sweep {
  a = DEFAULT_PALETTE
  b = DEFAULT_PALETTE
  progress = 0
  reverse = false
  private id = ''
  private target = ''
  private since = -Infinity
  private armed = false
  private initial = 0
  update(
    id: string,
    deckB: boolean,
    current: PaletteLab,
    next: PaletteLab | null,
    nextId: string,
    fader: number | null,
    snap: boolean,
    wall: number
  ) {
    const cross = fader === null ? null : deckB ? 1 - fader : fader
    const changed = this.id !== id
    if (changed || !id) this.armed = false
    if (id && cross !== null && cross <= 0.02 + Number.EPSILON) this.armed = true
    if (!this.id || !id) {
      this.since = -Infinity
      this.target = ''
      this.progress = 0
    } else if (changed && this.target === id) {
      this.b = current
    } else if (changed || (!this.target && snap && next)) {
      this.a = this.id && this.target ? this.b : this.a
      this.b = changed ? current : next!
      this.target = changed ? id : nextId
      this.initial = this.progress
      this.since = wall
    } else if (!changed && this.target === id && wall - this.since >= c.sweepMs) {
      this.target = ''
    }
    this.id = id
    if (this.target) {
      this.progress = this.initial + (1 - this.initial) * Math.min(1, (wall - this.since) / c.sweepMs)
    } else {
      this.a = current
      this.b = next ?? current
      this.reverse = deckB
      this.progress = next && this.armed && cross !== null && cross > 0.02 + Number.EPSILON ? cross : 0
    }
  }
}
export class SmokeStage {
  static create(host: HTMLElement, client: EngineClient) {
    const fluid = Fluid.create()
    return fluid && new SmokeStage(host, client, fluid)
  }
  private palettes = new WeakMap<Palette, PaletteLab>()
  private palette(source?: Palette | null) {
    if (!source) return DEFAULT_PALETTE
    let lab = this.palettes.get(source)
    if (!lab) {
      lab = paletteToLab(source)
      this.palettes.set(source, lab)
    }
    return lab
  }
  readonly live = lyricFeed()
  private sample = new Sample()
  private wipe = new Sweep()
  previewDemoLyrics: boolean | undefined
  materialMix: number = c.materialMix
  enableCenterRing: boolean = c.enableCenterRing
  commits = 0
  private view = {
    centers: [0, 0, 0, 0],
    sweep: 0,
    reverseSweep: 0,
    bass: 0,
    materialMix: 0,
    centerRing: 0,
    t: 0,
    aspect: 1,
    gains: [0, 0]
  }
  private sampler = new TelemetrySampler()
  private cues = new Cues()
  private cleanups: (() => void)[]
  private motion = matchMedia('(prefers-reduced-motion: reduce)')
  private reduced: boolean | null = null
  private last = performance.now()
  private time = 0
  private raf = 0
  private previous = ''
  private clock = 0
  private flash = c.flash || localStorage.getItem('SMOKE_FLASH') === 'on'
  frames = 0
  preview = ''
  toggleLyrics() {
    this.previewDemoLyrics = !(
      this.previewDemoLyrics ?? this.client.store.getState().hello?.engine_version === 'mock'
    )
  }
  private freeze: number | null = null
  // Capture a specific cue age while the fluid keeps evolving on the render clock.
  capture(name: string) {
    if (!import.meta.env.DEV || this.client.store.getState().hello?.engine_version !== 'mock') return
    this.cues.reset()
    this.preview = name
    this.freeze = null
    this.wipe = new Sweep()
    const script = window.__vizfx!
    if (
      name === 'double_drop' ||
      name === 'acapella_over_beat' ||
      name === 'bass_swap' ||
      ['filter_fade', 'hard_cut', 'drop_on_1', 'tempo_jump', 'vinyl_brake', 'transition_backspin'].includes(
        name
      )
    ) {
      script.move(name === 'transition_backspin' ? 'backspin' : name, 2, 0)
      const event = this.cues.pending.find(
        (e) => e.type === 'transition' && e.phase === (name === 'acapella_over_beat' ? 'start' : 'peak')
      )
      if (event?.type === 'transition')
        this.freeze = event.starts_at_ms + (name === 'acapella_over_beat' ? 2100 : 190)
    } else {
      const row = SCRIPT.find(([fx]) => fx === name)
      const age: Record<string, number> = {
        backspin: 440,
        brake: 630,
        stutter: 260,
        echo: 620,
        tag: 460,
        riser: 3500,
        impact: 85,
        ai_bridge: 940,
        go_crazy: 50
      }
      if (row) this.freeze = script.fire(...row, 0) + age[name]!
      if (name === 'filter' || name === 'drop')
        this.freeze = script.fire(name, 2, {}, 0) + (name === 'filter' ? 500 : 160)
    }
  }
  private constructor(
    private host: HTMLElement,
    private client: EngineClient,
    private fluid: Fluid
  ) {
    host.append(this.fluid.renderer.domElement)
    this.cleanups = [
      client.on('fx', (e) => vizBus.emit(e)),
      client.on('transition', (e) => vizBus.emit(e)),
      client.on('lyric_word', this.live.accept),
      // Empty only after a reset or a closed socket: what is held is no longer true.
      client.onLyrics((words) => words.length || this.live.accept(null)),
      vizBus.on((e) => this.cues.pending.push(e))
    ]
    if (import.meta.env.DEV) {
      window.__smoke = this
      window.__vizfx = mockScript(client, this.cues.starts)
    }
    this.raf = requestAnimationFrame(this.tick)
  }
  setOptions(options: VizOptions) {
    this.reduced = options.reducedMotion
  }
  private tick = (wall: number) => {
    const elapsed = wall - this.last
    const dt = Math.min(c.dtMax, Math.max(0, (wall - this.last) / 1000))
    this.last = wall
    const { fluid, client, cues } = this
    const { clientWidth: w, clientHeight: h } = this.host
    const canvas = fluid.renderer.domElement
    if (w && h && (canvas.width !== w || canvas.height !== h)) fluid.renderer.setSize(w, h)
    const audible = client.audibleMs(wall + 1000 / 60)
    const f = this.sampler.at(client.history, audible, dt)
    const { nowPlaying: playing, nextUp: next, hello } = client.store.getState()
    const mock = hello?.engine_version === 'mock'
    const preview = mock ? this.preview : ''
    const id = playing?.track.id ?? ''
    if (this.previous !== id) {
      this.previous = id
      cues.snapped = false
    }
    if (
      audible !== null &&
      this.clock &&
      (audible < this.clock - 250 || audible > this.clock + elapsed + 500)
    ) {
      this.live.accept(null)
      fluid.resetLyrics()
      this.wipe = new Sweep()
      if (audible < this.clock) cues.reset()
    }
    this.clock = audible ?? this.clock
    cues.flashEnabled = this.flash
    const { u, speed, roll } = cues.update(
      preview && this.freeze !== null ? this.freeze : this.clock,
      wall,
      f,
      dt
    )
    const still = this.reduced ?? this.motion.matches
    if (preview === 'switch') {
      u.ring = c.sweepMs / 1500
    }
    if (preview === 'beat') u.hit = 0.75
    if (preview === 'cut') {
      u.ring = 0.38
      u.retain = c.cutRetention
    }
    const step = still ? reducedStep(u, this.time, dt * speed) : dt * speed
    const current = this.palette(playing?.palette)
    const incoming = next?.palette ? this.palette(next.palette) : null
    const wipe = this.wipe
    wipe.update(
      id,
      playing?.deck === 'b',
      current,
      incoming,
      next?.track.id ?? '',
      f.live ? f.crossfade : null,
      cues.snapped && cues.snapTarget !== id,
      wall
    )
    const sweepShot = preview === 'blend' || preview === 'reverse' || preview === 'switch'
    fluid.palette('A', still || sweepShot ? current : wipe.a)
    fluid.palette('B', sweepShot ? (incoming ?? current) : wipe.b)
    this.time += step
    const view = this.view
    view.t = this.time
    if (w && h) view.aspect = w / h
    view.sweep = still ? 0 : sweepShot ? 0.5 : wipe.progress

    view.reverseSweep = Number(
      sweepShot ? preview === 'reverse' || (preview === 'switch' && playing?.deck === 'b') : wipe.reverse
    )
    view.centerRing = Number(this.enableCenterRing)
    view.materialMix = Math.max(0, Math.min(1, this.materialMix))
    view.bass = still ? 0 : f.bass
    view.gains[0] = view.gains[1] = 0.86
    const demo = import.meta.env.DEV && (this.previewDemoLyrics ?? mock)
    const sample = preview
      ? lyricAt(scenes[preview] ?? -1, 120, this.sample)
      : !f.live
        ? null
        : (this.sample.read(this.live.cues, this.clock, 1) ??
          (demo ? lyricAt(f.beatIndex + f.beatPhase, f.bpm, this.sample) : null))
    const scale = sample?.count ? 1 : c.quietScale + (1 - c.quietScale) * f.energy
    for (let i = 0; i < 2; i++) {
      const side = 2 * i - 1
      view.centers[i * 2] =
        scale * (side * (c.baseX + u.split * 0.12) + c.driftX * Math.sin(this.time * c.rates[0] + i * 2.3))
      view.centers[i * 2 + 1] = scale * c.driftY * Math.sin(this.time * c.rates[1] + i * 1.7)
    }
    fluid.set(u)
    fluid.set(view)
    fluid.render(sample, step * 60, roll, wall, still)
    this.frames++
    this.raf = requestAnimationFrame(this.tick)
  }
  dispose() {
    cancelAnimationFrame(this.raf)
    for (const off of this.cleanups) off()
    if (window.__smoke === this) {
      delete window.__smoke
      delete window.__vizfx
    }
    this.fluid.dispose()
  }
}
