import { expect, test } from 'vitest'
import { config, modeFor } from '../smoke/config'
import { Cues } from '../smoke/cues'
import { reducedStep } from '../smoke/stage'
import { TelemetrySampler } from '../sampler'
import { SCRIPT } from '../events/script'
test('zero bypasses metal and the continuous blend precedes events and glyphs', () => {
  expect(passes.display).toMatch(
    /if\(materialMix>0\.\)\{[^}]*smoke=mix\(smoke,metal,materialMix\);\s*\}\s*if\(offset>0\.\).*if\(lyrics>0\.\)/s
  )
})

test('default smoke and conservative render settings', () => {
  expect([null, 'smoke', 'other', 'orb'].map(modeFor)).toEqual(['smoke', 'smoke', 'smoke', 'orb'])
  expect(config).toMatchObject({
    sim: [256, 144],
    dye: [960, 540],
    dtMax: 0.033,
    jacobi: 12,
    materialMix: 0,
    flash: false,
    flashMs: 20000,
    rimMs: 4000,
    offsetMs: 4000
  })
})
const frame = new TelemetrySampler().frame
test('FX wait for the audible clock', () => {
  const c = new Cues()
  for (const [name, , params] of SCRIPT)
    c.pending.push({ type: 'fx', name, params, at_ms: 500, duration_ms: 1000 })
  c.update(499, 10, frame, 0.016)
  expect(c.starts).toHaveLength(0)
  c.update(500, 11, frame, 0.016)
  expect(c.starts.map((s) => s.name)).toEqual(SCRIPT.map((s) => s[0]))
})
test('rim and offset have independent four second gates', () => {
  const c = new Cues()
  function fire(at_ms: number, name: 'impact' | 'go_crazy') {
    c.pending.push({ type: 'fx', name, params: {}, at_ms, duration_ms: 500 })
    return c.update(at_ms, at_ms, frame, 0.016).u
  }
  expect(fire(0, 'impact').white).toBeGreaterThan(0)
  expect(fire(100, 'go_crazy').offset).toBeGreaterThan(0)
  expect(fire(3999, 'impact').white).toBe(0)
  expect(fire(4000, 'impact').white).toBeGreaterThan(0)
  expect(fire(4001, 'go_crazy').offset).toBe(0)
  expect(fire(4100, 'go_crazy').offset).toBeGreaterThan(0)
})
test.each(['bass_swap', 'hard_cut', 'drop_on_1', 'tempo_jump', 'vinyl_brake', 'backspin'])(
  '%s shock dissipates for 200 ms',
  (name) => {
    const c = new Cues()
    c.pending.push({
      type: 'transition',
      name,
      phase: 'peak',
      starts_at_ms: 10,
      tier: 'wild',
      from_id: 'a',
      to_id: 'b',
      bars: 1
    })
    expect(c.update(209, 209, frame, 0.016).u.retain).toBe(0.85)
    expect(c.snapped).toBe(name !== 'bass_swap')
    expect(c.update(210, 210, frame, 0.016).u.retain).toBe(config.dissipation)
  }
)
test('opt-in inversion lasts three frames and observes the wall clock across resets', () => {
  const c = new Cues()
  c.flashEnabled = true
  const strong = { ...frame, energy: 1 }
  function drop(wall: number) {
    c.pending.push({ type: 'fx', name: 'drop', params: {}, at_ms: wall, duration_ms: 500 })
    return c.update(wall, wall, strong, 0.016).u.flash
  }
  expect(drop(0)).toBe(1)
  expect([16, 32, 48].map((t) => c.update(t, t, strong, 0.016).u.flash)).toEqual([1, 1, 0])
  c.reset()
  expect(drop(19999)).toBe(0)
  expect(drop(20000)).toBe(1)
})

test('standalone backspin expires without snapping', () => {
  const c = new Cues()
  c.pending.push({ type: 'fx', name: 'backspin', params: {}, at_ms: 0, duration_ms: 500 })
  c.update(0, 0, frame, 0.016)
  c.update(500, 500, frame, 0.016)
  expect(c.snapped).toBe(false)
})

test('late stutter saves before replaying', () => {
  const c = new Cues()
  c.pending.push({ type: 'fx', name: 'stutter', params: { beats: 0.5 }, at_ms: 0, duration_ms: 1000 })
  expect([550, 580, 750].map((t) => c.update(t, t, { ...frame, bpm: 120 }, 0.016).roll)).toEqual([0, -1, 1])
})

test.each([60, 180])('reduced motion settles after 0.6 seconds at %i fps', (fps) => {
  const { u } = new Cues().update(0, 0, frame, 0)
  u.ring = u.echo = u.tag = u.impact = 0.5
  let time = 0
  for (let i = 0; i < fps; i++) time += reducedStep(u, time, 1 / fps)
  expect(time).toBeCloseTo(0.6)
  expect(u).toMatchObject({ ring: 3, echo: 3, tag: 3, impact: 0 })
})

import { Sweep } from '../smoke/stage'
import { tone } from '../smoke/fluid'
import { DEFAULT_PALETTE, hexToLab } from '../color'
import { Vector3 } from 'three'
import { passes } from '../smoke/shaders'
test.each(['#030012', '#633013', '#999999'])('linear core %s', (hex) => {
  const lab = { ...DEFAULT_PALETTE, core: hexToLab(hex) }
  const v = tone('core', lab, new Vector3())
  expect(v.dot(new Vector3(0.2126, 0.7152, 0.0722))).toBeCloseTo(0.045, 4)
  expect(Math.max(...v.toArray())).toBeLessThanOrEqual(1)
})
test('missing palette, reversal, peak and ID share one clock', () => {
  const w = new Sweep(),
    a = DEFAULT_PALETTE,
    b = { ...a }
  w.update('a', true, a, null, 'b', 1, false, 0)
  expect(w.progress).toBe(0)
  w.update('a', true, a, b, 'b', 0.6, false, 1)
  expect(w.reverse).toBe(true)
  w.update('a', true, a, b, 'b', 0.8, false, 2)
  expect(w.progress).toBeCloseTo(0.2)
  w.update('a', true, a, b, 'b', 0.2, true, 3)
  w.update('b', false, b, null, '', 0, false, 228)
  expect(w.progress).toBeCloseTo(0.6)
  expect(w.reverse).toBe(true)
  w.update('b', false, b, null, '', 0, false, 453)
  expect(w.a).toBe(b)
})
test.each([false, true])('deck B %s waits for home and holds the completed blend', (deckB) => {
  const a = DEFAULT_PALETTE, b = { ...a }, next = { ...a }
  const w = new Sweep()
  const home = Number(deckB)
  for (const fader of [null, 1-home, 1-home, 0.6, home, home]) {
    w.update('a', deckB, a, b, 'b', fader, false, 0)
    expect(w.progress).toBe(0)
  }
  for (const cross of [0.4, 0.8, 1, 1]) {
    w.update('a', deckB, a, b, 'b', deckB ? 1-cross : cross, false, 10)
    expect(w.progress).toBeCloseTo(cross)
    expect(w.reverse).toBe(deckB)
  }
  w.update('b', !deckB, b, next, 'c', 1-home, false, 20)
  expect(w.progress).toBe(1)
  expect(w.b).toBe(b)
  w.update('b', !deckB, b, next, 'c', 1-home, false, 500)
  expect(w.a).toBe(b)
  expect(w.progress).toBe(0)
})

test('landing mid-blend keeps the third palette out until home', () => {
  const a = DEFAULT_PALETTE, b = { ...a }, next = { ...a }
  const w = new Sweep()
  w.update('a', false, a, null, '', 0, false, 0)
  w.update('a', false, a, null, '', 0.6, false, 10)
  expect(w.progress).toBe(0)
  w.update('a', false, a, b, 'b', 0.6, false, 15)
  w.update('b', true, b, next, 'c', 0.6, false, 20)
  w.update('b', true, b, next, 'c', 0.7, false, 500)
  expect(w.a).toBe(b)
  expect(w.progress).toBe(0)
  w.update('b', true, b, next, 'c', 0.98, false, 510)
  w.update('b', true, b, next, 'c', 0.5, false, 520)
  expect(w.progress).toBe(0.5)
})

test.each([720, 1080])('three hook rows clear panels at %ip', (height) => {
  const cap = height * config.hookCap
  const radius = cap / 2 + (cap / 0.7) * config.lineHeight +
    (3 * config.shadowBlurPx + config.strokePx) * height / 1080
  const center = height * config.stackedCenterY
  expect(center - radius).toBeGreaterThan(height * 0.2)
  expect(center + radius).toBeLessThan(height * 0.71)
})

test('qualified jets alternate and stale beats stay quiet', () => {
  const cues = new Cues(),
    strong = { ...frame, beat: true, bass: 1, energy: 1, live: true }
  const fire = (i: number, live = true) => cues.update(i, i, { ...strong, live }, 0.016).u.kick
  expect(fire(0, false)).toBe(0)
  expect([1, 2, 3, 4].map((i) => fire(i))).toEqual([0, 0, 0, 0.55])
  for (let i = 5; i < 8; i++) fire(i)
  expect(fire(8)).toBe(-0.55)
  cues.reset()
  expect(fire(9)).toBe(0)
})
test('display noise stays out of dye and dense limits stay in solver', () => {
  expect(passes.paint).not.toMatch(/hash|noise|dust/)
  expect(passes.display).toContain('dust')
  expect(passes.project).toContain('denseWeight(density(v))')
  expect(passes.curl).toContain('clamp')
})
