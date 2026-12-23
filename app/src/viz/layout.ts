import { clamp } from './smooth'

/** Height in CSS pixels that the shell's panels cover. */
const PANEL_TOP = 200
const PANEL_BOTTOM = 280
/** The orb's diameter as a share of the window height. The reference sits at 0.66. */
const FULL_SHARE = 0.65
const MIN_SHARE = 0.42
/** Lumps may reach a little way behind the glass. */
const REACH = 1.08

export interface Placement {
  /** Orb diameter over window height. */
  share: number
  /** How far the orb sits above the middle, in CSS pixels. */
  lift: number
}

export function placeOrb(width: number, height: number, expanded: boolean): Placement {
  const widest = (FULL_SHARE * Math.min(width, height)) / height
  if (expanded) return { share: widest, lift: 0 }
  const free = ((height - PANEL_TOP - PANEL_BOTTOM) * REACH) / height
  return { share: Math.min(widest, clamp(free, MIN_SHARE, FULL_SHARE)), lift: (PANEL_BOTTOM - PANEL_TOP) / 2 }
}
