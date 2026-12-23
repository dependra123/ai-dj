import { expect, test, vi } from 'vitest'
import { vizBus } from '../bus'

test('delivers events until unsubscribed', () => {
  const heard = vi.fn()
  const stop = vizBus.on(heard)
  const event = { type: 'fx', name: 'tag', at_ms: 0, duration_ms: 1, params: {} } as const
  vizBus.emit(event)
  stop()
  vizBus.emit(event)
  expect(heard).toHaveBeenCalledExactlyOnceWith(event)
})
