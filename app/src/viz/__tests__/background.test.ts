import { expect, test, vi } from 'vitest'
import { Background } from '../background'

test('an evicted cover cannot replace a newer load of the same path', async () => {
  const pending: ((url: string) => void)[] = []
  const bg = new Background(() => new Promise<string>((resolve) => pending.push(resolve)))
  vi.stubGlobal(
    'Image',
    class {
      naturalWidth = 128
      naturalHeight = 128
      async decode() {}
    }
  )
  vi.stubGlobal('URL', { revokeObjectURL: vi.fn() })
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    drawImage() {}
  } as unknown as CanvasRenderingContext2D)
  try {
    bg.setCovers('A', 'B', 1)
    bg.setCovers('B', 'C', 1)
    bg.setCovers('C', 'A', 1)
    pending[3]!('new')
    await Promise.resolve()
    await Promise.resolve()
    bg.setCovers('C', 'A', 1)
    const current = bg.uniforms.uCoverB.value
    const dispose = vi.spyOn(current, 'dispose')
    pending[0]!('old')
    await Promise.resolve()
    await Promise.resolve()
    bg.setCovers('C', 'A', 1)
    expect.soft(bg.uniforms.uCoverB.value === current).toBe(true)
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2)
    bg.dispose()
    expect(dispose).toHaveBeenCalledOnce()
  } finally {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  }
})
