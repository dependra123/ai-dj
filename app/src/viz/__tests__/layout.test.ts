import { expect, test } from 'vitest'
import { placeOrb } from '../layout'

test('the orb sits between the panels and fills the window without them', () => {
  const { share, lift } = placeOrb(1600, 960, false)
  const radius = (share * 960) / 2
  const centre = 480 - lift
  // Panels cover 0..200 and 680..960. Only the tips may tuck behind them.
  expect(centre - radius).toBeGreaterThan(170)
  expect(centre + radius).toBeLessThan(710)
  expect(placeOrb(1600, 960, true)).toEqual({ share: 0.65, lift: 0 })
  expect(placeOrb(1100, 700, false).share).toBe(0.42)
  expect(placeOrb(500, 1000, true).share).toBeCloseTo(0.325)
})
