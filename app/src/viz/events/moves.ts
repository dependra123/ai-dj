import { Quaternion } from 'three'
import type { Palette, TransitionEvent, Vibe } from '../../shared/contracts'
import { labToLinear, paletteToLab, ROLES, vivid, type PaletteLab } from '../color'
import type { VizContext } from '../effects'
import { VIBE_KEYS } from '../look'
import { defaultParams } from '../params'
import { clamp, lerp, smoothstep } from '../smooth'
import type { Props } from './props'
import type { Pulses } from './pulses'
import { retain } from './retain'

/** The wild moves that are transitions rather than fx events. */
const WILD = ['acapella_over_beat', 'double_drop']
const RELEASE_MS = 400
const LOST_MS = 700
const BARS_WITHOUT_LENGTH = 8

/** Telemetry stamps of when each time arrived, for shifting them across a pause. */
interface Mix {
  from: string
  to: string
  at: number
  sent: number
  /** The moment people notice: the swap or the drop. */
  peak: number | null
  peakSent: number
  end: number | null
  endSent: number
}

interface Move {
  name: string
  mix: Mix
  bars: number
  /** Engine time an interruption ends the move, which an end event does through `mix.end`. */
  until: number | null
  untilSent: number
  /** It never reached its end, so the incoming colours are not taking over. */
  cut: boolean
  /** The outgoing colours, taken on the first frame. */
  held: PaletteLab | null
  heldVibe: Vibe | null
  incoming: PaletteLab | null
  /** Telemetry has shown this transition, so its disappearance means it was cut short. */
  confirmed: boolean
  lost: number
  wipe: number
  /** It has been reported as on screen. */
  seen: boolean
}

const KNOWN_MIXES = 8
/** A transition older than this says nothing about what is playing now. */
const MIX_MS = 60_000
/** Bars a double drop may wait for its peak. */
const PEAK_WAIT_BARS = 10
/** The wipe position where each colour off the sphere starts easing to the incoming one. */
const EASE_FROM = { core: 0.8, edge: 0.8, glow: 0.5, accent: 0.5, shadow: 0.5 }

const copy = (lab: PaletteLab) =>
  Object.fromEntries(ROLES.map((role) => [role, [...lab[role]]])) as unknown as PaletteLab

export class Moves {
  private moves: Move[] = []
  private mixes: Mix[] = []
  private readonly vivid = defaultParams().vivid
  private readonly turn = new Quaternion()

  constructor(
    private readonly ctx: VizContext,
    private readonly pulses: Pulses,
    private readonly started: (name: string, lateMs: number) => void
  ) {}

  clear(): void {
    this.moves = []
    this.mixes = []
  }

  /** Drop what has started and keep what is still to come. */
  stop(now: number): void {
    retain(this.moves, (move) => move.mix.at > now)
    retain(this.mixes, (mix) => mix.at > now)
  }

  /** `sent` is the newest telemetry stamp as the event arrives. */
  on(event: TransitionEvent, sent: number): void {
    const { phase, name, from_id: from, to_id: to, starts_at_ms: at, bars } = event
    if (!Number.isFinite(at)) return
    if (phase !== 'start') {
      for (const mix of this.mixes) {
        if (mix.from !== from || mix.to !== to) continue
        if (phase === 'peak') {
          mix.peak = at
          mix.peakSent = sent
        } else if (mix.end === null) {
          mix.end = at
          mix.endSent = sent
        }
      }
      return
    }
    if (this.mixes.some((mix) => mix.from === from && mix.to === to && mix.at === at)) return
    // Whatever was running is over when the next transition starts.
    for (const move of this.moves) {
      move.cut ||= move.until === null && move.mix.end === null
      move.until = Math.min(move.until ?? at, at)
      move.untilSent = sent
    }
    for (const mix of this.mixes) {
      if (mix.end !== null) continue
      mix.end = at
      mix.endSent = sent
    }
    const mix: Mix = { from, to, at, sent, peak: null, peakSent: sent, end: null, endSent: sent }
    this.mixes.push(mix)
    if (this.mixes.length > KNOWN_MIXES) this.mixes.shift()
    if (!WILD.includes(name)) return
    const move: Move = {
      name,
      mix,
      bars: Number.isFinite(bars) && bars > 0 ? bars : BARS_WITHOUT_LENGTH,
      until: null,
      untilSent: sent,
      cut: false,
      held: null,
      heldVibe: null,
      incoming: null,
      confirmed: false,
      lost: 0,
      wipe: 0,
      seen: false
    }
    this.moves.push(move)
    this.findColors(move)
  }

  /** The newest transition under way between these times, unless its peak has already gone by. */
  mix(from: number, to: number): Mix | null {
    for (let i = this.mixes.length - 1; i >= 0; i--) {
      const mix = this.mixes[i]!
      if (mix.at > to) continue
      const over = to - mix.at > MIX_MS || (mix.end ?? Infinity) < from || (mix.peak ?? Infinity) < from
      return over ? null : mix
    }
    return null
  }

  /** The sound was paused for `ms`. Times that arrived before the pause move with it. */
  hold(ms: number, sample: number): void {
    for (const mix of this.mixes) {
      if (mix.sent < sample) mix.at += ms
      if (mix.peak !== null && mix.peakSent < sample) mix.peak += ms
      if (mix.end !== null && mix.endSent < sample) mix.end += ms
    }
    for (const move of this.moves) if (move.until !== null && move.untilSent < sample) move.until += ms
  }

  draw(props: Props, now: number): void {
    retain(this.moves, (move) => now < move.mix.at || this.drawOne(move, props, now))
  }

  private drawOne(move: Move, props: Props, now: number): boolean {
    const { ctx } = this
    const { frame, look, orb, mod, dt } = ctx
    const { at, peak, end } = move.mix
    const t = now - at
    const barMs = 240_000 / clamp(frame.bpm || 90, 40, 220)
    this.watch(move, now)
    const double = move.name === 'double_drop'
    const length = double ? 2 * barMs : move.bars * barMs
    // A double drop splits at its peak, which may be many bars after the start.
    let limit = length * 1.5 + 2000
    if (double)
      limit = peak === null ? Math.max(move.bars, PEAK_WAIT_BARS) * barMs * 1.5 + 2000 : peak - at + length
    const until = Math.min(move.until ?? Infinity, end ?? Infinity, at + limit)
    // 1 while the move runs, then down to 0 as the stage takes the colours back.
    const hold = 1 - clamp((now - until) / RELEASE_MS)
    if (hold <= 0) return false

    move.held ??= copy(look.live.lab)
    if (!double && !move.seen) {
      move.seen = true
      this.started(move.name, t)
    }
    const still = ctx.reducedMotion
    const incoming = move.incoming ?? move.held

    if (!double) {
      const progress =
        frame.transition?.name === move.name ? frame.transitionProgress : clamp(t / Math.max(1, length))
      // It creeps to past half way, then takes the rest of the sphere as the move ends.
      if (now < until) move.wipe = 0.18 + 0.45 * progress * smoothstep(0, barMs, t)
      // A finished move lets the new colours take the whole sphere. A cut one gives them back.
      const wipe = move.cut ? move.wipe * hold : lerp(1, move.wipe, hold)
      this.keep(move.held, move.cut ? hold : 1)
      if (move.incoming) {
        if (!move.cut) this.follow(move.incoming, wipe)
        const u = orb.uniforms
        this.paint(incoming.core, u.uCore2.value)
        this.paint(incoming.edge, u.uEdge2.value)
        u.uWipe.value = wipe
        // The screen's left side, wherever the orb has turned to.
        u.uWipeDir.value.set(-1, 0, 0).applyQuaternion(this.turn.copy(orb.group.quaternion).invert())
      }
      const thin = smoothstep(0, 400, t) * hold
      mod.fillGain *= 1 - 0.8 * thin
      mod.lineWidth *= 1 - 0.45 * thin
      return true
    }

    // Double drop: the outgoing look holds until the drop, then two orbs, one per palette, come together.
    this.keep(move.held, hold)
    const { vibe } = look.live
    move.heldVibe ??= { ...vibe }
    for (const key of VIBE_KEYS) vibe[key] = lerp(vibe[key], move.heldVibe[key], hold)
    if (peak === null || now < peak) return true
    const since = now - peak
    if (!move.seen) {
      move.seen = true
      this.started(move.name, since)
    }
    if (still) return true
    const merged = smoothstep(0, 1, clamp(since / length))
    const apart = 0.5 * (1 - merged) * smoothstep(0, 90, since)
    const { twinColors, twin } = props
    this.paint(incoming.core, twinColors.uCore.value)
    this.paint(incoming.edge, twinColors.uEdge.value)
    this.paint(incoming.glow, twinColors.uGlow.value)
    orb.group.position.x = -apart * hold
    props.place(twin, 1)
    twin.group.position.x = apart * hold
    twin.uniforms.uGain.value = hold * lerp(1, 0.6, merged)
    mod.lineGain *= lerp(0.8, 1, merged)
    mod.fillGain *= lerp(0.6, 1, merged)
    if (since < 250 && dt > 0 && this.pulses.allow(`drop:${move.mix.to}:${move.mix.sent}`, peak))
      mod.flash = Math.max(mod.flash, 0.5 * Math.exp(-since / 70))
    return true
  }

  /** A skip or a dropped mix sends no end event, so look for the signs of one. */
  private watch(move: Move, now: number): void {
    const { frame, client, dt } = this.ctx
    if (frame.transition?.name === move.name) {
      move.confirmed = true
      move.lost = 0
    } else if (move.confirmed && frame.live && (move.lost += dt * 1000) > LOST_MS) this.interrupt(move, now)
    const playing = client.store.getState().nowPlaying?.track.id
    if (playing && playing !== move.mix.from && playing !== move.mix.to) this.interrupt(move, now)
  }

  private interrupt(move: Move, now: number): void {
    if (move.until !== null) return
    move.until = move.untilSent = now
    move.cut = true
  }

  /** The background, glow and particles follow the wipe past the middle, so they don't pop at the end. */
  private follow(incoming: PaletteLab, wipe: number): void {
    const { lab } = this.ctx.look.live
    for (const role of ROLES) {
      const share = smoothstep(EASE_FROM[role], 1, wipe)
      for (let i = 0; i < 3; i++) lab[role][i] = lerp(lab[role][i]!, incoming[role][i]!, share)
    }
  }

  /** Stop the stage's own blend from running ahead of the move. */
  private keep(held: PaletteLab, amount: number): void {
    const { lab } = this.ctx.look.live
    for (const role of ROLES)
      for (let i = 0; i < 3; i++) lab[role][i] = lerp(lab[role][i]!, held[role][i]!, amount)
  }

  private paint(
    lab: PaletteLab['core'],
    out: { set(r: number, g: number, b: number): unknown; x: number; y: number; z: number }
  ) {
    labToLinear(lab, out)
    vivid(out, this.vivid)
  }

  private findColors(move: Move): void {
    const { nextUp, nowPlaying } = this.ctx.client.store.getState()
    const { to } = move.mix
    const palette: Palette | null =
      nextUp?.track.id === to ? nextUp.palette : nowPlaying?.track.id === to ? nowPlaying.palette : null
    if (palette) move.incoming = paletteToLab(palette)
    else
      this.ctx.client.track(to).then(
        (detail) => {
          if (detail.palette) move.incoming = paletteToLab(detail.palette)
        },
        () => {} // Without its colours the move still runs in the outgoing ones.
      )
  }
}
