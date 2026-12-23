import { StrictMode } from 'react'
import { cleanup, render } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { Visualizer } from '../Visualizer'

const stage = vi.hoisted(() => ({ built: 0, setOptions: vi.fn(), dispose: vi.fn() }))
vi.mock('../../shared/engine-client', () => ({ engineClient: () => ({}) }))
vi.mock('../stage', () => ({
  VizStage: class {
    setOptions = stage.setOptions
    dispose = stage.dispose
    constructor() {
      stage.built += 1
    }
  }
}))
afterEach(cleanup)

test('prop changes reach the running stage without rebuilding it', () => {
  const { rerender, unmount } = render(<Visualizer />)
  expect(stage.setOptions).toHaveBeenLastCalledWith({
    quality: 'auto',
    cover: true,
    reducedMotion: null,
    expanded: null
  })
  rerender(<Visualizer quality="Ultra" backgroundCover={false} reducedMotion expanded />)
  expect(stage.setOptions).toHaveBeenLastCalledWith({
    quality: 'ultra',
    cover: false,
    reducedMotion: true,
    expanded: true
  })
  expect(stage.built).toBe(1)
  expect(stage.dispose).not.toHaveBeenCalled()
  unmount()
  expect(stage.dispose).toHaveBeenCalledOnce()
})

test('StrictMode releases its development handle on unmount', () => {
  const { unmount } = render(
    <StrictMode>
      <Visualizer />
    </StrictMode>
  )
  expect(window.__viz).toBeDefined()
  unmount()
  expect(window.__viz).toBeUndefined()
})
