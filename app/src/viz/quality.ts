export const LEVELS = ['low', 'medium', 'high', 'ultra'] as const
export type Quality = (typeof LEVELS)[number]

export const QUALITY: Record<Quality, { detail: number; particles: number }> = {
  low: { detail: 24, particles: 1500 },
  medium: { detail: 48, particles: 3000 },
  high: { detail: 80, particles: 4500 },
  ultra: { detail: 128, particles: 6000 }
}

const WINDOW_MS = 2000
/** After a level change or a pause, rebuilds and shader compiles would count against the level. */
const SETTLE_MS = 1500
/** One long hitch isn't a slow level, so no single frame counts for more than this many budgets. */
const HITCH = 3
/** Averages wobble a little even when every frame lands, so only a real shortfall counts. */
const OVER = 1.08
const HEADROOM_MS = 30_000
const MAX_WAIT_MS = 480_000

/** Mesh cells smaller than this many pixels blur into a solid skin instead of reading as lines. */
const MIN_CELL_PX = 4.8
/** Length of a mesh edge as a share of the orb's diameter, at detail 1. */
const CELL_SHARE = 0.523

/** The finest level whose lines still read at this orb diameter. */
export function finestLevel(diameterPx: number): Quality {
  const fits = LEVELS.filter((level) => (diameterPx * CELL_SHARE) / QUALITY[level].detail >= MIN_CELL_PX)
  return fits.at(-1) ?? 'low'
}

/** Steps the level down when frames run late and tries one up after a long calm stretch. */
export class QualityGovernor {
  private elapsed = 0
  private settling = SETTLE_MS
  private frames = 0
  private calm = 0
  private wait = HEADROOM_MS
  private climbed = false

  /** Auto never goes above `ceiling`. */
  constructor(
    public level: Quality,
    private ceiling: Quality = 'ultra'
  ) {}

  /** For a new canvas size. A level held down by the old ceiling, not by speed, moves with it. */
  setCeiling(ceiling: Quality): Quality | null {
    const old = this.ceiling
    this.ceiling = ceiling
    const index = LEVELS.indexOf(ceiling)
    const over = LEVELS.indexOf(this.level) > index
    return ceiling !== old && (over || this.level === old) ? this.step(index) : null
  }

  reset(level = this.level): void {
    this.level = level
    this.elapsed = this.frames = this.calm = 0
    this.settling = SETTLE_MS
  }

  /** Feed one frame interval. Returns the new level when it changes. */
  frame(intervalMs: number, budgetMs: number): Quality | null {
    if (this.settling > 0) {
      this.settling -= intervalMs
      return null
    }
    this.elapsed += Math.min(intervalMs, budgetMs * HITCH)
    this.frames += 1
    if (this.elapsed < WINDOW_MS) return null
    const late = this.elapsed / this.frames > budgetMs * OVER
    this.calm = late ? 0 : this.calm + this.elapsed
    this.elapsed = this.frames = 0
    const index = LEVELS.indexOf(this.level)
    if (late && index > 0) {
      // A step up that didn't hold makes the next try wait longer.
      if (this.climbed) this.wait = Math.min(this.wait * 2, MAX_WAIT_MS)
      this.climbed = false
      return this.step(index - 1)
    }
    const ceiling = LEVELS.indexOf(this.ceiling)
    if (this.calm >= this.wait && index < ceiling) {
      this.climbed = true
      return this.step(index + 1)
    }
    return null
  }

  private step(index: number): Quality {
    this.reset(LEVELS[index]!)
    return this.level
  }
}
