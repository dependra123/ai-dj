import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { EffectComposer, Pass } from 'postprocessing'
import type { Mesh, Vector2 } from 'three'
import type {
  NextUpEvent,
  NowPlayingEvent,
  TelemetryEvent,
  TransitionEvent as Phase
} from '../../shared/contracts'
import { EngineClient } from '../../shared/engine-client'
import one from '../../../../contracts/fixtures/now_playing_1.json'
import two from '../../../../contracts/fixtures/now_playing_2.json'
import three from '../../../../contracts/fixtures/now_playing_3.json'
import { vizBus } from '../bus'
import { registerVizEffect } from '../effects'
import { VizStage } from '../stage'

// Exercise the real stage, sampler, materials and composer without a GPU.
vi.mock('three', async (importOriginal) => ({
  ...(await importOriginal<typeof import('three')>()),
  WebGLRenderer: class {
    domElement = document.createElement('canvas')
    info = { reset() {} }
    getContext() {
      return {
        getExtension: () => null,
        getContextAttributes: () => ({ alpha: false }),
        getParameter: () => 0
      }
    }
    getSize(v: Vector2) {
      return v.set(640, 480)
    }
    getDrawingBufferSize(v: Vector2) {
      return this.getSize(v)
    }
    setPixelRatio() {}
    setSize() {}
    dispose() {}
    forceContextLoss() {}
  }
}))

const a = one as NowPlayingEvent
const b = { ...two, cover_url: null } as NowPlayingEvent
const c = three as NowPlayingEvent
const next: NextUpEvent = {
  type: 'next_up',
  track: b.track,
  palette: b.palette,
  starts_in_s: 1,
  transition: {
    from_id: a.track.id,
    to_id: b.track.id,
    tier: 'clean',
    transition: 'bass_swap',
    bars: 4,
    out_at_s: 10,
    in_at_s: 0,
    reason: 'test',
    stretch_ratio: 1
  }
}
let client: EngineClient
let stage: VizStage
let hidden = false
const dt = 1 / 60
const draw = (ms: number, seconds = dt) => stage['update'](seconds, ms)
const phase = (phase: Phase['phase'], starts_at_ms: number, name = 'drop_on_1') =>
  vizBus.emit({
    type: 'transition',
    phase,
    starts_at_ms,
    name,
    tier: 'clean',
    bars: 0,
    from_id: a.track.id,
    to_id: b.track.id
  })
function cut(ms: number) {
  phase('start', ms)
  phase('peak', ms)
  phase('end', ms)
}
function sample(ms: number, data: Partial<TelemetryEvent> = {}, seconds = dt) {
  const event: TelemetryEvent = {
    type: 'telemetry',
    engine_ms: ms,
    audible_at_ms: ms + 40,
    bands: Array(16).fill(0) as TelemetryEvent['bands'],
    bass: 0,
    mid: 0,
    high: 0,
    rms: 0.5,
    energy: 1,
    onset: 0,
    bpm: 120,
    crossfade: 0,
    transition: null,
    beat: {
      index: Math.floor(ms / 500),
      phase: (ms % 500) / 500,
      bar_phase: (ms % 2000) / 2000,
      is_downbeat: ms % 2000 === 0,
      is_phrase: ms % 16000 === 0
    },
    ...data
  }
  client.history.push(event)
  draw(ms, seconds)
}
function hide(value: boolean) {
  hidden = value
  document.dispatchEvent(new Event('visibilitychange'))
}

beforeEach(() => {
  hidden = false
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    }
  )
  vi.stubGlobal(
    'requestAnimationFrame',
    vi.fn(() => 42)
  )
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  vi.spyOn(EffectComposer.prototype, 'render').mockImplementation(() => {})
  client = new EngineClient(0, '')
  vi.spyOn(client, 'audibleMs').mockImplementation((t) => t!)
  vi.spyOn(client, 'track').mockRejectedValue(new Error('offline'))
  vi.spyOn(client, 'imageUrl').mockRejectedValue(new Error('no art'))
  client.store.setState({ status: 'online', nowPlaying: a })
  const host = document.createElement('div')
  Object.defineProperties(host, { clientWidth: { value: 640 }, clientHeight: { value: 480 } })
  stage = new VizStage(host, client)
  stage.look.update(2)
})
afterEach(() => {
  stage.dispose()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

test('at waits for an audible clock and fires once', () => {
  const hit = vi.fn()
  stage.at(5000, hit)
  vi.mocked(client.audibleMs).mockReturnValueOnce(null)
  draw(0)
  draw(4999)
  expect(hit).not.toHaveBeenCalled()
  draw(5000)
  draw(5010)
  expect(hit).toHaveBeenCalledTimes(1)
})

test.each(['reconnect', 'rewind', 'hidden'])('%s does not replay expired cuts', (mode) => {
  draw(4900)
  if (mode === 'hidden') hide(true)
  client.store.setState({ nextUp: next })
  cut(5000)
  if (mode === 'reconnect') {
    client.store.setState({ status: 'offline' })
    client.store.setState({ status: 'online' })
  }
  client.store.setState({ nowPlaying: c })
  if (mode === 'hidden') hide(false)
  else draw(mode === 'rewind' ? 10 : 4990)
  draw(mode === 'hidden' ? 10000 : 5000)
  expect(stage.orb.uniforms.uFlash.value).toBe(0)
  expect(stage.look.to.trackId).toBe(c.track.id)
})

test('scheduled cut holds the old look and uses authoritative now_playing even after a late fetch', async () => {
  vi.mocked(client.track).mockResolvedValue({
    track: b.track,
    palette: null,
    vibe: null,
    analysis: null,
    waveform: null
  })
  client.store.setState({ nextUp: next })
  phase('start', 1000)
  phase('peak', 1000)
  client.store.setState({ nowPlaying: b })
  draw(980)
  expect.soft(stage.look.t).toBe(1)
  expect.soft(stage.look.to.trackId).toBe(a.track.id)
  draw(1000)
  await Promise.resolve()
  draw(1010)
  expect(stage.look.live.trackId).toBe(b.track.id)
  expect.soft(stage.look.live.cover).toBeNull()
  expect(stage.look.live.vibe.saturation).toBeCloseTo(b.vibe.saturation)
  expect(stage.orb.uniforms.uFlash.value).toBeGreaterThan(0)
})

test('a reconnect while hidden does not replay cuts queued before waking', () => {
  draw(4900)
  hide(true)
  client.store.setState({ status: 'offline' })
  client.store.setState({ status: 'online', nextUp: next })
  cut(5000)
  client.store.setState({ nowPlaying: c })
  hide(false)
  draw(10_000)
  expect(stage.orb.uniforms.uFlash.value).toBe(0)
  expect(stage.look.to.trackId).toBe(c.track.id)
})

test('going online forgets the old clock, so cuts queued on the new one survive', () => {
  draw(90_000)
  client.store.setState({ status: 'offline' })
  draw(90_010)
  client.store.setState({ status: 'online', nextUp: next })
  cut(100)
  draw(50)
  draw(100)
  expect(stage.look.live.trackId).toBe(b.track.id)
  expect(stage.orb.uniforms.uFlash.value).toBeGreaterThan(0)
})

test('a cut to an unknown track holds the look without a flash, then blends on now_playing', () => {
  cut(1000)
  draw(1000)
  expect(stage.look.to.trackId).toBe(a.track.id)
  expect(stage.look.live.lab.core).toEqual(stage.look.to.lab.core)
  expect(stage.orb.uniforms.uFlash.value).toBe(0)
  client.store.setState({ nowPlaying: b })
  draw(1200, 0.2)
  expect(stage.look.t).toBeCloseTo(0.5)
})

test('a start event does not downgrade the palette next_up already gave', () => {
  client.store.setState({ nextUp: next })
  client.store.setState({ nextUp: { ...next, track: c.track, palette: c.palette } })
  const palette = stage['known'].get(b.track.id)!.look!.lab
  phase('start', 1000)
  draw(1000)
  expect(stage.look.to.trackId).toBe(b.track.id)
  expect(stage.look.to.lab).toEqual(palette)
})

test('reduced motion ignores sound, beat, ripple, burst and mod inputs', () => {
  stage.setOptions({ reducedMotion: true })
  const u = stage.orb.uniforms
  const s = stage.particles.uniforms
  sample(1980)
  const brightness = stage['bloom'].intensity
  const line = u.uLineGain.value
  stage['effects'].push({
    frame: (ctx) => {
      ctx.mod.flash = 1
      ctx.mod.punch = 1
    }
  })
  sample(2000, { bass: 1, high: 1, mid: 1, onset: 1 })
  expect.soft(u.uBass.value).toBeLessThan(0.015)
  expect.soft(stage['bloom'].intensity).toBe(brightness)
  expect.soft(u.uLineGain.value).toBe(line)
  expect.soft(u.uFlash.value).toBe(0)
  expect(u.uPunch.value).toBe(0)
  expect(s.uBurst.value).toBe(0)
  expect(s.uTime.value).toBe(0)
  expect(u.uRipple.value.every((v) => v.w === 0)).toBe(true)
})

test('enabling reduced motion clears live transients', () => {
  sample(1980, {}, 1)
  sample(2000, { onset: 1 })
  stage.flash()
  stage.setOptions({ reducedMotion: true })
  draw(2010)
  const u = stage.orb.uniforms
  expect.soft(u.uFlash.value).toBe(0)
  expect.soft(u.uPunch.value).toBe(0)
  expect.soft(stage.particles.uniforms.uBurst.value).toBe(0)
  expect(u.uRipple.value.every((v) => v.w === 0)).toBe(true)
})

test('reduced cut blends for 400 ms even with simultaneous end', () => {
  stage.setOptions({ reducedMotion: true })
  client.store.setState({ nextUp: next })
  cut(1000)
  draw(1000, 0)
  draw(1200, 0.2)
  expect(stage.look.t).toBeCloseTo(0.5)
  expect(stage.orb.uniforms.uFlash.value).toBe(0)
  draw(1400, 0.2)
  expect(stage.look.t).toBe(1)
})

test('calibration renders and services the first scheduled hit', () => {
  stage['last'] = 0
  const hit = vi.fn()
  stage.at(100, hit)
  for (let i = 1; i <= 7; i++) stage['tick']((i * 1000) / 60)
  expect(hit).toHaveBeenCalledOnce()
  expect(EffectComposer.prototype.render).toHaveBeenCalledTimes(7)
})

test('the refresh estimate drops when a slow start speeds up', () => {
  stage['last'] = 0
  let now = 0
  const run = (ms: number) => {
    for (let i = 0; i < 60; i++) stage['tick']((now += ms))
  }
  run(1000 / 90)
  expect(stage.stats.refreshMs).toBeCloseTo(1000 / 90)
  run(1000 / 180)
  expect(stage.stats.refreshMs).toBeCloseTo(1000 / 180)
  run(1000 / 60)
  expect(stage.stats.refreshMs).toBeCloseTo(1000 / 180)
})

/** Frame intervals straight into the loop, starting from the finest level a 640x480 window allows. */
function frames(intervals: number[]) {
  let now = stage['last']
  for (const ms of intervals) stage['tick']((now += ms))
}
const repeat = (ms: number, seconds: number) => Array<number>(Math.ceil((seconds * 1000) / ms)).fill(ms)
const FAST = 1000 / 180

test('10% jitter while calibrating at 180 Hz keeps the quality', () => {
  vi.spyOn(performance, 'now').mockReturnValue(0)
  stage['last'] = 0
  const start = stage.quality
  // Evenly spread from -10% to +10%.
  frames(Array.from({ length: 30 }, (_, i) => FAST * (0.9 + 0.2 * (((i * 7) % 30) / 29))))
  frames(repeat(FAST, 20))
  expect(stage.quality).toBe(start)
  expect(stage.stats.refreshMs).toBeGreaterThan(FAST * 0.97)
})

test('a hitch and its catch-up frames keep the quality', () => {
  vi.spyOn(performance, 'now').mockReturnValue(0)
  stage['last'] = 0
  const start = stage.quality
  frames(repeat(FAST, 5))
  frames([166, ...Array<number>(8).fill(4)])
  frames(repeat(FAST, 20))
  expect(stage.quality).toBe(start)
  expect(stage.stats.refreshMs).toBeCloseTo(FAST)
})

test.each([20, 1000 / 30, 70])('a machine slowed to %f ms frames still drops', (ms) => {
  vi.spyOn(performance, 'now').mockReturnValue(0)
  stage['last'] = 0
  frames(repeat(FAST, 3))
  frames(repeat(ms, 12))
  expect(stage.quality).toBe('low')
})

test('an estimate that came out too fast rises again', () => {
  vi.spyOn(performance, 'now').mockReturnValue(0)
  stage['last'] = 0
  frames(repeat(4, 2))
  expect(stage.stats.refreshMs).toBeCloseTo(4)
  frames(repeat(FAST, 17))
  expect(stage.stats.refreshMs).toBeCloseTo(FAST)
})

const blend = { name: 'bass_swap', tier: 'clean', progress: 0.7 } as const
test('joins a blend without a start event using next_up', () => {
  client.store.setState({ nextUp: next })
  sample(35600, { transition: blend, crossfade: 0.7 })
  expect(stage.look.live.trackId).toBe(b.track.id)
})
test('holds an unknown target then quickly blends on now_playing', () => {
  sample(35600, { transition: blend, crossfade: 0.7 })
  expect(stage.look.live.trackId).toBe(a.track.id)
  client.store.setState({ nowPlaying: b })
  draw(35800, 0.2)
  expect(stage.look.t).toBeCloseTo(0.5)
  draw(36000, 0.2)
  expect(stage.look.t).toBe(1)
})
test('a track that turns up late in a blend glides in and stays', () => {
  phase('start', 35_000, 'bass_swap')
  sample(35_000, { transition: { ...blend, progress: 0 } })
  sample(35_600, { transition: { ...blend, progress: 0.5 }, crossfade: 0.5 })
  expect(stage.look.to.trackId).toBe(a.track.id)
  client.store.setState({ nowPlaying: b })
  sample(35_620, { transition: { ...blend, progress: 0.5 }, crossfade: 0.5 }, 0.2)
  expect(stage.look.t).toBeCloseTo(0.5)
  phase('end', 35_640, 'bass_swap')
  sample(35_640, { transition: { ...blend, progress: 0.55 }, crossfade: 0.55 }, 0)
  expect(stage.look.t).toBeCloseTo(0.5)
  sample(35_660, {}, 0.2)
  expect(stage.look.t).toBe(1)
})
test.each([
  ['a', 0.7],
  ['b', 0.3]
] as const)(
  'a blend from deck %s follows the crossfade even after now_playing moves on',
  (deck, crossfade) => {
    client.store.setState({ nowPlaying: { ...a, deck }, nextUp: next })
    sample(35_600, { crossfade })
    expect(stage.look.live.trackId).toBe(b.track.id)
    client.store.setState({ nowPlaying: { ...b, deck: deck === 'a' ? 'b' : 'a' } })
    sample(35_620, { crossfade })
    expect(stage.look.t).toBe(1)
  }
)
test('joining a hard cut never guesses its moment', () => {
  client.store.setState({ nextUp: next })
  sample(35_600, { transition: { ...blend, name: 'drop_on_1' }, crossfade: 0.7 })
  expect(stage.look.live.trackId).toBe(a.track.id)
  expect(stage.orb.uniforms.uFlash.value).toBe(0)
})
test('silence ignores beats and onsets', () => {
  sample(1980, { rms: 0 })
  sample(2000, { rms: 0, onset: 1 })
  expect(stage.orb.uniforms.uPunch.value).toBe(0)
  expect(stage['beatGlow']).toBe(0)
  expect(stage.orb.uniforms.uRipple.value.every((v) => v.w === 0)).toBe(true)
})
test.each([30, 60, 180])('first downbeat frame reaches full punch at %i fps', (fps) => {
  sample(1980)
  sample(2000, {}, 1 / fps)
  expect(stage.orb.uniforms.uPunch.value).toBe(0.04)
  expect(stage['beatGlow']).toBe(0.35)
})

test('context loss suspends frames and discards invalid queries before resume', () => {
  const canvas = stage['renderer'].domElement
  const gl = stage['renderer'].getContext() as WebGL2RenderingContext
  const ext = vi.spyOn(gl, 'getExtension')
  vi.spyOn(stage['renderer'], 'getContext').mockReturnValue(gl)
  canvas.dispatchEvent(new Event('webglcontextlost', { cancelable: true }))
  expect.soft(cancelAnimationFrame).toHaveBeenCalledWith(42)
  canvas.dispatchEvent(new Event('webglcontextrestored'))
  expect.soft(ext).toHaveBeenCalledWith('EXT_disjoint_timer_query_webgl2')
  expect(requestAnimationFrame).toHaveBeenCalledTimes(2)
})

test('GPU timing resumes after a restored context, past queries that never finish', () => {
  const stage_ = stage
  const canvas = stage_['renderer'].domElement
  let lost = false
  const dead = new Set<object>()
  const gl = {
    getExtension: () => ({ TIME_ELAPSED_EXT: 1, GPU_DISJOINT_EXT: 2 }),
    getContextAttributes: () => ({ alpha: false }),
    getParameter: () => false,
    createQuery: () => {
      const query = {}
      if (lost) dead.add(query)
      return query
    },
    beginQuery() {},
    endQuery() {},
    deleteQuery() {},
    QUERY_RESULT_AVAILABLE: 3,
    QUERY_RESULT: 4,
    getQueryParameter: (query: object, what: number) => (what === 3 ? !dead.has(query) : 3e6)
  } as unknown as WebGL2RenderingContext
  vi.spyOn(stage_['renderer'], 'getContext').mockReturnValue(gl)
  const run = (from: number) => {
    for (let i = 1; i <= 20; i++) stage_['tick'](performance.now() + from + i * 6)
  }
  canvas.dispatchEvent(new Event('webglcontextrestored'))
  lost = true
  run(0)
  expect(stage_['timer'].ms).toBeNull()
  canvas.dispatchEvent(new Event('webglcontextlost', { cancelable: true }))
  lost = false
  canvas.dispatchEvent(new Event('webglcontextrestored'))
  run(1000)
  expect(stage_['timer'].ms).toBeCloseTo(3)
})

test('Job I can schedule effects, add passes and share replacement geometry', () => {
  stage.dispose()
  const hit = vi.fn()
  const stop = registerVizEffect((ctx) => {
    const ghost = ctx.orb.shell({})
    ctx.scene.add(ghost.group)
    const pass = new Pass()
    const remove = ctx.addPass(pass)
    const off = vizBus.on((e) => {
      if (e.type === 'fx') ctx.at(e.at_ms, hit)
    })
    return {
      frame(ctx) {
        ctx.mod.size = 0.2
        expect(ghost.group.children[0]).toHaveProperty(
          'geometry',
          (ctx.orb.group.children[0] as Mesh).geometry
        )
      },
      dispose() {
        off()
        remove()
        ghost.dispose()
      }
    }
  })
  try {
    stage = new VizStage(document.createElement('div'), client)
  } finally {
    stop()
  }
  stage.setOptions({ quality: 'medium' })
  vizBus.emit({ type: 'fx', name: 'echo', duration_ms: 50, at_ms: 100, params: {} })
  draw(100)
  expect(hit).toHaveBeenCalledOnce()
  expect(stage.orb.uniforms.uBass.value).toBeGreaterThan(0.19)
})

// The engine sends now_playing at the peak, so an interruption can leave the blend with nothing driving it.
const at = (progress: number, name = 'bass_swap'): Partial<TelemetryEvent> => ({
  transition: { name, tier: 'clean', progress },
  crossfade: progress
})
test.each<[string, () => void]>([
  [
    'hidden from 20% until after the end',
    () => {
      phase('start', 1000, 'bass_swap')
      sample(1000, at(0))
      sample(2600, at(0.2))
      hide(true)
      client.store.setState({ nowPlaying: b })
      phase('end', 9000, 'bass_swap')
      hide(false)
    }
  ],
  [
    'a hard cut hidden from start until after the peak',
    () => {
      phase('start', 1000)
      sample(1000, at(0, 'drop_on_1'))
      hide(true)
      phase('peak', 3000)
      client.store.setState({ nowPlaying: b })
      phase('end', 3000)
      hide(false)
    }
  ],
  [
    'hidden briefly at 50%',
    () => {
      phase('start', 1000, 'bass_swap')
      sample(1000, at(0))
      sample(5000, at(0.5))
      client.store.setState({ nowPlaying: b })
      hide(true)
      hide(false)
    }
  ],
  [
    'reconnected at 45%',
    () => {
      phase('start', 1000, 'bass_swap')
      sample(1000, at(0))
      sample(5000, at(0.45))
      client.store.setState({ nowPlaying: b })
      client.store.setState({ status: 'offline' })
      client.store.setState({ status: 'online' })
      client.store.setState({ nowPlaying: { ...b } })
    }
  ]
])('an interrupted transition still reaches the next look: %s', (_, interrupt) => {
  client.store.setState({ nextUp: next })
  interrupt()
  for (let i = 0; i < 120; i++) sample(12000 + i * 16.667, { crossfade: 1 })
  expect(stage.look.live.trackId).toBe(b.track.id)
  expect(stage.look.t).toBe(1)
})
