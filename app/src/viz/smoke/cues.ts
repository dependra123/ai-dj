import type { VizEvent } from '../bus'
import { isHardCut } from '../look'
import type { Frame } from '../sampler'
import { config as c } from './config'
import { clamp } from '../smooth'

export class Cues {
  pending: VizEvent[] = []
  starts: { name: string; lateMs: number }[] = []
  private active = new Map<string, { at: number; dur: number; tap: number; cycle: number }>()
  private next = new Map<string, number>()
  flashEnabled: boolean = c.flash
  private frames = 0
  private hit = 0
  private mark = 2
  private count = 0
  private jetAt = -Infinity
  private burstAt = -Infinity
  private markAt = -Infinity
  private side = -1
  private cut = false
  snapped = false
  snapTarget = ''
  reset() {
    this.count = 0
    this.mark = 2
    this.side = -1
    this.jetAt = this.burstAt = this.markAt = -Infinity
    this.active.clear()
    this.pending.length = 0
    this.frames = this.hit = 0
    this.cut = this.snapped = false
  }
  private allow(name: string, wall: number, ms: number) {
    if (wall < (this.next.get(name) ?? 0)) return false
    this.next.set(name, wall + ms)
    return true
  }
  private readonly values = {
    kick: 0 as number,
    burst: 0 as number,
    accentAge: 1 as number,
    spin: c.swirl as number,
    pull: c.pull as number,
    hit: 0,
    energy: 0,
    split: 0,
    retain: c.dissipation as number,
    ring: 3,
    echo: 3,
    tag: 3,
    veil: 1,
    bridge: 0,
    white: 0,
    offset: 0,
    impact: 0,
    rim: 1,
    light: 1,
    flash: 0,
    mark: 0,
    trail: 0
  }
  private readonly result = { u: this.values, speed: 1, roll: -1 }
  update(now: number, wall: number, f: Frame, dt: number) {
    const beat = 60000 / (f.bpm || 120)
    if (this.pending.length) {
      const start = (name: string, at: number, dur: number, tap = beat / 2) => {
        this.active.set(name, { at, dur, tap, cycle: -1 })
        this.starts.push({ name, lateMs: now - at })
        if (this.starts.length > 100) this.starts.shift()
        if (name === 'impact' && this.allow('white', wall, c.rimMs))
          this.active.set('white', { at, dur: 230, tap, cycle: 0 })
        if (name === 'go_crazy' && this.allow('offset', wall, c.offsetMs))
          this.active.set('offset', { at, dur: 220, tap, cycle: 0 })
        if (['impact', 'drop', 'double_drop'].includes(name)) this.active.delete('brake')
        if (name === 'drop' || name === 'double_drop') {
          this.hit = 1
          this.burstAt = at
          if (
            this.flashEnabled &&
            (name === 'double_drop' || f.energy >= c.energy) &&
            now - at < 100 &&
            this.allow('flash', wall, c.flashMs)
          )
            this.frames = c.flashFrames
        }
      }
      this.pending = this.pending.filter((e) => {
        if (e.type === 'fx') {
          if (e.at_ms > now) return true
          start(
            e.name,
            e.at_ms,
            e.name === 'go_crazy' ? 4 * beat : e.name === 'drop' ? 750 : e.duration_ms || beat,
            beat * clamp(Number(e.params.beats) || 0.5, 0.0625, 4)
          )
        } else {
          const at = e.starts_at_ms
          if (at > now) return true
          if (e.phase === 'start') {
            this.cut = false
            this.snapped = false
            if (e.name === 'acapella_over_beat' || e.name === 'filter_fade')
              start(e.name, at, (e.bars || 4) * 4 * beat)
          } else if (e.phase === 'peak' || !this.cut) {
            this.cut = true
            if (e.name === 'double_drop') start(e.name, at, 8 * beat)
            if (isHardCut(e.name) || e.name === 'hard_cut' || e.name === 'bass_swap') {
              start('drop', at, 750)
              this.snapped = e.name !== 'bass_swap'
              this.snapTarget = e.to_id
            }
          }
        }
        return false
      })
    }
    let speed = 1,
      roll = -1
    this.hit *= Math.exp(-dt * 7)
    if (f.live && f.beat && f.energy >= c.energy) {
      this.hit = 1
      this.mark = (this.mark + 1) % 3
      this.markAt = wall
      if (f.bass >= c.jetBass && ++this.count % c.jetEvery === 0) {
        this.side *= -1
        this.jetAt = wall
      }
    }
    const u = this.values
    u.kick =
      f.live && wall - this.jetAt < c.jetMs
        ? this.side * c.jetGain * clamp(1 - (wall - this.jetAt) / c.jetMs)
        : 0
    u.burst = c.burstGain * clamp(1 - (now - this.burstAt) / c.burstMs)
    u.accentAge = f.live ? clamp((wall - this.markAt) / c.markMs) : 1
    u.spin = c.swirl
    u.pull = c.pull
    u.hit = this.hit
    u.energy = f.energy
    u.split = u.bridge = u.white = u.offset = u.impact = u.trail = 0
    u.retain = c.dissipation
    u.ring = u.echo = u.tag = 3
    u.veil = u.rim = u.light = 1
    u.flash = Number(this.frames > 0)
    u.mark = this.mark
    if (this.frames > 0) this.frames--
    for (const [name, a] of this.active) {
      const age = now - a.at,
        z = age / a.dur
      if (age < 0) continue
      if (z >= 1) {
        if (name === 'ai_bridge' && !f.downbeat && age < a.dur + 4 * beat) {
          u.bridge = 1
          continue
        }
        if (name === 'riser' || name === 'brake' || name === 'ai_bridge') this.hit = 1
        this.active.delete(name)
        continue
      }
      switch (name) {
        case 'backspin':
          u.spin = -0.64
          u.trail = 0.6
          break
        case 'brake':
          speed = Math.max(0, 1 - z * 1.4)
          u.light *= 1 - 0.7 * z
          break
        case 'stutter': {
          const cycle = Math.floor(age / a.tap)
          if (a.cycle !== cycle) {
            roll = a.cycle < 0 ? 0 : 1
            a.cycle = cycle
          }
          u.rim += 0.7 * Math.exp(-(age % a.tap) / 60)
          break
        }
        case 'echo':
          u.echo = (age / a.tap) * 0.24
          break
        case 'acapella_over_beat':
          u.veil = 1 - 0.55 * z
          break
        case 'double_drop':
          u.split = 1 - z
          break
        case 'tag':
          u.tag = z * 0.89
          break
        case 'riser':
          u.pull += z * 0.28
          u.rim += z
          break
        case 'impact':
          u.impact = clamp(1 - age / 500)
          u.hit += u.impact
          break
        case 'white':
          u.white = c.rim * (1 - z)
          break
        case 'offset':
          u.offset = c.offset * (1 - z)
          break
        case 'go_crazy':
          u.hit *= 2
          u.ring = f.beatPhase
          break
        case 'filter_fade':
        case 'filter':
          u.rim *= 1 - 0.9 * Math.sin(Math.PI * z)
          u.light *= 1 - 0.5 * Math.sin(Math.PI * z)
          break
        case 'ai_bridge':
          u.bridge = clamp(z * 4)
          break
        case 'drop':
          u.ring = age / 750
          if (age < c.cutMs) u.retain = c.cutRetention
          break
      }
    }
    this.result.speed = speed
    this.result.roll = roll
    return this.result
  }
}
