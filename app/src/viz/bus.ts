import type { FxEvent, TransitionEvent as DjTransitionEvent } from '../shared/contracts'

export type VizEvent = FxEvent | DjTransitionEvent
type Listener = (event: VizEvent) => void

const listeners = new Set<Listener>()

/**
 * Transition and fx events for visual effects. They arrive ahead of the sound: schedule on their
 * `at_ms` / `starts_at_ms` with `VizContext.at()`. <Visualizer /> feeds it from the engine client.
 */
export const vizBus = {
  emit(event: VizEvent): void {
    listeners.forEach((listener) => listener(event))
  },
  on(listener: Listener): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  }
}
