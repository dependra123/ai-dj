import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { EffectComposer, Pass } from 'postprocessing'
import type { Mesh, ShaderMaterial, Vector2 } from 'three'
import type { FxEvent, NextUpEvent, NowPlayingEvent, TelemetryEvent } from '../../../shared/contracts'
import { EngineClient } from '../../../shared/engine-client'
import one from '../../../../../contracts/fixtures/now_playing_1.json'
import two from '../../../../../contracts/fixtures/now_playing_2.json'
import { vizBus } from '../../bus'
import { Director, LIGHT } from '../director'
import { Pulses } from '../pulses'
import { VizStage } from '../../stage'
import '..'

// The real stage and effects, without a GPU.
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
const b = two as NowPlayingEvent
const next: NextUpEvent = {
  type: 'next_up',
  track: b.track,
  palette: b.palette,
  starts_in_s: 1,
  transition: {
    from_id: a.track.id,
    to_id: b.track.id,
    tier: 'wild',
    transition: 'double_drop',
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
let still = false
let clock = 0

const passes = () => (stage['composer'] as unknown as { passes: Pass[] }).passes
const pass = (name: string) => passes().find((p) => p.name === name)!

/** Draw one 60 Hz frame at engine time `ms`, with telemetry covering it. */
function draw(ms: number, data: Partial<TelemetryEvent> = {}) {
  client.history.push({
    type: 'telemetry',
    engine_ms: ms,
    audible_at_ms: ms + 40,
    bands: Array(16).fill(0) as TelemetryEvent['bands'],
    bass: 0,
    mid: 0,
    high: 0,
    rms: 0.5,
    energy: 0.5,
    onset: 0,
    bpm: 120,
    crossfade: 0,
    transition: null,
    beat: {
      index: Math.floor(ms / 500),
      phase: (ms % 500) / 500,
      bar_phase: (ms % 2000) / 2000,
      is_downbeat: ms % 2000 < 17,
      is_phrase: ms % 16_000 < 17
    },
    ...data
  })
  stage['update'](1 / 60, ms)
  clock = ms
}
/** Draw every frame up to `ms`. */
function play(ms: number, data: Partial<TelemetryEvent> = {}) {
  while (clock + 17 < ms) draw(clock + 1000 / 60, data)
  draw(ms, data)
}
const fx = (name: FxEvent['name'], at_ms: number, duration_ms = 1000, params: FxEvent['params'] = {}) =>
  vizBus.emit({ type: 'fx', name, at_ms, duration_ms, params })
const move = (name: string, phase: 'start' | 'peak' | 'end', starts_at_ms: number) =>
  vizBus.emit({
    type: 'transition',
    phase,
    name,
    starts_at_ms,
    tier: 'wild',
    bars: 4,
    from_id: a.track.id,
    to_id: b.track.id
  })

/** Everything an effect can leave behind. */
function picture() {
  const u = stage.orb.uniforms
  const shown = stage.scene.children.flatMap((child) => (child.visible ? [child] : []))
  return {
    objects: shown.length,
    dissolve: u.uDissolve.value,
    wipe: u.uWipe.value,
    shift: Math.abs(stage.orb.group.position.x),
    scale: stage.particles.points.scale.x,
    trail: pass('TrailPass').enabled,
    glitch: pass('GlitchPass').enabled,
    time: stage.mod.time,
    spin: stage.mod.spin,
    width: stage.mod.lineWidth,
    fill: stage.mod.fillGain
  }
}
let rest: ReturnType<typeof picture>

beforeEach(() => {
  hidden = still = false
  clock = 0
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return still
    }
  }))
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
  client.store.setState({ status: 'online', nowPlaying: a, nextUp: next })
  const host = document.createElement('div')
  Object.defineProperties(host, { clientWidth: { value: 640 }, clientHeight: { value: 480 } })
  stage = new VizStage(host, client)
  stage.look.update(2)
  play(1000)
  rest = picture()
})
afterEach(() => {
  stage.dispose()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const NAMES: FxEvent['name'][] = [
  'backspin',
  'brake',
  'stutter',
  'echo',
  'riser',
  'impact',
  'tag',
  'ai_bridge',
  'go_crazy'
]

test.each(NAMES)('%s shows on its first audible frame and leaves nothing behind', (name) => {
  fx(name, 1500)
  play(1490)
  expect(picture()).toEqual(rest)
  draw(1501)
  draw(1518)
  const during = { ...picture(), punch: stage.mod.punch, gain: stage.mod.lineGain }
  expect(during).not.toEqual({ ...rest, punch: 0, gain: 1 })
  expect(window.__vizfx!.starts).toEqual([{ name, lateMs: 1 }])
  play(8000)
  expect(picture()).toEqual(rest)
})

test('drop, filter and unknown names draw nothing', () => {
  fx('drop', 1100)
  fx('filter', 1100)
  fx('horn' as FxEvent['name'], 1100)
  play(1200)
  expect(picture()).toEqual(rest)
})

test.each(['disconnect', 'clock restart', 'silence'])('%s ends a running effect', (how) => {
  fx('ai_bridge', 1100, 8000)
  fx('go_crazy', 1100)
  play(2000)
  expect(picture().dissolve).toBeGreaterThan(0)
  if (how === 'disconnect') {
    client.store.setState({ status: 'offline' })
    draw(2020)
  } else if (how === 'clock restart') {
    client.history.length = 0
    draw(100)
  } else {
    client.history.length = 0
    for (let ms = 2020; ms < 3200; ms += 1000 / 60) stage['update'](1 / 60, ms)
  }
  expect(picture()).toEqual(rest)
})

test.each(NAMES)('%s that ran out while the window was hidden does not show on waking', (name) => {
  fx(name, 1100)
  play(1150)
  hidden = true
  document.dispatchEvent(new Event('visibilitychange'))
  hidden = false
  document.dispatchEvent(new Event('visibilitychange'))
  clock = 20_000
  draw(20_000)
  expect(picture()).toEqual(rest)
  expect(stage.mod.punch).toBe(0)
  expect(stage.mod.flash).toBeLessThan(0.01)
})

test('reduced motion shows no effects', () => {
  still = true
  for (const name of NAMES) fx(name, 1100)
  move('double_drop', 'start', 1100)
  play(1300)
  expect(picture()).toEqual(rest)
})

test('a stutter winds motion back once per roll', () => {
  fx('stutter', 1100, 1000, { beats: 0.5 })
  const times: number[] = []
  while (clock < 2090) {
    draw(clock + 1000 / 60)
    times.push(stage.mod.time)
  }
  expect(times.filter((time) => time < 0)).toHaveLength(3)
})

test('a brake holds through silence until the drop', () => {
  fx('brake', 1100, 500)
  play(1700, { rms: 0 })
  expect(stage.mod.time).toBe(0)
  fx('drop', 1800)
  play(1810, { rms: 0 })
  expect(stage.mod.flash).toBeGreaterThan(0.5)
})

test('an AI bridge reforms on the downbeat after it ends', () => {
  fx('ai_bridge', 1100, 1500)
  play(3000)
  expect(picture().dissolve).toBeGreaterThan(0.9)
  play(3990)
  expect(picture().dissolve).toBeGreaterThan(0.9)
  play(4200)
  expect(picture().dissolve).toBe(0)
})

test('a backspin ends by snapping to the incoming palette', () => {
  move('bass_swap', 'start', 1050)
  fx('backspin', 1100, 500)
  play(1550)
  expect(stage.look.t).toBeLessThan(1)
  expect(stage.mod.spin).toBeLessThan(0)
  play(1620)
  expect(stage.look.t).toBe(1)
  expect(stage.look.live.trackId).toBe(b.track.id)
})

test('the acapella creeps the incoming palette in and hands over at the end', () => {
  const before = stage.look.live.lab.core[0]
  move('acapella_over_beat', 'start', 1100)
  play(5000, { transition: { name: 'acapella_over_beat', tier: 'wild', progress: 0.6 } })
  expect(picture().wipe).toBeGreaterThan(0.3)
  expect(picture().wipe).toBeLessThan(0.7)
  expect(picture().fill).toBeLessThan(0.3)
  // The stage would have blended by now; the move holds the old colours under the wipe.
  expect(stage.look.live.lab.core[0]).toBeCloseTo(before)
  move('acapella_over_beat', 'end', 5100)
  play(5700)
  expect(picture()).toEqual(rest)
})

/** What the real engine sends while paused: silence and a stopped beat, on a clock that runs on. */
function pause(untilMs: number, data: Partial<TelemetryEvent> = {}) {
  const beat = client.history.at(-1)!.beat
  play(untilMs, { rms: 0, beat, ...data })
}
/** Draw up to `ms`, noting something after every frame. */
function watch<T>(ms: number, read: () => T, data: Partial<TelemetryEvent> = {}) {
  const seen: { at: number; value: T }[] = []
  while (clock + 1 < ms) {
    draw(Math.min(ms, clock + 1000 / 60), data)
    seen.push({ at: clock, value: read() })
  }
  return seen
}

// Job H's double_drop lands 16, 24 or 32 beats after the transition starts.
test.each([16, 24, 32])('a double drop holds until its peak %i beats in, then splits', (beats) => {
  const peak = 1100 + beats * 500
  const before = stage.look.live.lab.core[0]
  const during = { transition: { name: 'double_drop', tier: 'wild', progress: 0.6 } } as const
  move('double_drop', 'start', 1100)
  play(peak - 3000, during)
  move('double_drop', 'peak', peak)
  const early = watch(peak - 1, () => [picture().shift, stage.mod.flash], during)
  expect(Math.max(...early.flatMap((frame) => frame.value))).toBe(0)
  expect(stage.look.live.lab.core[0]).toBeCloseTo(before)
  const hit = watch(peak + 200, () => stage.mod.flash, during).find((frame) => frame.value > 0)!
  expect(hit.at - peak).toBeGreaterThanOrEqual(0)
  expect(hit.at - peak).toBeLessThan(17)
  const split = picture().shift
  expect(split).toBeGreaterThan(0.3)
  play(peak + 2000, during)
  expect(picture().shift).toBeLessThan(split)
  move('double_drop', 'end', peak + 4000)
  play(peak + 6000)
  expect(picture()).toEqual(rest)
})

test('a double drop whose peak arrives late joins the merge where it should be', () => {
  move('double_drop', 'start', 1100)
  play(9400)
  expect(picture().shift).toBe(0)
  move('double_drop', 'peak', 9100)
  draw(9417)
  expect(picture().shift).toBeGreaterThan(0.3)
  play(14_000)
  expect(picture()).toEqual(rest)
})

test.each(['an end event', 'nothing'])('a double drop with no peak never splits, ended by %s', (how) => {
  move('double_drop', 'start', 1100)
  if (how === 'an end event') move('double_drop', 'end', 17_000)
  const shifts = watch(40_000, () => picture().shift)
  expect(Math.max(...shifts.map((frame) => frame.value))).toBe(0)
  expect(picture()).toEqual(rest)
})

// vinyl_brake: a 1.75 beat brake, and the new song lands at 2 beats.
test('a brake in a transition slams on its peak, not on sound left over', () => {
  move('vinyl_brake', 'start', 1100)
  fx('brake', 1100, 875)
  move('vinyl_brake', 'peak', 2100)
  const hit = watch(2300, () => stage.mod.flash).find((frame) => frame.value > 0.1)!
  expect(hit.at - 2100).toBeGreaterThanOrEqual(0)
  expect(hit.at - 2100).toBeLessThan(17)
})

test('a brake whose peak never comes slams after a bar', () => {
  move('vinyl_brake', 'start', 1100)
  fx('brake', 1100, 875)
  const hit = watch(4500, () => stage.mod.flash).find((frame) => frame.value > 0.1)!
  expect(hit.at).toBeGreaterThanOrEqual(1100 + 875 + 2000)
})

test('a brake with no transition still slams when the sound comes back', () => {
  fx('brake', 1100, 875)
  play(1970, { rms: 0 })
  expect(stage.mod.flash).toBe(0)
  play(2000)
  expect(stage.mod.flash).toBeGreaterThan(0.1)
})

test('a pause holds a riser: no building, no flash, and it carries on afterwards', () => {
  fx('riser', 1100, 4000)
  play(4000)
  pause(4100)
  const held = picture()
  const paused = watch(44_000, () => [stage.mod.lineGain, stage.mod.flash, stage.mod.spin], {
    rms: 0,
    beat: client.history.at(-1)!.beat
  })
  const gains = paused.map((frame) => frame.value[0]!)
  expect(Math.max(...gains) - Math.min(...gains)).toBeLessThan(0.02)
  expect(Math.max(...paused.map((frame) => frame.value[1]!))).toBe(0)
  expect(picture().width).toBeCloseTo(held.width, 2)
  // About 1 s of build was left when it paused.
  const hit = watch(46_000, () => stage.mod.flash).find((frame) => frame.value > 0.1)!
  expect(hit.at).toBeGreaterThan(44_800)
  expect(hit.at).toBeLessThan(45_200)
})

test('an acapella wipe is still there after a 40 s pause', () => {
  const during = { transition: { name: 'acapella_over_beat', tier: 'wild', progress: 0.4 } } as const
  move('acapella_over_beat', 'start', 1100)
  play(5000, during)
  const wipe = picture().wipe
  pause(45_000, during)
  expect(picture().wipe).toBeCloseTo(wipe, 2)
  play(46_000, during)
  expect(picture().wipe).toBeCloseTo(wipe, 1)
})

test('a silent gap before the drop does not delay the split', () => {
  const still = { index: 7, phase: 0.9, bar_phase: 0.97, is_downbeat: false, is_phrase: false }
  const during = (progress: number) => ({
    transition: { name: 'double_drop', tier: 'wild' as const, progress }
  })
  play(1000)
  move('double_drop', 'start', 1000)
  play(3500, during(0.4))
  let split = 0
  for (let ms = 3500; ms < 4200; ms += 1000 / 60) {
    if (ms > 3900 && ms < 3917) move('double_drop', 'peak', 4000)
    draw(ms, { ...during(0.4 + ms / 100_000), ...(ms < 4000 ? { rms: 0, beat: still } : {}) })
    if (!split && stage.mod.flash > 0) split = ms
  }
  expect(split).toBeGreaterThanOrEqual(4000)
  expect(split).toBeLessThan(4020)
})

test('a riser that ended while the window was hidden does not come back in a pause', () => {
  play(1000)
  fx('riser', 1100, 1000)
  play(1500)
  const beat = { index: 120, phase: 0.2, bar_phase: 0.05, is_downbeat: true, is_phrase: false }
  const quiet = { rms: 0, beat }
  draw(61_000, quiet)
  pause(61_500)
  expect(stage.mod.lineGain).toBe(1)
  play(63_000)
  expect(stage.mod.flash).toBe(0)
})

test('a quiet passage with a moving beat is not a pause', () => {
  fx('riser', 1100, 4000)
  play(2000, { rms: 0 })
  const early = stage.mod.lineGain
  play(4900, { rms: 0 })
  expect(stage.mod.lineGain).toBeGreaterThan(early + 0.5)
})

/** The light each effect adds. A jump up in any of them is a brightness pulse. */
function lights() {
  const gain = (object: unknown) => {
    const { visible, material } = object as Mesh<never, ShaderMaterial>
    return visible ? (material.uniforms.uGain!.value as number) : 0
  }
  const shells = stage.scene.children
    .filter((child) => child.type === 'Group' && child !== stage.orb.group)
    .map((group) => (group.visible ? gain({ ...group.children[0], visible: true }) : 0))
  const ring = stage.scene.children.find(
    (child) => (child as Mesh).geometry?.type === 'SphereGeometry' && child.renderOrder === 0
  )
  return [stage.mod.flash, stage.mod.lineGain, ...shells, ring ? gain(ring) : 0]
}
/** Most pulses starting within any one second. */
function busiest(frames: { at: number; value: number[] }[]) {
  const onsets: number[] = []
  frames.forEach((frame, i) => {
    const before = frames[i - 1]?.value
    if (before && frame.value.some((light, n) => light - before[n]! > 0.2)) onsets.push(frame.at)
  })
  return Math.max(0, ...onsets.map((at) => onsets.filter((o) => o >= at && o < at + 1000).length))
}

test('a fast stutter rewinds on every roll but flashes at most 3 times a second', () => {
  // 150 BPM at half a beat is 5 rolls a second.
  play(1090, { bpm: 150 })
  fx('stutter', 1100, 3000, { beats: 0.5 })
  const frames = watch(4100, () => [stage.mod.lineGain, stage.mod.time], { bpm: 150 })
  expect(frames.filter((frame) => frame.value[1]! < 0)).toHaveLength(14)
  const strobes = busiest(frames.map(({ at, value }) => ({ at, value: [value[0]!] })))
  expect(strobes).toBeGreaterThan(0)
  expect(strobes).toBeLessThanOrEqual(3)
})

test('all effects together pulse at most 3 times a second', () => {
  play(1090, { bpm: 150 })
  fx('stutter', 1100, 4000, { beats: 0.25 })
  fx('echo', 1150, 4000, { beats: 0.25, feedback: 1 })
  fx('impact', 1400)
  fx('tag', 1700)
  fx('brake', 2000, 300)
  fx('riser', 2100, 800)
  fx('impact', 3300)
  move('double_drop', 'start', 1100)
  move('double_drop', 'peak', 3500)
  const count = busiest(watch(6000, lights, { bpm: 150 }))
  expect(count).toBeGreaterThan(1)
  expect(count).toBeLessThanOrEqual(3)
})

test('the pulse gate never lets a fourth into a second, in any order', () => {
  const gate = new Pulses()
  const lit: number[] = []
  for (let i = 0; i < 400; i++) {
    const at = (i * 7919) % 20_000
    if (gate.allow(`${i}`, at)) lit.push(at)
  }
  for (const at of lit) {
    const near = lit.filter((o) => o >= at && o < at + 1000).sort((x, y) => x - y)
    // Onsets within 20 ms of each other look like one.
    expect(near.filter((o, n) => n === 0 || o - near[n - 1]! >= 20).length).toBeLessThanOrEqual(3)
  }
})

test('stacked effects stay within the light limits', () => {
  fx('ai_bridge', 1100, 8000)
  fx('brake', 2000, 500)
  const dark = watch(2900, () => ({ ...stage.mod }), { rms: 0 }).at(-1)!.value
  expect(dark.lineGain).toBeGreaterThanOrEqual(LIGHT.lineGain[0])
  expect(dark.bloom).toBeGreaterThanOrEqual(LIGHT.bloom[0])
  expect(dark.exposure).toBeGreaterThanOrEqual(LIGHT.exposure[0])
  play(20_000)
  fx('riser', 20_100, 2000)
  fx('stutter', 22_000, 500)
  fx('backspin', 20_500, 2000)
  const bright = watch(22_300, () => ({ ...stage.mod }))
  expect(Math.max(...bright.map((f) => f.value.lineGain))).toBe(LIGHT.lineGain[1])
  expect(Math.max(...bright.map((f) => f.value.bloom))).toBeLessThanOrEqual(LIGHT.bloom[1])
})

test('the colours off the sphere ease over as an acapella ends, without a pop', () => {
  const during = { transition: { name: 'acapella_over_beat', tier: 'wild', progress: 1 } } as const
  const read = () => {
    const { glow, shadow, accent, core } = stage.look.live.lab
    return [...glow, ...shadow, ...accent, ...core]
  }
  const start = read()
  move('acapella_over_beat', 'start', 1100)
  // The move takes the outgoing colours on its first frame, before the stage starts to blend.
  play(1200, { transition: { ...during.transition, progress: 0 } })
  play(8000, during)
  expect(read()[0]).not.toBeCloseTo(stage.look.to.lab.glow[0], 3)
  move('acapella_over_beat', 'end', 9100)
  const frames = watch(9800, read)
  const end = frames.at(-1)!.value
  const travel = Math.max(...end.map((x, i) => Math.abs(x - start[i]!)))
  const step = Math.max(
    ...frames.slice(1).flatMap((f, n) => f.value.map((x, i) => Math.abs(x - frames[n]!.value[i]!)))
  )
  expect(travel).toBeGreaterThan(0.04)
  expect(step).toBeLessThan(travel * 0.2)
})

test('a restored graphics context warms the shaders again', () => {
  document.body.append(stage['host'])
  play(1100)
  expect(pass('GlitchPass').enabled).toBe(false)
  stage['renderer'].domElement.dispatchEvent(new Event('webglcontextrestored'))
  draw(1117)
  expect(pass('GlitchPass').enabled).toBe(true)
  draw(1134)
  expect(pass('GlitchPass').enabled).toBe(false)
  stage['host'].remove()
})

test('a move cut short by a skip lets go', () => {
  move('acapella_over_beat', 'start', 1100)
  play(3000, { transition: { name: 'acapella_over_beat', tier: 'wild', progress: 0.4 } })
  play(4400)
  expect(picture()).toEqual(rest)
})

test('disposing removes the passes and the bus listener', () => {
  const director = new Director(stage)
  const before = passes().length
  director.dispose()
  expect(passes()).toHaveLength(before - 2)
  fx('impact', 2000)
  expect(director['cues']).toHaveLength(0)
  // The mounted one too.
  stage['effects'].splice(0).forEach((effect) => effect.dispose?.())
  expect(passes().map((p) => p.name)).not.toContain('TrailPass')
  expect(passes().map((p) => p.name)).not.toContain('GlitchPass')
  expect(window.__vizfx).toBeUndefined()
})
