// Development only: fires every wild move against the synced clock, since the mock engine sends none.
//   __vizfx.fire('riser')   __vizfx.move('double_drop')   __vizfx.run()   __vizfx.starts
import type { FxEvent, TransitionEvent } from '../../shared/contracts'
import type { EngineClient } from '../../shared/engine-client'
import { vizBus } from '../bus'
import type { FxStart } from './director'

/** The engine sends events ahead of their sound. This is the lead the script gives them. */
const LEAD_MS = 250
const BEAT_MS = 500

/** Name, length in beats, params: one of each row in docs/VISUALIZER.md, at the fixture's 120 BPM. */
export const SCRIPT: readonly (readonly [FxEvent['name'], number, FxEvent['params']])[] = [
  ['backspin', 2, {}],
  ['brake', 2, {}],
  ['stutter', 4, { beats: 0.5 }],
  ['echo', 4, { beats: 0.5, feedback: 0.85 }],
  ['tag', 2, {}],
  ['riser', 8, {}],
  ['impact', 1, {}],
  ['ai_bridge', 8, {}],
  ['go_crazy', 4, {}]
]

export function mockScript(client: EngineClient, starts: FxStart[]) {
  const soon = (delayMs: number) => (client.engineMs() ?? 0) + delayMs
  const fire = (name: FxEvent['name'], beats = 4, params: FxEvent['params'] = {}, delayMs = LEAD_MS) => {
    const at_ms = soon(delayMs)
    vizBus.emit({ type: 'fx', name, at_ms, duration_ms: beats * BEAT_MS, params })
    return at_ms
  }
  const move = (name: string, bars = 4, delayMs = LEAD_MS) => {
    const { nowPlaying, nextUp } = client.store.getState()
    if (!nowPlaying || !nextUp) return
    const base: Omit<TransitionEvent, 'phase' | 'starts_at_ms'> = {
      type: 'transition',
      name,
      tier: 'wild',
      from_id: nowPlaying.track.id,
      to_id: nextUp.track.id,
      bars
    }
    const at = soon(delayMs)
    vizBus.emit({ ...base, phase: 'start', starts_at_ms: at })
    // Half way, where a double drop lands.
    vizBus.emit({ ...base, phase: 'peak', starts_at_ms: at + bars * 2 * BEAT_MS })
    vizBus.emit({ ...base, phase: 'end', starts_at_ms: at + bars * 4 * BEAT_MS })
  }
  /** Everything in turn, 1 s apart. */
  const run = () => {
    let delay = LEAD_MS
    for (const [name, beats, params] of SCRIPT) {
      fire(name, beats, params, delay)
      delay += beats * BEAT_MS + 1000
    }
  }
  return { fire, move, run, starts }
}
