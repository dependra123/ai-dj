import { useEffect, useRef, useState } from 'react'
import { engineClient } from '../shared/engine-client'
import { DevPanel } from './DevPanel'
import { SmokeStage } from './smoke/stage'
import { modeFor } from './smoke/config'
import { VizStage } from './stage'
// Job I's effects register themselves on import. The glob is fine with the folder being empty.
import.meta.glob('./events/index.ts', { eager: true })

declare global {
  interface Window {
    /** The mounted stage, for scripts and the console in development. */
    __viz?: VizStage
  }
}

export interface VisualizerProps {
  /** Auto steps with the frame rate. Anything else is a manual override. */
  quality?: 'Auto' | 'Low' | 'Medium' | 'High' | 'Ultra'
  /** Show the blurred cover behind the orb. */
  backgroundCover?: boolean
  /** Hold the particles still and drop pulses and flashes. Left out, the system setting decides. */
  reducedMotion?: boolean
  /** The panels are hidden, so the orb may fill the window. Left out, it follows page full screen. */
  expanded?: boolean
}

/** Fills its parent. Everything per frame happens in VizStage, outside React. */
export function Visualizer({
  quality = 'Auto',
  backgroundCover = true,
  reducedMotion,
  expanded
}: VisualizerProps) {
  const host = useRef<HTMLDivElement>(null)
  const stage = useRef<VizStage | SmokeStage | null>(null)
  const [mode, setMode] = useState(() => modeFor(localStorage.getItem('VIZ_MODE')))
  const [inspected, inspect] = useState<VizStage | null>(null)

  useEffect(() => {
    if (!host.current) return
    const client = engineClient()
    const smoke = mode === 'smoke'
    const mounted = (smoke && SmokeStage.create(host.current, client)) || new VizStage(host.current, client)
    stage.current = mounted
    if (import.meta.env.DEV && mounted instanceof VizStage) window.__viz = mounted
    return () => {
      stage.current = null
      if (import.meta.env.DEV && window.__viz === mounted) delete window.__viz
      mounted.dispose()
    }
  }, [mode])

  // After the mount effect, so it also sets up a fresh stage. Changes never rebuild the renderer.
  useEffect(() => {
    stage.current?.setOptions({
      quality: quality.toLowerCase() as Lowercase<typeof quality>,
      cover: backgroundCover,
      reducedMotion: reducedMotion ?? null,
      expanded: expanded ?? null
    })
  }, [mode, quality, backgroundCover, reducedMotion, expanded])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (
        import.meta.env.DEV &&
        !event.repeat &&
        !event.altKey &&
        !event.ctrlKey &&
        !event.shiftKey &&
        !event.metaKey &&
        !(event.target instanceof Element && event.target.closest('input,textarea,select,[contenteditable]'))
      ) {
        const mounted = stage.current
        if (event.code === 'KeyV') {
          const next = mounted instanceof VizStage ? 'smoke' : 'orb'
          localStorage.setItem('VIZ_MODE', next)
          inspect(null)
          setMode(next)
        } else if (mounted instanceof SmokeStage) {
          if (event.code === 'KeyF') mounted.materialMix = mounted.materialMix >= 1 ? 0 : mounted.materialMix + 0.5
          if (event.code === 'KeyL') mounted.toggleLyrics()
          if (event.code === 'KeyR') mounted.enableCenterRing = !mounted.enableCenterRing
        }
      }
      if (event.ctrlKey && event.shiftKey && event.code === 'KeyV') {
        event.preventDefault()
        inspect((open) => (open || !(stage.current instanceof VizStage) ? null : stage.current))
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    if (import.meta.env.DEV && window.__smoke) window.__smoke.commits++
  })
  return (
    <>
      <div ref={host} style={{ position: 'absolute', inset: 0, overflow: 'hidden' }} />
      {inspected && <DevPanel stage={inspected} />}
    </>
  )
}
