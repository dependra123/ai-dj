/** Photosensitivity: no second may hold more than this many brightness pulses, from all effects together. */
export const PULSES_PER_S = 3
/** Repeating strobes leave one of those free, so the hit they build to still shows. */
export const REPEATS_PER_S = PULSES_PER_S - 1
/** A little over a second, since onsets land on whole frames. */
const WINDOW_MS = 1025
/** Onsets this close look like one pulse. */
const SAME_MS = 20

interface Pulse {
  at: number
  ok: boolean
  /** False when it shares another pulse's moment. */
  counts: boolean
}

export class Pulses {
  private readonly seen = new Map<string, Pulse>()

  /** May the pulse starting at engine time `at` light up? The answer for a key never changes. */
  allow(key: string, at: number, max = PULSES_PER_S): boolean {
    const known = this.seen.get(key)
    if (known) return known.ok
    const times = [at]
    let shared = false
    for (const pulse of this.seen.values()) {
      if (!pulse.counts) continue
      if (Math.abs(pulse.at - at) < SAME_MS) shared = true
      times.push(pulse.at)
    }
    let ok = true
    if (!shared) {
      times.sort((a, b) => a - b)
      const own = times.indexOf(at)
      for (let i = Math.max(0, own - max); i <= own && i + max < times.length; i++)
        if (times[i + max]! - times[i]! < WINDOW_MS) ok = false
    }
    this.seen.set(key, { at, ok, counts: ok && !shared })
    return ok
  }

  /** The sound was paused, so everything moves later. */
  shift(ms: number): void {
    for (const pulse of this.seen.values()) pulse.at += ms
  }

  prune(now: number): void {
    for (const [key, pulse] of this.seen) if (now - pulse.at > 3000) this.seen.delete(key)
  }

  clear(): void {
    this.seen.clear()
  }
}
