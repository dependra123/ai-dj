// Job I: wild move visuals (docs/VISUALIZER.md). The visualizer imports this folder on its own.
import { registerVizEffect } from '../effects'
import { Director } from './director'
import { mockScript } from './script'

declare global {
  interface Window {
    /** Development only: fire wild move events at the mounted visualizer. */
    __vizfx?: ReturnType<typeof mockScript>
  }
}

registerVizEffect((ctx) => {
  const director = new Director(ctx)
  if (!import.meta.env.DEV) return director
  const script = (window.__vizfx = mockScript(ctx.client, director.starts))
  return {
    frame: () => director.frame(),
    dispose: () => {
      director.dispose()
      if (window.__vizfx === script) delete window.__vizfx
    }
  }
})
