import { useEffect, useRef, useState } from 'react'
import { engineClient } from '../shared/engine-client'
import { DevPanel } from './DevPanel'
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
  const stage = useRef<VizStage | null>(null)
  const [inspected, inspect] = useState<VizStage | null>(null)

  useEffect(() => {
    if (!host.current) return
    const mounted = new VizStage(host.current, engineClient())
    stage.current = mounted
    if (import.meta.env.DEV) window.__viz = mounted
    return () => {
      stage.current = null
      if (import.meta.env.DEV && window.__viz === mounted) delete window.__viz
      mounted.dispose()
    }
  }, [])

  // After the mount effect, so it also sets up a fresh stage. Changes never rebuild the renderer.
  useEffect(() => {
    stage.current?.setOptions({
      quality: quality.toLowerCase() as Lowercase<typeof quality>,
      cover: backgroundCover,
      reducedMotion: reducedMotion ?? null,
      expanded: expanded ?? null
    })
  }, [quality, backgroundCover, reducedMotion, expanded])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.ctrlKey && event.shiftKey && event.code === 'KeyV') {
        event.preventDefault()
        inspect((open) => (open ? null : stage.current))
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return (
    <>
      <div ref={host} style={{ position: 'absolute', inset: 0, overflow: 'hidden' }} />
      {inspected && <DevPanel stage={inspected} />}
    </>
  )
}
