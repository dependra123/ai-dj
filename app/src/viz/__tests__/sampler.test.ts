import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { expect, test } from 'vitest'
import type { TelemetryEvent } from '../../shared/contracts'
import { TelemetrySampler } from '../sampler'

const fixture = readFileSync(
  resolve(import.meta.dirname, '../../../../contracts/fixtures/telemetry_120bpm.jsonl'),
  'utf8'
)
  .trim()
  .split('\n')
  .map((line) => JSON.parse(line) as TelemetryEvent)

/** Play the fixture at a frame rate, with samples arriving `leadMs` before they are heard. */
function play(fps: number, endMs: number, leadMs = 40, startMs = 105) {
  const sampler = new TelemetrySampler()
  const step = 1000 / fps
  const beats: { ms: number; down: boolean; phrase: boolean }[] = []
  const onsets: number[] = []
  let turned = 0
  for (let ms = startMs; ms < endMs; ms += step) {
    const heard = fixture.filter((s) => s.engine_ms <= ms + leadMs).slice(-64)
    const frame = sampler.at(heard, ms, step / 1000)
    if (frame.beat) beats.push({ ms, down: frame.downbeat, phrase: frame.phrase })
    if (frame.onset) onsets.push(ms)
    turned += frame.beatDelta
  }
  return { beats, onsets, turned }
}

test.each([180, 144, 60, 37])('at %i fps every beat lands on the first frame after the click', (fps) => {
  const { beats, onsets } = play(fps, 8200)
  expect(beats).toHaveLength(16)
  beats.forEach(({ ms, down }, i) => {
    const late = ms - (i + 1) * 500
    expect(late).toBeGreaterThanOrEqual(-0.1)
    expect(late).toBeLessThanOrEqual(1000 / fps + 0.1)
    expect(down).toBe((i + 1) % 4 === 0)
  })
  expect(onsets.length).toBeGreaterThanOrEqual(16)
})

test.each([40, -30])('only the first beat of a phrase is a phrase start, samples %i ms early', (leadMs) => {
  const { beats } = play(60, 17_900, leadMs)
  expect(beats).toHaveLength(35)
  expect(beats.flatMap(({ phrase }, i) => (phrase ? [i + 1] : []))).toEqual([32])
})

test('beats stay on time when telemetry arrives after the sound', () => {
  const { beats } = play(144, 4200, -30)
  expect(beats).toHaveLength(8)
  beats.forEach(({ ms, down }, i) => {
    expect(ms - (i + 1) * 500).toBeLessThanOrEqual(7.1)
    expect(down).toBe((i + 1) % 4 === 0)
  })
})

test('interpolates between samples and goes quiet when they stop', () => {
  const sampler = new TelemetrySampler()
  const [a, b] = [fixture[0]!, fixture[1]!]
  const frame = sampler.at([a, b], (a.engine_ms + b.engine_ms) / 2, 0.007)
  expect(frame.bass).toBeCloseTo((a.bass + b.bass) / 2)
  expect(frame.live).toBe(true)
  expect(sampler.at([a, b], b.engine_ms + 400, 0.007)).toMatchObject({ live: false, bass: 0, rms: 0 })
  expect(sampler.at([], null, 0.007).live).toBe(false)
})

test('picks up again after the engine clock restarts', () => {
  const sampler = new TelemetrySampler()
  sampler.at(fixture.slice(3000, 3060), fixture[3050]!.engine_ms, 0.007)
  expect(sampler.at(fixture.slice(0, 40), 505, 0.007)).toMatchObject({ live: true, beatIndex: 1, onset: 1 })
})

test('never plays future samples or interpolates over a dropout', () => {
  const s = new TelemetrySampler()
  const history = [fixture[0]!, fixture[60]!]
  expect.soft(s.at(history, -40, 0.01).live).toBe(false)
  expect(s.at(history, 960, 0.01)).toMatchObject({ live: false, rms: 0, onset: 0 })
  expect(s.at(history, 1000, 0.01).onset).toBe(1)
})
test('a restart forgets the previous rising edge', () => {
  const s = new TelemetrySampler()
  s.at([fixture[60]!], 1000, 0.01)
  s.at([], null, 0.01)
  expect(s.at([fixture[0]!], 0, 0.01).onset).toBe(1)
})
test('bad levels, timestamps and tempo cannot poison later frames', () => {
  const s = new TelemetrySampler()
  const bad = { ...fixture[0]!, bass: NaN, high: 9, mid: -1, bpm: Infinity, onset: NaN }
  bad.bands = [...bad.bands]
  bad.bands[0] = Infinity
  const f = s.at([bad], 0, 0.01)
  expect.soft(f.bass).toBe(0)
  expect.soft(f.mid).toBe(0)
  expect.soft(f.high).toBe(1)
  expect.soft(f.bands[0]).toBe(0)
  expect.soft(Number.isFinite(f.beatDelta)).toBe(true)
  expect(s.at([{ ...bad, engine_ms: Infinity }], 1, 0.01).live).toBe(false)
  expect(s.at([fixture[1]!], 17, 0.01).bass).toBeCloseTo(fixture[1]!.bass)
})
