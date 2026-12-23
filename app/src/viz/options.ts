import type { Quality } from './quality'

/** What the shell can change while the visualizer runs. */
export interface VizOptions {
  quality: 'auto' | Quality
  /** Blurred cover art behind the orb. */
  cover: boolean
  /** Holds the particles still and drops pulses and flashes. Null follows the system setting. */
  reducedMotion: boolean | null
  /** The panels are hidden, so the orb can use the whole height. Null means "when the page is full screen". */
  expanded: boolean | null
}

export const DEFAULT_OPTIONS: VizOptions = {
  quality: 'auto',
  cover: true,
  reducedMotion: null,
  expanded: null
}
