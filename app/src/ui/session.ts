import { useCallback, useEffect, useMemo, useState } from 'react'
import type { AppState, ClockEvent, DeckState, QueueItem } from '../shared/contracts'
import type { EngineClient } from '../shared/engine-client'
import { failure } from './hooks'
import { position } from './waveform'

type Snapshot = {
  state: AppState
  before: QueueItem[]
  at: number
}

// With nothing on either deck the clock can't tell loading from stopped, so /state decides.
export const decksEmpty = (state: Pick<AppState, 'deck_a' | 'deck_b'>) =>
  !state.deck_a.track_id && !state.deck_b.track_id

function withClock(snapshot: Snapshot, clock: ClockEvent | null): Snapshot {
  if (!clock || clock.engine_ms <= snapshot.at) return snapshot
  const { deck_a, deck_b } = clock
  const playing = deck_a.playing || deck_b.playing || (decksEmpty(clock) && snapshot.state.playing)
  return {
    ...snapshot,
    at: clock.engine_ms,
    state: { ...snapshot.state, deck_a, deck_b, playing }
  }
}

// Move the position anchor to the command time until the next engine sample.
function transportDeck(deck: DeckState, playing: boolean, live: boolean, ms: number | null) {
  return {
    ...deck,
    position_s: position(deck, ms),
    engine_ms: ms ?? deck.engine_ms,
    playing: playing && (live || deck.gain > 0)
  }
}

function setPlayback(state: AppState, playing: boolean, liveDeck: 'a' | 'b' | undefined, ms: number | null) {
  const live = liveDeck ?? (state.deck_a.track_id && state.deck_a.gain >= state.deck_b.gain ? 'a' : 'b')
  return {
    ...state,
    playing,
    deck_a: transportDeck(state.deck_a, playing, live === 'a', ms),
    deck_b: transportDeck(state.deck_b, playing, live === 'b', ms)
  }
}

export function useSession(client: EngineClient, online: boolean) {
  const load = useMemo(() => (online ? () => client.state() : null), [client, online])
  const [generation, setGeneration] = useState(0)
  const retry = useCallback(() => setGeneration((n) => n + 1), [])
  const [result, setResult] = useState<{
    load: typeof load
    generation: number
    snapshot?: Snapshot
    error?: string
  }>()
  const value = result?.load === load ? result : undefined
  const pending = !!load && generation !== value?.generation

  useEffect(() => {
    if (!load) return
    let current = true
    // A queue broadcast during a request takes precedence over its REST snapshot.
    const before = client.store.getState().queue
    load().then(
      (state) => {
        if (!current) return
        const at = Math.max(state.deck_a.engine_ms, state.deck_b.engine_ms)
        const { clock, nowPlaying } = client.store.getState()
        // A snapshot can include deck samples from before the transport changed.
        const aligned =
          state.playing === (state.deck_a.playing || state.deck_b.playing)
            ? state
            : setPlayback(state, state.playing, nowPlaying?.deck, client.audibleMs())
        setResult((previous) => {
          const last = previous?.load === load ? previous.snapshot : undefined
          const fresh = withClock({ state: aligned, before, at }, clock)
          // Lock, chaos and track count can refresh independently of deck timing.
          if (last && fresh.at <= last.at) {
            const { deck_a, deck_b } = last.state
            const playing = decksEmpty(last.state) ? state.playing : last.state.playing
            return {
              load,
              generation,
              snapshot: { at: last.at, before, state: { ...state, playing, deck_a, deck_b } }
            }
          }
          return { load, generation, snapshot: fresh }
        })
      },
      (error) => {
        if (current)
          setResult((previous) => ({
            load,
            generation,
            error: failure(error),
            snapshot: previous?.load === load ? previous.snapshot : undefined
          }))
      }
    )
    return () => {
      current = false
    }
  }, [client, load, generation])

  useEffect(() => {
    if (!load) return
    window.addEventListener('focus', retry)
    const stop = client.store.subscribe(({ clock }, prev) => {
      if (clock === prev.clock) return
      setResult((previous) => {
        if (previous?.load !== load || !previous.snapshot) return previous
        const snapshot = withClock(previous.snapshot, clock)
        return snapshot === previous.snapshot ? previous : { ...previous, snapshot }
      })
    })
    return () => {
      stop()
      window.removeEventListener('focus', retry)
    }
  }, [client, load, retry])

  function commanded(patch: Partial<Pick<AppState, 'playing' | 'locked' | 'chaos'>>) {
    const { nowPlaying } = client.store.getState()
    const ms = client.engineMs()
    const audible = client.audibleMs()
    setResult((previous) => {
      if (previous?.load !== load || !previous.snapshot) return previous
      const snapshot = previous.snapshot
      const state =
        patch.playing === undefined
          ? { ...snapshot.state, ...patch }
          : setPlayback(snapshot.state, patch.playing, nowPlaying?.deck, audible)
      return { ...previous, snapshot: { ...snapshot, state, at: Math.max(snapshot.at, ms ?? 0) } }
    })
    retry()
  }

  return {
    ...value?.snapshot,
    pending,
    loading: pending && !value?.snapshot,
    error: pending ? undefined : value?.error,
    retry,
    commanded
  }
}
