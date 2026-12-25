import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { EngineClient } from '../engine-client'
import nowPlaying from '../../../../contracts/fixtures/now_playing_1.json'

class FakeSocket {
  static all: FakeSocket[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onmessage: ((message: { data: string }) => void) | null = null
  constructor(readonly url: string) {
    FakeSocket.all.push(this)
  }
  close(): void {
    this.onclose?.()
  }
  send(event: unknown): void {
    this.onmessage?.({ data: JSON.stringify(event) })
  }
}

beforeEach(() => {
  FakeSocket.all = []
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.useFakeTimers()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const last = () => FakeSocket.all.at(-1)!

test('telemetry goes to the ref and never touches the store', () => {
  const client = new EngineClient(1234, 'tok')
  client.connect()
  last().onopen?.()
  const changed = vi.fn()
  client.store.subscribe(changed)
  for (let i = 0; i < 100; i++) last().send({ type: 'telemetry', engine_ms: i })
  expect(client.telemetry.current?.engine_ms).toBe(99)
  expect(client.history).toHaveLength(64)
  expect(changed).not.toHaveBeenCalled()
})

test('other events reach the store and listeners', () => {
  const client = new EngineClient(1234, 'tok')
  client.connect()
  const heard = vi.fn()
  const stop = client.on('now_playing', heard)
  last().send(nowPlaying)
  stop()
  last().send(nowPlaying)
  expect(client.store.getState().nowPlaying?.track.title).toBe('Ember Street')
  expect(heard).toHaveBeenCalledTimes(1)
})

test('reconnects with backoff until closed', () => {
  const client = new EngineClient(1234, 'tok')
  client.connect()
  expect(last().url).toBe('ws://127.0.0.1:1234/ws?token=tok')
  last().close()
  expect(client.store.getState().status).toBe('offline')
  vi.advanceTimersByTime(250)
  expect(FakeSocket.all).toHaveLength(2)
  last().close()
  vi.advanceTimersByTime(250)
  expect(FakeSocket.all).toHaveLength(2)
  vi.advanceTimersByTime(250)
  expect(FakeSocket.all).toHaveLength(3)
  client.close()
  vi.advanceTimersByTime(60_000)
  expect(FakeSocket.all).toHaveLength(3)
})

test('clock mapping uses the least delayed sample', () => {
  const client = new EngineClient(1234, 'tok')
  client.connect()
  const now = performance.now()
  expect(client.engineMs()).toBeNull()
  last().send({ type: 'clock', engine_ms: now + 5000, output_latency_ms: 40 })
  last().send({ type: 'clock', engine_ms: now + 4900, output_latency_ms: 40 })
  expect(client.engineMs(now)).toBeCloseTo(now + 5000)
  expect(client.audibleMs(now)).toBeCloseTo(now + 4960)
  expect(client.toPerformanceTime(now + 5000)).toBeCloseTo(now + 40)
})

const sung = (word: string, start_ms: number, extra: object = {}) => ({
  type: 'lyric_word',
  track_id: '0000000000000001',
  line_id: 'a',
  word,
  start_ms,
  end_ms: start_ms + 100,
  title: false,
  hook: false,
  echo: false,
  ...extra
})

test('lyric words are listed by start, once, and dropped on reset and disconnect', () => {
  const client = new EngineClient(1234, 'tok')
  client.connect()
  let words: string[] = []
  const stop = client.onLyrics((list) => (words = list.map((w) => w.word)))
  last().send(sung('zumei', 800))
  last().send(sung('brolt', 500))
  last().send(sung('zumei', 800))
  expect(words).toEqual(['brolt', 'zumei'])
  last().send({ type: 'lyric_reset' })
  expect(words).toEqual([])
  last().send(sung('vask', 900))
  last().close()
  expect(words).toEqual([])
  vi.advanceTimersByTime(250)
  last().send(sung('vask', 900))
  client.close()
  expect(words).toEqual([])
  stop()
})

test('words that ended long ago are forgotten as new ones arrive', () => {
  const client = new EngineClient(1234, 'tok')
  client.connect()
  let words: string[] = []
  client.onLyrics((list) => (words = list.map((w) => w.word)))
  last().send({ type: 'clock', engine_ms: 0, output_latency_ms: 0 })
  last().send(sung('old', 0))
  vi.advanceTimersByTime(10_000)
  last().send(sung('new', 10_000))
  expect(words).toEqual(['new'])
  client.close()
})
