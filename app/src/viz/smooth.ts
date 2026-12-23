export const clamp = (x: number, low = 0, high = 1) => Math.min(high, Math.max(low, x))
export const lerp = (a: number, b: number, t: number) => a + (b - a) * t
export const smoothstep = (low: number, high: number, x: number) => {
  const t = clamp((x - low) / (high - low))
  return t * t * (3 - 2 * t)
}

/** Share of the remaining distance to cover in `dt` seconds. The same at any frame rate. */
export const ease = (dt: number, tau: number) => 1 - Math.exp(-dt / tau)

/** Exponential follower with its own attack and release times, in seconds. */
export class Follower {
  value = 0
  constructor(
    private readonly attack = 0.015,
    private readonly release = 0.18
  ) {}

  to(target: number, dt: number): number {
    if (!Number.isFinite(this.value)) this.value = 0
    if (!Number.isFinite(target) || !Number.isFinite(dt)) return this.value
    this.value += (target - this.value) * ease(dt, target > this.value ? this.attack : this.release)
    return this.value
  }
}
