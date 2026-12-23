import {
  BlendFunction,
  BloomEffect,
  EffectComposer,
  EffectPass,
  NoiseEffect,
  RenderPass,
  SMAAEffect,
  ToneMappingEffect,
  ToneMappingMode,
  VignetteEffect,
  type Pass
} from 'postprocessing'
import * as THREE from 'three'
import type { TransitionEvent as DjTransitionEvent, Vibe } from '../shared/contracts'
import type { EngineClient } from '../shared/engine-client'
import { Background } from './background'
import { vizBus } from './bus'
import { hexToLab, labToLinear, vivid } from './color'
import { mountEffects, neutral, relax, type VizContext, type VizEffect } from './effects'
import { GpuTimer } from './gpu-timer'
import { BLEND_FROM, defaultLook, isHardCut, LookDirector, makeLook, type Look } from './look'
import { Orb } from './orb'
import { defaultParams, type Params } from './params'
import { Particles } from './particles'
import { finestLevel, QUALITY, QualityGovernor, type Quality } from './quality'
import { TelemetrySampler, type Frame } from './sampler'
import { DEFAULT_OPTIONS, type VizOptions } from './options'
import { placeOrb, type Placement } from './layout'
import { clamp, ease, Follower, lerp, smoothstep } from './smooth'

const BASE = hexToLab('#07080B')
const FOV = 45
/** Camera distance times the orb's share of the window height, with room for an average lump. */
const FRAMING = 2.6
const REFRAME_S = 0.25
const MAX_DT = 0.1
const BEATS_PER_TURN = 64
// Replace this fallback with beat.is_phrase when the engine publishes it.
const QUICK_GLIDE_S = 0.4
const PUNCH_S = 0.12
const FLASH_S = 0.08
const DEEP_PULSE_S = 0.6
const SWAP_GLIDE_S = 1.2
/** Simplex noise repeats every 144.5 along (1,1,1), so wrapping there never shows. */
const FLOW_WRAP = 144.5
const CALIBRATE_FRAMES = 30
/** A frame this long, and at least three refreshes, is a hitch. */
const HITCH_MS = 50
/** The catch-up frames after a hitch come faster than the display refreshes, so they aren't counted. */
const HITCH_SKIP = 10
/** Slower frames must last this long before they count as the display's rate, past when Auto steps down. */
const REFRESH_RISE_MS = 15_000
const CLOCK_REWIND_MS = 250
const DOWNBEAT_BURST_ENERGY = 0.7
const KNOWN_LOOKS = 8
const LOST_TRANSITION_S = 2

interface ActiveTransition {
  fromId: string
  toId: string
  hard: boolean
  /** The moment of a hard cut has passed. */
  cut: boolean
  /** The incoming track is on deck B. */
  towardB: boolean
  progress: number
  /** Seconds without a sign of it in the telemetry. */
  missing: number
}

/** Owns the canvas, the render loop and every GPU resource. React only mounts and unmounts it. */
export class VizStage implements VizContext {
  readonly scene = new THREE.Scene()
  readonly orb: Orb
  readonly particles: Particles
  readonly look = new LookDirector()
  readonly mod = neutral()
  readonly params: Params = defaultParams()
  /** Vibe values pinned from the dev panel. */
  readonly vibePins: Partial<Vibe> = {}
  readonly stats = { fps: 0, frameMs: 0, cpuMs: 0, gpuMs: null as number | null, refreshMs: 0 }
  frame: Frame
  dt = 0
  audibleMs: number | null = null

  private readonly renderer: THREE.WebGLRenderer
  private readonly camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 30)
  private readonly composer: EffectComposer
  private readonly bloom: BloomEffect
  private readonly background: Background
  private timer: GpuTimer
  private readonly governor: QualityGovernor
  private readonly sampler = new TelemetrySampler()
  private readonly effects: VizEffect[]
  private readonly cleanups: (() => void)[] = []
  private readonly resizer: ResizeObserver
  private readonly motionQuery = matchMedia('(prefers-reduced-motion: reduce)')

  private readonly bass = new Follower(0.015, 0.25)
  private readonly mid = new Follower()
  private readonly high = new Follower()
  private readonly energy = new Follower(0.4, 0.8)
  /** 1 while there is sound, easing to 0 for the idle orb. */
  private readonly alive = new Follower(0.15, 0.9)
  private readonly tasks: { at: number; run: () => void }[] = []
  private contextLost = false
  private resuming = false
  private sounding = false
  private readonly vibe = { ...this.look.live.vibe }

  private raf = 0
  private last = 0
  private pixelRatio = 0
  private screenWidth = 0
  private screenHeight = 0
  private screenLeft = 0
  private readonly framed: Placement = { share: 0, lift: 0 }
  private goal: Placement | null = null
  private wasExpanded = false
  private readonly calibration = new Float64Array(CALIBRATE_FRAMES)
  private samples = 0
  private skip = 0
  private slowMs = 0
  private time = 0
  private punch = 0
  private beatGlow = 0
  private flashAge = Infinity
  private pulseAge = Infinity
  private burstBeats = Infinity
  /** Looks of the tracks that may come next. Null until there is a palette, `complete` once the vibe is in. */
  private readonly known = new Map<string, { look: Look | null; complete: boolean }>()
  private pending: DjTransitionEvent | null = null
  private transition: ActiveTransition | null = null
  private waitingForTrack = false
  private recovered = false
  private preview: Look | null = null

  constructor(
    private readonly host: HTMLElement,
    readonly client: EngineClient,
    private options: VizOptions = DEFAULT_OPTIONS
  ) {
    this.frame = this.sampler.frame
    const { quality } = options
    const ceiling = this.finest()
    this.governor = new QualityGovernor(quality === 'auto' ? ceiling : quality, ceiling)
    const { detail, particles } = QUALITY[this.governor.level]

    this.renderer = new THREE.WebGLRenderer({
      antialias: false,
      depth: false,
      stencil: false,
      powerPreference: 'high-performance'
    })
    this.renderer.info.autoReset = false
    host.append(this.renderer.domElement)
    this.timer = new GpuTimer(this.renderer.getContext() as WebGL2RenderingContext)

    this.background = new Background(client.imageUrl.bind(client))
    this.orb = new Orb(detail)
    this.particles = new Particles(particles)
    this.scene.add(this.background.mesh, this.orb.group, this.particles.points)

    this.composer = new EffectComposer(this.renderer, { frameBufferType: THREE.HalfFloatType })
    this.bloom = new BloomEffect({
      mipmapBlur: true,
      luminanceThreshold: 0.15,
      luminanceSmoothing: 0.3,
      radius: 0.7
    })
    const vignette = new VignetteEffect({ offset: 0.35, darkness: 0.55 })
    const grain = new NoiseEffect({ blendFunction: BlendFunction.SCREEN, premultiply: true })
    grain.blendMode.opacity.value = 0.03
    this.composer.addPass(new RenderPass(this.scene, this.camera))
    this.composer.addPass(
      new EffectPass(
        this.camera,
        this.bloom,
        vignette,
        new ToneMappingEffect({ mode: ToneMappingMode.ACES_FILMIC })
      )
    )
    this.composer.addPass(new EffectPass(this.camera, new SMAAEffect(), grain))

    this.effects = mountEffects(this)
    this.resizer = new ResizeObserver(() => this.resize())
    this.resizer.observe(host)
    this.resize()
    this.listen()
    this.followStore()
    const next = client.store.getState().nextUp
    if (next) void this.prefetch(next.track.id)
    this.wake()
  }

  get quality(): Quality {
    return this.governor.level
  }

  get reducedMotion(): boolean {
    return this.options.reducedMotion ?? this.motionQuery.matches
  }

  at(engineMs: number, run: () => void): () => void {
    const task = { at: engineMs, run }
    if (Number.isFinite(engineMs)) {
      let index = this.tasks.length
      while (index && this.tasks[index - 1]!.at > engineMs) index--
      this.tasks.splice(index, 0, task)
    }
    return () => {
      const index = this.tasks.indexOf(task)
      if (index >= 0) this.tasks.splice(index, 1)
    }
  }

  addPass(pass: Pass): () => void {
    this.composer.addPass(pass, 1)
    return () => {
      this.composer.removePass(pass)
      pass.dispose()
    }
  }

  /** Show a fixed look instead of the playing track, from the dev panel. Null goes back to live. */
  setPreview(look: Look | null): void {
    this.preview = look
    this.look.glide(look ?? this.nowPlayingLook(), SWAP_GLIDE_S)
  }

  setParam(name: keyof Params, value: number): void {
    this.params[name] = value
  }

  pinVibe(key: keyof Vibe, value: number): void {
    this.vibePins[key] = value
  }

  get currentOptions(): VizOptions {
    return this.options
  }

  setOptions(next: Partial<VizOptions>): void {
    const { quality } = this.options
    this.options = { ...this.options, ...next }
    if (this.options.quality === quality) return
    if (this.options.quality === 'auto') {
      const finest = this.finest()
      this.governor.setCeiling(finest)
      this.governor.reset(finest)
    } else this.governor.reset(this.options.quality)
    this.applyQuality(this.governor.level)
  }

  dispose(): void {
    cancelAnimationFrame(this.raf)
    this.raf = 0
    this.effects.forEach((effect) => effect.dispose?.())
    this.cleanups.forEach((stop) => stop())
    this.resizer.disconnect()
    this.tasks.length = 0
    this.known.clear()
    this.timer.dispose()
    this.orb.dispose()
    this.particles.dispose()
    this.background.dispose()
    this.composer.dispose()
    this.renderer.dispose()
    this.renderer.forceContextLoss()
    this.renderer.domElement.remove()
  }

  // Events

  private listen(): void {
    const { client, cleanups } = this
    const onVisibility = () => (document.hidden ? this.sleep() : this.wake())
    const canvas = this.renderer.domElement
    const onLost = (event: Event) => {
      event.preventDefault()
      this.contextLost = true
      this.sleep()
      // The lost context invalidates every query, including pending results.
      this.timer.dispose()
    }
    const onRestored = () => {
      this.timer = new GpuTimer(this.renderer.getContext() as WebGL2RenderingContext)
      this.contextLost = false
      this.resize()
      this.wake()
    }
    canvas.addEventListener('webglcontextlost', onLost)
    canvas.addEventListener('webglcontextrestored', onRestored)
    document.addEventListener('visibilitychange', onVisibility)
    cleanups.push(
      () => canvas.removeEventListener('webglcontextlost', onLost),
      () => canvas.removeEventListener('webglcontextrestored', onRestored),
      () => document.removeEventListener('visibilitychange', onVisibility),
      client.on('transition', (event) => vizBus.emit(event)),
      client.on('fx', (event) => vizBus.emit(event)),
      vizBus.on((event) => {
        if (event.type === 'transition') this.onTransition(event)
      }),
      client.store.subscribe((state, before) => {
        // Going online counts too: the engine may be a new one with its own clock.
        if (state.status !== before.status) {
          this.resetTimeline()
          this.known.clear()
        }
        if (state.nowPlaying !== before.nowPlaying) this.followStore()
        if (state.nextUp !== before.nextUp && state.nextUp) void this.prefetch(state.nextUp.track.id)
      })
    )
  }

  private nowPlayingLook(): Look {
    const now = this.client.store.getState().nowPlaying
    return now ? makeLook(now.track.id, now.palette, now.vibe, now.cover_url) : defaultLook()
  }

  private followStore(): void {
    const look = this.nowPlayingLook()
    const id = look.trackId
    if (id) {
      if (this.known.size >= KNOWN_LOOKS) this.known.clear()
      this.known.set(id, { look, complete: true })
    }
    // The store can move ahead of the sound. Save the details without starting a glide.
    if (this.preview || this.pending?.to_id === id) return
    if (id === this.look.to.trackId) {
      this.look.retarget(look)
      // An interrupted transition no longer drives the blend, so finish it here.
      if (!this.transition && this.look.t < 1 && !this.look.gliding) this.look.glide(look, QUICK_GLIDE_S)
      return
    }
    const active = this.transition
    if (active && id === active.fromId) return
    if (active && id === active.toId && !active.cut) {
      this.arrive(active, look)
      return
    }
    this.transition = null
    this.look.glide(look, this.waitingForTrack ? QUICK_GLIDE_S : SWAP_GLIDE_S)
    this.waitingForTrack = false
  }

  /** The incoming look turned up after its transition began. Too late for the blend, it glides in instead. */
  private arrive(active: ActiveTransition, look: Look): void {
    this.waitingForTrack = false
    if (active.hard || active.progress <= BLEND_FROM) this.look.begin(look)
    else this.look.glide(look, QUICK_GLIDE_S)
  }

  /** next_up has the palette but no vibe, so the track detail fills that in before the blend starts. */
  private async prefetch(id: string): Promise<void> {
    if (this.known.get(id)?.complete) return
    const { nextUp } = this.client.store.getState()
    const cover = `/tracks/${id}/cover`
    const palette = nextUp?.track.id === id ? nextUp.palette : null
    if (this.known.size > KNOWN_LOOKS) this.known.clear()
    const look = palette ? makeLook(id, palette, null, cover) : (this.known.get(id)?.look ?? null)
    const entry = { look, complete: false }
    this.known.set(id, entry)
    try {
      const detail = await this.client.track(id)
      // A newer request or now_playing supersedes this result, including an explicit null cover.
      if (this.known.get(id) !== entry) return
      // Not analysed yet: what next_up said, if anything, still stands.
      if (!detail.palette && !entry.look) return
      const look = makeLook(id, detail.palette, detail.vibe, cover)
      if (!detail.palette) look.lab = entry.look!.lab
      this.known.set(id, { look, complete: detail.vibe !== null })
      if (this.preview) return
      const active = this.transition
      if (this.look.to.trackId === id) this.look.retarget(look)
      else if (active?.toId === id && !active.cut) this.arrive(active, look)
    } catch {
      // The palette from next_up is enough to blend with.
    }
  }

  private onTransition(event: DjTransitionEvent): void {
    const { phase, name, from_id: fromId, to_id: toId, starts_at_ms: startsAt } = event
    if (!Number.isFinite(startsAt)) return
    if (phase === 'start') {
      this.pending = event
      void this.prefetch(toId)
    }
    this.at(startsAt, () => {
      if (phase === 'start') {
        if (this.pending === event) this.pending = null
        this.beginTransition(fromId, toId, isHardCut(name))
        return
      }
      const active = this.transition
      if (!active || active.toId !== toId || active.fromId !== fromId) return
      if (active.hard && !active.cut && !this.preview) {
        active.cut = true
        if (this.look.to.trackId === toId) {
          if (this.reducedMotion) this.look.glide(this.look.to, QUICK_GLIDE_S)
          else {
            this.look.snap()
            this.flash()
          }
        } else this.waitingForTrack = true
      } else if (phase === 'peak' && name === 'bass_swap' && !this.reducedMotion) {
        this.pulseAge = 0
      }
      if (phase === 'end') {
        if (!active.hard && !this.preview && this.look.to.trackId === toId && !this.look.gliding)
          this.look.snap()
        this.transition = null
      }
    })
  }

  private beginTransition(fromId: string, toId: string, hard: boolean): void {
    const now = this.client.store.getState().nowPlaying
    // now_playing can name either side of the mix by now.
    const towardB = !now || (now.track.id === toId) === (now.deck === 'b')
    this.transition = { fromId, toId, hard, cut: false, towardB, progress: 0, missing: 0 }
    this.recovered = true
    if (this.preview) return
    const incoming = this.known.get(toId)?.look
    this.waitingForTrack = !incoming
    if (incoming) this.look.begin(incoming)
  }

  private followTransition(dt: number): void {
    const { frame, look } = this
    if (this.preview) return
    const { nowPlaying, nextUp } = this.client.store.getState()
    const blending = frame.live && frame.crossfade > 0 && frame.crossfade < 1
    if (!frame.transition && !blending) this.recovered = false
    else if (!this.transition && !this.pending && !this.recovered) {
      // Joining mid-mix: only trust a plan for the current track. Never infer a cut time.
      const plan = nextUp?.transition
      if (
        plan &&
        plan.from_id === nowPlaying?.track.id &&
        !isHardCut(frame.transition?.name ?? plan.transition)
      ) {
        this.beginTransition(plan.from_id, plan.to_id, false)
      } else {
        this.waitingForTrack = true
        this.recovered = true
      }
    }
    const active = this.transition
    if (!active) return
    if (frame.transition || blending) {
      active.missing = 0
      active.progress = frame.transition
        ? frame.transitionProgress
        : active.towardB
          ? frame.crossfade
          : 1 - frame.crossfade
      if (!active.hard && look.to.trackId === active.toId) look.follow(active.progress)
    } else if ((active.missing += dt) > LOST_TRANSITION_S) {
      this.transition = null
      this.followStore()
    }
  }

  private clearTransients(): void {
    this.punch = this.beatGlow = 0
    this.flashAge = this.pulseAge = this.burstBeats = Infinity
    for (const ripple of this.orb.uniforms.uRipple.value) ripple.w = 0
  }

  private resetTimeline(resumeAt?: number): void {
    if (resumeAt === undefined) {
      this.tasks.length = 0
      this.pending = null
    } else {
      while (this.tasks.length && this.tasks[0]!.at <= resumeAt) this.tasks.shift()
      if (this.pending && this.pending.starts_at_ms <= resumeAt) this.pending = null
    }
    this.transition = null
    this.audibleMs = null
    this.waitingForTrack = this.recovered = false
    this.sampler.reset()
    this.clearTransients()
    this.followStore()
  }

  flash(): void {
    if (!this.reducedMotion) this.flashAge = 0
  }

  // Loop

  private sleep(): void {
    this.resuming = true
    cancelAnimationFrame(this.raf)
    this.raf = 0
  }

  private wake(): void {
    if (this.raf || document.hidden || this.contextLost) return
    this.last = performance.now()
    this.governor.reset()
    this.raf = requestAnimationFrame(this.tick)
  }

  private readonly tick = (now: number): void => {
    this.raf = requestAnimationFrame(this.tick)
    const interval = now - this.last
    this.last = now
    if (interval <= 0) return
    const started = performance.now()
    this.measure(interval, now)
    if (this.pixelRatio !== devicePixelRatio) this.resize()
    this.update(Math.min(MAX_DT, interval / 1000), now)
    this.timer.begin()
    this.composer.render(this.dt)
    this.timer.end()
    this.renderer.info.reset()
    this.stats.cpuMs = lerp(this.stats.cpuMs, performance.now() - started, 0.05)
  }

  private measure(interval: number, now: number): void {
    const { stats } = this
    const left = (screen as Screen & { availLeft?: number }).availLeft ?? 0
    if (
      this.screenWidth !== screen.width ||
      this.screenHeight !== screen.height ||
      this.screenLeft !== left
    ) {
      this.screenWidth = screen.width
      this.screenHeight = screen.height
      this.screenLeft = left
      this.samples = this.skip = this.slowMs = stats.refreshMs = 0
    }
    if (!stats.refreshMs) stats.refreshMs = stats.frameMs = clamp(interval, 1000 / 360, 1000 / 60)
    else this.estimateRefresh(interval)
    stats.frameMs = lerp(stats.frameMs, interval, 0.05)
    stats.fps = 1000 / stats.frameMs
    stats.gpuMs = this.timer.ms
    if (this.options.quality !== 'auto') return
    const level = this.governor.frame(interval, stats.refreshMs)
    if (!level) return
    this.applyQuality(level)
    this.last = Math.max(now, performance.now())
  }

  /** The median of recent frames, which jitter can't pull down the way a low percentile can. */
  private estimateRefresh(interval: number): void {
    const { stats } = this
    if (interval > Math.max(HITCH_MS, stats.refreshMs * 3)) {
      this.skip = HITCH_SKIP
      return
    }
    if (this.skip) {
      this.skip--
      return
    }
    this.calibration[this.samples++ % CALIBRATE_FRAMES] = interval
    if (this.samples % CALIBRATE_FRAMES) return
    let total = 0
    for (const ms of this.calibration) total += ms
    this.calibration.sort()
    // No display here refreshes below 60 Hz, so a slower median is the machine's doing.
    const median = clamp(this.calibration[CALIBRATE_FRAMES / 2]!, 1000 / 360, 1000 / 60)
    this.slowMs = median > stats.refreshMs * 1.05 ? this.slowMs + total : 0
    const faster = median < stats.refreshMs * 0.8
    if (this.samples !== CALIBRATE_FRAMES && !faster && this.slowMs < REFRESH_RISE_MS) return
    this.slowMs = 0
    stats.refreshMs = median
    this.governor.reset()
  }

  private applyQuality(level: Quality): void {
    this.orb.setDetail(QUALITY[level].detail)
    this.particles.setCount(QUALITY[level].particles)
  }

  private resize(): void {
    if (this.contextLost) return
    const { clientWidth: width, clientHeight: height } = this.host
    if (!width || !height) return
    this.pixelRatio = devicePixelRatio
    this.renderer.setPixelRatio(this.pixelRatio)
    this.composer.setSize(width, height)
    const aspect = width / height
    this.camera.aspect = aspect
    this.framed.share = 0
    this.goal = null
    this.limitQuality()
    this.background.uniforms.uAspect.value = aspect
    this.particles.uniforms.uPixels.value = (height * this.pixelRatio) / 100
  }

  private get expanded(): boolean {
    return this.options.expanded ?? document.fullscreenElement !== null
  }

  private finest(): Quality {
    const { clientWidth: width, clientHeight: height } = this.host
    return finestLevel(placeOrb(width || 1, height || 1, this.expanded).share * height * devicePixelRatio)
  }

  private limitQuality(): void {
    if (this.options.quality !== 'auto') return
    const level = this.governor.setCeiling(this.finest())
    if (level) this.applyQuality(level)
  }

  /** Keep the orb clear of the panels, easing when they come and go. A resize jumps straight there. */
  private reframe(dt: number): void {
    const { clientWidth: width, clientHeight: height } = this.host
    if (!width || !height) return
    const { expanded } = this
    if (expanded !== this.wasExpanded) {
      this.wasExpanded = expanded
      this.goal = null
      this.limitQuality()
    }
    const goal = (this.goal ??= placeOrb(width, height, expanded))
    const framed = this.framed
    if (Math.abs(framed.share - goal.share) < 1e-4 && Math.abs(framed.lift - goal.lift) < 0.05) return
    const step = framed.share ? ease(dt, REFRAME_S) : 1
    const share = (framed.share = lerp(framed.share, goal.share, step))
    const lift = (framed.lift = lerp(framed.lift, goal.lift, step))
    this.camera.position.z = FRAMING / share
    this.camera.setViewOffset(width, height, 0, lift, width, height)
    this.background.uniforms.uCenter.value = 0.5 + lift / height
  }

  private update(dt: number, now: number): void {
    this.reframe(dt)
    this.dt = dt
    // What we draw now shows about one refresh later, so draw what will be heard then.
    const audible = this.client.audibleMs(now + this.stats.refreshMs)
    if (audible !== null && Number.isFinite(audible)) {
      if (this.audibleMs !== null && audible < this.audibleMs - CLOCK_REWIND_MS) this.resetTimeline()
      else if (this.resuming) this.resetTimeline(audible)
      this.resuming = false
      this.audibleMs = audible
    } else this.audibleMs = null
    const { mod, look, client } = this
    this.sampler.at(client.history, this.audibleMs, dt)
    this.runTasks()
    this.followTransition(dt)
    look.update(dt)
    relax(mod)
    for (const effect of this.effects) effect.frame?.(this)
    this.write(dt)
  }

  private runTasks(): void {
    if (this.audibleMs === null) return
    while (this.tasks.length && this.tasks[0]!.at <= this.audibleMs) this.tasks.shift()!.run()
  }

  private write(dt: number): void {
    const { frame, mod, params: p, orb, particles } = this
    const still = this.reducedMotion
    const vibe = Object.assign(this.vibe, this.look.live.vibe, this.vibePins)
    if (still) {
      relax(mod)
      this.clearTransients()
    }
    this.sounding = !still && frame.rms > (this.sounding ? 0.004 : 0.008)
    const bass = still ? 0 : this.bass.to(this.sounding ? frame.bass : 0, dt)
    const mid = still ? 0 : this.mid.to(this.sounding ? frame.mid : 0, dt)
    const high = still ? 0 : this.high.to(this.sounding ? frame.high : 0, dt)
    const energy = still ? 0 : this.energy.to(this.sounding ? frame.energy : 0, dt)
    const alive = still ? 0 : this.alive.to(smoothstep(0.004, 0.05, frame.rms), dt)

    this.punch *= Math.exp(-dt / (PUNCH_S / 3))
    this.beatGlow *= Math.exp(-dt / (PUNCH_S / 2))
    if (frame.beat && this.sounding) this.onBeat(frame, energy)
    if (frame.onset && this.sounding) {
      orb.ripple(p.rippleSize * lerp(0.3, 1, frame.onset) * lerp(0.6, 1, vibe.warmth))
    }
    const motion = dt * mod.time
    const flash = Math.max(mod.flash, clamp(1 - this.flashAge / FLASH_S))
    this.flashAge += dt
    const pulse =
      this.pulseAge < DEEP_PULSE_S ? Math.sin(Math.PI * Math.sqrt(this.pulseAge / DEEP_PULSE_S)) : 0
    this.pulseAge += dt

    // Motion
    this.time += motion
    const tempo = still ? 0.9 : frame.bpm / 100
    const drift = motion * p.speed * lerp(0.45, 1, alive) * tempo * lerp(0.8, 1.6, vibe.warmth)
    const u = orb.uniforms
    const flow = u.uFlow.value
    flow.set(
      (flow.x + drift) % FLOW_WRAP,
      (flow.y + drift * 1.4) % FLOW_WRAP,
      (flow.z + drift * 3) % FLOW_WRAP
    )
    orb.ageRipples(motion)
    // One turn per 16 bars, a little faster on the beat than between beats.
    const breathe = this.sounding ? 1 + 0.35 * Math.cos(frame.beatPhase * Math.PI * 2) : 0.5
    const beats = still ? dt * 1.5 : frame.beatDelta
    const turn = ((beats * mod.time * breathe * p.spin) / BEATS_PER_TURN) * Math.PI * 2
    orb.group.rotation.y = (orb.group.rotation.y + turn + mod.spin * dt) % (Math.PI * 2)
    orb.group.rotation.x = 0.22 + 0.1 * Math.sin(this.time * 0.11)
    orb.group.rotation.z = 0.12 * Math.sin(this.time * 0.07)

    // Shape
    const breath = p.ampIdle * (1 + 0.18 * Math.sin(this.time * 0.8))
    const amp = p.ampBase + p.ampEnergy * energy + p.ampMid * mid
    u.uFreq.value = lerp(p.freqMin, p.freqMax, vibe.texture)
    u.uAmp.value = lerp(breath, amp, alive) * mod.amp
    u.uFine.value = 1 + p.highFine * high
    u.uBass.value =
      p.bassSize * bass + p.deepPulse * pulse + mod.size + (1 - alive) * 0.015 * Math.sin(this.time * 0.8)
    u.uPunch.value = this.punch + mod.punch
    u.uSharp.value = vibe.warmth

    // Light
    const { transition } = frame
    const filter =
      !still && transition?.name === 'filter_fade'
        ? 1 - 0.6 * Math.sin(Math.PI * frame.transitionProgress)
        : 1
    const width = lerp(p.lineMin, p.lineMax, vibe.contrast) * mod.lineWidth
    u.uWidth.value = width * this.pixelRatio
    u.uHighSharp.value = clamp(p.highSharp * high)
    u.uLineGain.value = p.lineGain * filter * mod.lineGain * (1 + this.beatGlow) * (1 + p.highSharp * high)
    u.uRimGain.value = p.rimGain
    u.uFillAlpha.value = lerp(p.fillMax, p.fillMin, vibe.contrast) * mod.fillGain
    u.uFlash.value = flash
    this.bloom.intensity =
      lerp(p.bloomMin, p.bloomMax, vibe.saturation) * (1 + p.bassBloom * bass) * mod.bloom
    this.renderer.toneMappingExposure = lerp(p.exposureMin, p.exposureMax, vibe.brightness) * mod.exposure

    // Colour
    const { lab } = this.look.live
    labToLinear(lab.core, u.uCore.value)
    labToLinear(lab.edge, u.uEdge.value)
    labToLinear(lab.glow, u.uGlow.value)
    this.background.uniforms.uGlow.value.copy(u.uCore.value)
    vivid(this.background.uniforms.uGlow.value, 0.8)
    vivid(u.uCore.value, p.vivid)
    vivid(u.uEdge.value, p.vivid)
    vivid(u.uGlow.value, p.vivid)
    labToLinear(lab.accent, particles.uniforms.uAccent.value)

    // Background
    const b = this.background.uniforms
    labToLinear(BASE, b.uBase.value)
    labToLinear(lab.shadow, b.uShadow.value)
    b.uShadowMix.value = p.shadow
    b.uFog.value = p.fog * lerp(1, 1.25, bass) * (1 + this.beatGlow * 0.3)
    b.uLift.value = lerp(0.75, 1.25, vibe.brightness)
    b.uTime.value = this.time
    b.uCover.value = this.options.cover ? p.cover : 0
    this.background.setCovers(this.look.from.cover, this.look.to.cover, this.look.t)

    // Particles
    const s = particles.uniforms
    this.burstBeats += frame.beatDelta
    s.uTime.value += still ? 0 : motion * 0.35 * tempo * lerp(0.4, 1, alive)
    s.uTwinkleTime.value = still ? 0 : this.time
    s.uBurst.value = burst(this.burstBeats / 4)
    s.uPopulation.value = lerp(0.3, 1.1, energy)
    s.uTwinkle.value = p.highTwinkle * (0.15 + high)
    s.uGain.value = p.particleGain * mod.particles
  }

  private onBeat(frame: Frame, energy: number): void {
    const { params: p } = this
    this.beatGlow = p.beatFlash * (frame.downbeat ? 1 : 0.5)
    if (!frame.downbeat) return
    this.punch = frame.phrase ? p.punchPhrase : p.punch
    if (energy > DOWNBEAT_BURST_ENERGY) this.burstBeats = 0
  }
}

/** Radius of a burst over one bar: out fast, back slowly. */
function burst(bars: number): number {
  if (bars >= 1) return 0
  const peak = 0.12
  const reach = bars < peak ? 1 - (1 - bars / peak) ** 2 : 1 - ease(bars - peak, 0.25) / ease(1 - peak, 0.25)
  return reach * 0.45
}
