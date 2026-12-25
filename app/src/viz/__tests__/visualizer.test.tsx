import { StrictMode } from 'react'
import { cleanup, render, fireEvent } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { Visualizer } from '../Visualizer'
import { SmokeStage } from '../smoke/stage'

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
vi.mock('../smoke/stage', () => ({
  SmokeStage: class {
    toggleLyrics = vi.fn()
    materialMix = 0
    enableCenterRing = true
    static create() {
      return new this()
    }
    setOptions = stage.setOptions
    dispose = stage.dispose
  }
}))
afterEach(() => {
  cleanup()
  stage.built = 0
  vi.clearAllMocks()
  localStorage.removeItem('VIZ_MODE')
})
test('default mounts smoke', () => {
  render(<Visualizer />)
  expect(window.__viz).toBeUndefined()
  expect(stage.built).toBe(0)
})

test('mounts the orb when smoke cannot create float targets', () => {
  const create = vi.spyOn(SmokeStage, 'create').mockReturnValueOnce(null)
  render(<Visualizer />)
  expect(stage.built).toBe(1)
  create.mockRestore()
})

test('prop changes reach the running stage without rebuilding it', () => {
  localStorage.setItem('VIZ_MODE', 'orb')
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
  localStorage.setItem('VIZ_MODE', 'orb')
  const { unmount } = render(
    <StrictMode>
      <Visualizer />
    </StrictMode>
  )
  expect(window.__viz).toBeDefined()
  unmount()
  expect(window.__viz).toBeUndefined()
})

test('bare V remounts with options and cleans up', () => {
  const { unmount } = render(<Visualizer expanded />)
  fireEvent.keyDown(window, { code: 'KeyV', repeat: true })
  fireEvent.keyDown(window, { code: 'KeyV', altKey: true })
  expect(stage.built).toBe(0)
  fireEvent.keyDown(window, { code: 'KeyV' })
  expect(stage.dispose).toHaveBeenCalledOnce()
  expect(stage.setOptions).toHaveBeenLastCalledWith(expect.objectContaining({ expanded: true }))
  expect(window.__viz).toBeDefined()
  unmount()
  fireEvent.keyDown(window, { code: 'KeyV' })
  expect(localStorage.getItem('VIZ_MODE')).toBe('orb')
})

test('F, L and R ignore edits and modifiers and are disabled with V outside dev', () => {
  const create = vi.spyOn(SmokeStage, 'create')
  const { container } = render(<Visualizer />)
  const mounted = create.mock.results[0]!.value as SmokeStage
  const input = container.appendChild(document.createElement('input'))
  fireEvent.keyDown(input, { code: 'KeyF' })
  fireEvent.keyDown(window, { code: 'KeyF', shiftKey: true })
  expect(mounted.materialMix).toBe(0)
  for (const mix of [0.5, 1, 0]) {
    fireEvent.keyDown(window, { code: 'KeyF' })
    expect(mounted.materialMix).toBe(mix)
  }
  fireEvent.keyDown(input, { code: 'KeyL' })
  fireEvent.keyDown(window, { code: 'KeyR', shiftKey: true })
  expect(mounted.toggleLyrics).not.toHaveBeenCalled()
  expect(mounted.enableCenterRing).toBe(true)
  fireEvent.keyDown(window, { code: 'KeyL' })
  fireEvent.keyDown(window, { code: 'KeyR' })
  vi.stubEnv('DEV', false)
  try {
    for (const code of ['KeyF', 'KeyL', 'KeyR', 'KeyV']) fireEvent.keyDown(window, { code })
    expect(mounted.toggleLyrics).toHaveBeenCalledOnce()
    expect(mounted.materialMix).toBe(0)
    expect(mounted.enableCenterRing).toBe(false)
    expect(stage.built).toBe(0)
  } finally {
    vi.unstubAllEnvs()
    create.mockRestore()
  }
})
