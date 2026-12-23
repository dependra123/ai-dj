import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { EngineError } from '../shared/engine-client'

export function failure(error: unknown) {
  if (error instanceof EngineError) {
    const description = error.message.replace(/^(GET|POST) .*?: /, '')
    try {
      const { detail } = JSON.parse(description)
      if (typeof detail === 'string') return detail
    } catch {
      if (description) return description
    }
    return `The engine returned error ${error.status}.`
  }
  return error instanceof Error && !(error instanceof TypeError)
    ? error.message
    : 'Check the engine connection and try again.'
}

// Drop responses from a previous track, connection or search.
export function useLoad<T>(load: (() => Promise<T>) | null) {
  const [generation, setGeneration] = useState(0)
  const retry = useCallback(() => setGeneration((n) => n + 1), [])
  const [result, setResult] = useState<{
    load: typeof load
    generation: number
    data?: T
    error?: string
  }>()
  useEffect(() => {
    if (!load) return
    let current = true
    load().then(
      (data) => {
        if (current) setResult({ load, generation, data })
      },
      (error) => {
        if (current)
          setResult((previous) => ({
            load,
            generation,
            error: failure(error),
            data: previous?.load === load ? previous.data : undefined
          }))
      }
    )
    return () => {
      current = false
    }
  }, [load, generation])
  const value = result?.load === load ? result : undefined
  const pending = !!load && value?.generation !== generation
  function replace(data: T) {
    setResult((previous) =>
      previous?.load === load && previous.generation === generation ? { load, generation, data } : previous
    )
  }
  return {
    data: value?.data,
    error: pending ? undefined : value?.error,
    loading: pending && value?.data === undefined,
    pending,
    retry,
    replace
  }
}

// Schedule from completion so a slow response never overlaps its next poll.
export function usePoll(enabled: boolean, delay: number, retry: () => void) {
  useEffect(() => {
    if (!enabled) return
    const id = window.setTimeout(retry, delay)
    return () => window.clearTimeout(id)
  }, [enabled, delay, retry])
}

export function useAction() {
  const running = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function run(task: () => Promise<void>) {
    if (running.current) return
    running.current = true
    setError('')
    setBusy(true)
    try {
      await task()
    } catch (error) {
      setError(failure(error))
    } finally {
      running.current = false
      setBusy(false)
    }
  }
  return { busy, error, run, clear: () => setError('') }
}

function motionQuery() {
  return window.matchMedia?.('(prefers-reduced-motion: reduce)')
}

function subscribeMotion(update: () => void) {
  const query = motionQuery()
  query?.addEventListener('change', update)
  return () => query?.removeEventListener('change', update)
}

export function useReducedMotion() {
  return useSyncExternalStore(subscribeMotion, () => motionQuery()?.matches ?? false)
}

export function time(seconds: number) {
  const value = Math.floor(Math.max(0, seconds))
  return Math.floor(value / 60) + ':' + String(value % 60).padStart(2, '0')
}
