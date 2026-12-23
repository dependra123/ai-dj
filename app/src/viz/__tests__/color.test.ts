import { expect, test } from 'vitest'
import { contrastGuard, DEFAULT_PALETTE, hexToLab, labToHex, labToLinear } from '../color'

test('hex and OKLab convert both ways', () => {
  for (const hex of ['#5FD6E6', '#FE7854', '#1A0530', '#FFFFFF', '#000000'])
    expect(labToHex(hexToLab(hex))).toBe(hex)
  // The value the engine stores for the same colour in the fixtures.
  expect(DEFAULT_PALETTE.core[0]).toBeCloseTo(0.8143, 3)
  expect(DEFAULT_PALETTE.core[1]).toBeCloseTo(-0.0962, 3)
  expect(DEFAULT_PALETTE.core[2]).toBeCloseTo(-0.0497, 3)
})

test('the contrast guard lifts L, keeps the hue and stays in gamut', () => {
  const navy = hexToLab('#1B1BB0')
  const guarded = contrastGuard(navy)
  expect(guarded[0]).toBeCloseTo(0.72)
  expect(Math.atan2(guarded[2], guarded[1])).toBeCloseTo(Math.atan2(navy[2], navy[1]))
  labToLinear(guarded, { set: (...rgb) => rgb.forEach((c) => expect(c).toBeLessThanOrEqual(1.001)) })
  expect(contrastGuard(DEFAULT_PALETTE.edge)).toEqual(DEFAULT_PALETTE.edge)
})
