import { expect, test } from 'vitest'
import { hexToLab, labToHex } from '../color'
import { defaultLook, isHardCut, LookDirector, type Look } from '../look'

const red = (): Look => {
  const look = defaultLook()
  return {
    ...look,
    trackId: 'red',
    lab: { ...look.lab, core: hexToLab('#FE7854') },
    vibe: { ...look.vibe, warmth: 1 }
  }
}

test('a blend transition holds, glides in OKLab over the middle, then holds', () => {
  const look = new LookDirector()
  const start = hexToLab('#5FD6E6')
  look.begin(red())
  look.follow(0.35)
  expect(labToHex(look.update(0).lab.core)).toBe('#5FD6E6')
  look.follow(0.5)
  const middle = look.update(0)
  expect(middle.lab.core[1]).toBeCloseTo((start[1] + hexToLab('#FE7854')[1]) / 2)
  expect(middle.vibe.warmth).toBeCloseTo(0.55)
  look.follow(0.65)
  expect(labToHex(look.update(0).lab.core)).toBe('#FE7854')
})

test('a new target mid-blend starts from what is on screen', () => {
  const look = new LookDirector()
  look.begin(red())
  look.follow(0.5)
  const before = labToHex(look.update(0).lab.core)
  look.glide(defaultLook(), 1)
  expect(labToHex(look.update(0).lab.core)).toBe(before)
  for (let i = 0; i < 12; i++) look.update(0.1)
  expect(labToHex(look.live.lab.core)).toBe('#5FD6E6')
})

test('a cut lands in one frame', () => {
  const look = new LookDirector()
  look.begin(red())
  look.snap()
  expect(labToHex(look.update(0.005).lab.core)).toBe('#FE7854')
  expect(['drop_on_1', 'drop_on_4', 'tempo_jump'].every(isHardCut)).toBe(true)
  expect(['bass_swap', 'filter_fade', 'echo_out'].some(isHardCut)).toBe(false)
})
