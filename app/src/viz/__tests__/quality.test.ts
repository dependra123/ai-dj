import { expect, test } from 'vitest'
import { finestLevel, QualityGovernor, type Quality } from '../quality'
import { Follower } from '../smooth'

const BUDGET = 1000 / 144

/** Feed frames for a while and list the level changes. */
function run(governor: QualityGovernor, seconds: number, frameMs: number): Quality[] {
  const changes: Quality[] = []
  for (let t = 0; t < seconds * 1000; t += frameMs) {
    const level = governor.frame(frameMs, BUDGET)
    if (level) changes.push(level)
  }
  return changes
}

test('steps down one level at a time while frames run late', () => {
  const governor = new QualityGovernor('high')
  expect(run(governor, 1.4, 10)).toEqual([])
  expect(run(governor, 3, 10)).toEqual(['medium'])
  expect(run(governor, 30, 10)).toEqual(['low'])
})

test('a single hitch does not cost a level', () => {
  const governor = new QualityGovernor('high')
  run(governor, 2, BUDGET)
  expect(governor.frame(900, BUDGET)).toBeNull()
  expect(run(governor, 5, BUDGET)).toEqual([])
})

test('tries one level up after 30 calm seconds and waits longer when that fails', () => {
  const governor = new QualityGovernor('medium', 'high')
  expect(run(governor, 29, BUDGET)).toEqual([])
  expect(run(governor, 5, BUDGET)).toEqual(['high'])
  expect(run(governor, 2, 10)).toEqual(['medium'])
  expect(run(governor, 50, BUDGET)).toEqual([])
  expect(run(governor, 20, BUDGET)).toEqual(['high'])
})

test('auto never picks a mesh too fine to read as lines', () => {
  expect(finestLevel(460)).toBe('medium')
  expect(finestLevel(936)).toBe('high')
  expect(finestLevel(1404)).toBe('ultra')
  const governor = new QualityGovernor('medium', 'medium')
  expect(run(governor, 60, BUDGET)).toEqual([])
  expect(governor.setCeiling('high')).toBe('high')
  expect(governor.setCeiling('medium')).toBe('medium')
})

test('smoothing gives the same result at any frame rate', () => {
  const after = (fps: number) => {
    const follower = new Follower()
    for (let i = 0; i < fps; i++) follower.to(i < fps / 2 ? 1 : 0, 1 / fps)
    return follower.value
  }
  expect(after(180)).toBeCloseTo(after(60), 5)
})

test('followers recover from non-finite input and state', () => {
  const f = new Follower()
  f.to(NaN, 0.01)
  expect.soft(f.to(1, 0.1)).toBeGreaterThan(0.9)
  f.value = Infinity
  expect(f.to(1, 0.1)).toBeCloseTo(1, 2)
})
