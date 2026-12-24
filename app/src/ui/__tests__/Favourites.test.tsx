import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { EngineEvent } from '../../shared/contracts'
import { EngineClient, EngineError } from '../../shared/engine-client'
import {
  Favourites,
  RateBar,
  ratingsApi,
  useFavourites,
  type RatingsApi,
  type RatingState,
  type SavedMix
} from '../Favourites'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const playing: RatingState = {
  mix: 'm1',
  transition: 'echo_out',
  from_title: 'One',
  to_title: 'Two',
  rating: null,
  saved: false,
  message: ''
}
const saved: SavedMix = {
  id: 'f1',
  name: 'One into Two',
  recipe: { transition: 'echo_out' },
  created_at: '2026-12-23T00:00:00Z',
  problem: null
}

function fake(state: RatingState = playing, list: SavedMix[] = [saved]) {
  return {
    rating: vi.fn(async () => state),
    rate: vi.fn(async (_mix: string, thumb: 'up' | 'down' | 'undo') => ({
      ...state,
      rating: thumb === 'undo' ? null : thumb,
      message: thumb === 'up' ? 'Saved to favourites.' : ''
    })),
    list: vi.fn(async () => list),
    rename: vi.fn(async () => ({ ok: true })),
    remove: vi.fn(async () => ({ ok: true })),
    audio: vi.fn(async () => new ArrayBuffer(8))
  } satisfies RatingsApi
}

function setup(api: RatingsApi, online = true) {
  const client = new EngineClient(1234, 'test')
  vi.spyOn(client, 'state').mockResolvedValue({ playing: true } as Awaited<ReturnType<EngineClient['state']>>)
  vi.spyOn(client, 'play').mockResolvedValue({ ok: true })
  vi.spyOn(client, 'pause').mockResolvedValue({ ok: true })
  function Harness() {
    const model = useFavourites(client, online, api)
    return (
      <>
        <RateBar model={model} />
        <Favourites model={model} />
        <input aria-label="typing" />
      </>
    )
  }
  render(<Harness />)
  return client
}

const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
const press = (key: string, target: EventTarget = window) => fireEvent.keyDown(target as HTMLElement, { key })
const ready = () => waitFor(() => expect(button('Thumbs up').disabled).toBe(false))

test('thumbs and undo by button and by key, for the mix that is named', async () => {
  const api = fake()
  setup(api)
  await ready()
  expect(button('Undo rating').disabled).toBe(true)
  fireEvent.click(button('Thumbs up'))
  await screen.findByText('Saved to favourites.')
  expect(api.rate).toHaveBeenLastCalledWith('m1', 'up')
  expect(button('Thumbs up').getAttribute('aria-pressed')).toBe('true')
  await waitFor(() => expect(api.list).toHaveBeenCalledTimes(2))
  press('z')
  await waitFor(() => expect(api.rate).toHaveBeenLastCalledWith('m1', 'undo'))
  await waitFor(() => expect(button('Undo rating').disabled).toBe(true))
  press('d')
  await waitFor(() => expect(api.rate).toHaveBeenLastCalledWith('m1', 'down'))
  await ready()
  press('u', screen.getByLabelText('typing'))
  fireEvent.keyDown(window, { key: 'u', ctrlKey: true })
  expect(api.rate).toHaveBeenCalledTimes(3)
})

test('nothing to rate, then a mix starts', async () => {
  const api = fake({ ...playing, mix: null, message: 'Nothing to rate yet.' })
  const client = setup(api)
  await waitFor(() => expect(api.rating).toHaveBeenCalledTimes(1))
  press('u')
  expect(button('Thumbs up').disabled).toBe(true)
  expect(api.rate).not.toHaveBeenCalled()
  api.rating.mockResolvedValue(playing)
  const start = { type: 'transition', phase: 'start' } as EngineEvent
  ;(client as unknown as { receive(event: EngineEvent): void }).receive(start)
  await ready()
})

test('a rating that comes too late says why and reads the state again', async () => {
  const api = fake()
  api.rate.mockRejectedValue(new EngineError(409, 'POST /ratings: {"detail":"That mix is over."}'))
  setup(api)
  await ready()
  fireEvent.click(button('Thumbs down'))
  await screen.findByText('That mix is over.')
  expect(api.rating).toHaveBeenCalledTimes(2)
})

test('a rating that cannot be read says so and can be tried again', async () => {
  const api = fake()
  api.rating.mockRejectedValueOnce(new EngineError(500, 'GET /ratings: {"detail":"Database is busy."}'))
  setup(api)
  await screen.findByText(/Database is busy\./)
  fireEvent.click(button('Retry rating'))
  await ready()
  expect(screen.queryByText(/Database is busy/)).toBeNull()
})

test('the list shows loading, empty, error with retry, and offline', async () => {
  const api = fake(playing, [])
  api.list.mockRejectedValueOnce(new EngineError(500, 'GET /favourites: {"detail":"Disk is busy."}'))
  setup(api)
  expect(screen.getByText('Loading favourites…')).toBeTruthy()
  await screen.findByText(/Disk is busy\./)
  fireEvent.click(button('Retry'))
  await screen.findByText(/No favourites yet/)
  cleanup()
  setup(fake(), false)
  expect(screen.getByText('Favourites are unavailable offline.')).toBeTruthy()
  expect(button('Thumbs up').disabled).toBe(true)
})

test('rename, and delete only after a confirm', async () => {
  const api = fake(playing, [{ ...saved, problem: 'The stems of One have changed.' }])
  setup(api)
  await screen.findByText('The stems of One have changed.')
  fireEvent.click(button('Rename One into Two'))
  const input = screen.getByLabelText('Favourite name')
  expect(document.activeElement).toBe(input)
  fireEvent.change(input, { target: { value: 'Closer' } })
  fireEvent.submit(input.closest('form')!)
  await waitFor(() => expect(api.rename).toHaveBeenCalledWith('f1', 'Closer'))
  await waitFor(() => expect(button('Delete One into Two').disabled).toBe(false))
  fireEvent.click(button('Delete One into Two'))
  const confirm = screen.getByRole('group', { name: 'Confirm delete' })
  expect(document.activeElement).toBe(within(confirm).getByRole('button', { name: 'Keep' }))
  fireEvent.click(within(confirm).getByRole('button', { name: 'Keep' }))
  expect(api.remove).not.toHaveBeenCalled()
  fireEvent.click(button('Delete One into Two'))
  fireEvent.click(button('Delete'))
  await waitFor(() => expect(api.remove).toHaveBeenCalledWith('f1'))
})

test.each(['end', 'stop'])('listening resumes the set on %s', async (how) => {
  const source = { connect() {}, start: vi.fn(), buffer: null, onended: null as (() => void) | null }
  const started = source.start
  const closed = vi.fn(async () => {})
  vi.stubGlobal(
    'AudioContext',
    class {
      destination = {}
      close = closed
      decodeAudioData = async () => ({})
      createBufferSource = () => source
    }
  )
  const api = fake()
  const client = setup(api)
  await screen.findByText('One into Two')
  fireEvent.click(button('Play One into Two'))
  await waitFor(() => expect(started).toHaveBeenCalled())
  expect(client.pause).toHaveBeenCalled()
  expect(api.audio).toHaveBeenCalledWith('f1')
  expect(client.play).not.toHaveBeenCalled()
  if (how === 'stop') fireEvent.click(button('Stop One into Two'))
  else act(() => source.onended?.())
  await waitFor(() => expect(client.play).toHaveBeenCalledTimes(1))
  expect(closed).toHaveBeenCalled()
  expect(button('Play One into Two')).toBeTruthy()
})

test.each([true, false])('preview failure restores the previous playing state (%s)', async (playing) => {
  const api = fake()
  api.audio.mockRejectedValue(new Error('Preview unavailable'))
  const client = setup(api)
  vi.mocked(client.state).mockResolvedValue({ playing } as Awaited<ReturnType<EngineClient['state']>>)
  await screen.findByText('One into Two')
  fireEvent.click(button('Play One into Two'))
  await screen.findByText(/Preview unavailable/)
  expect(client.pause).toHaveBeenCalledTimes(Number(playing))
  expect(client.play).toHaveBeenCalledTimes(Number(playing))
})

test('the calls carry the token and report the engine’s own words', async () => {
  const fetched = vi.fn(async () => new Response('{"detail":"gone"}', { status: 404 }))
  vi.stubGlobal('fetch', fetched)
  await expect(ratingsApi(5, 't').remove('a/b')).rejects.toThrow('gone')
  expect(fetched).toHaveBeenCalledWith(
    'http://127.0.0.1:5/favourites/a%2Fb/delete',
    expect.objectContaining({ method: 'POST', headers: { Authorization: 'Bearer t' } })
  )
})
