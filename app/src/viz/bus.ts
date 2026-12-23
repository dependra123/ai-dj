import type { FxEvent, TransitionEvent as DjTransitionEvent } from '../shared/contracts'

type VizEvent = FxEvent | DjTransitionEvent
type Listener = (event: VizEvent) => void

const listeners = new Set<Listener>()

/** Transition and fx events for visual effects. Job G owns this, job I listens to it. */
export const vizBus = {
  emit(event: VizEvent): void {
    listeners.forEach((listener) => listener(event))
  },
  on(listener: Listener): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  }
}
