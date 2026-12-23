import { useState } from 'react'
import { useReducedMotion } from './hooks'

export const qualities = ['Auto', 'Low', 'Medium', 'High', 'Ultra'] as const
type Quality = (typeof qualities)[number]

export interface VizPreferences {
  expanded: boolean
  quality: Quality
  backgroundCover: boolean
  reducedMotion: boolean
}

export function usePreferences() {
  const [quality, setQuality] = useState<Quality>(() => {
    const saved = localStorage.getItem('dj.quality')
    return qualities.find((level) => level === saved) ?? 'Auto'
  })
  const [backgroundCover, setBackground] = useState(
    () => localStorage.getItem('dj.backgroundCover') !== 'false'
  )
  const reducedMotion = useReducedMotion()
  return {
    viz: { quality, backgroundCover, reducedMotion },
    changeQuality(level: Quality) {
      localStorage.setItem('dj.quality', level)
      setQuality(level)
    },
    changeBackground(show: boolean) {
      localStorage.setItem('dj.backgroundCover', String(show))
      setBackground(show)
    }
  }
}
