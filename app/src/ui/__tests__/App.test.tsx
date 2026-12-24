import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { EngineClient, EngineError } from '../../shared/engine-client'
import type { AppState, NowPlayingEvent, TrackDetail, Analysis, NextUpEvent } from '../../shared/contracts'
import analysis from '../../../../contracts/fixtures/analysis_click120.json'
import { App } from '../App'
import { phraseBeat } from '../Decks'
import { accents } from '../palette'
import { paintWave, position } from '../waveform'
import warm from '../../../../contracts/fixtures/now_playing_1.json'
import violet from '../../../../contracts/fixtures/now_playing_2.json'
import cyan from '../../../../contracts/fixtures/now_playing_3.json'

vi.mock('../../viz', () => ({
  Visualizer: (props: {
    quality: string
    backgroundCover: boolean
    reducedMotion: boolean
    expanded: boolean
  }) => (
    <canvas
      data-testid="viz"
      data-quality={props.quality}
      data-cover={props.backgroundCover}
      data-reduced={props.reducedMotion}
      data-expanded={props.expanded}
    />
  )
}))

const pickFolder = vi.fn()
const deck = { track_id: null, position_s: 0, engine_ms: 0, rate: 1, playing: false, gain: 0 }
const state: AppState = {
  deck_a: deck,
  deck_b: deck,
  queue: [],
  locked: false,
  playing: false,
  chaos: 0,
  library_count: 0
}
const unset = { status: 'unset' as const, path: null, audio_files: 0, message: 'Choose a folder.' }

beforeEach(() => {
  localStorage.clear()
  vi.stubGlobal('dj', { pickFolder })
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    }
  )
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.open = true
    }
  })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.open = false
    }
  })
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  pickFolder.mockReset()
})

function setup(online = true) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ mix: null, message: 'Nothing to rate yet.' }))
  )
  const client = new EngineClient(1234, 'test')
  vi.spyOn(client, 'state').mockResolvedValue(state)
  vi.spyOn(client, 'library').mockResolvedValue(unset)
  vi.spyOn(client, 'imageUrl').mockResolvedValue('blob:test')
  if (online) client.store.setState({ status: 'online' })
  return client
}

const key = (value: string, target: EventTarget = window) =>
  fireEvent.keyDown(target as HTMLElement, { key: value })
const button = (name: string) => screen.getByRole('button', { name })
const click = (name: string) => fireEvent.click(button(name))

test('folder cancellation, long UNC paths and engine messages', async () => {
  const client = setup()
  const path = '\\\\server\\music share\\東京\\' + 'artist\\'.repeat(50)
  const message = 'This drive cannot be read. Reconnect it and try again.'
  const set = vi
    .spyOn(client, 'setLibrary')
    .mockResolvedValue({ ...unset, status: 'unreadable', message, path })
  render(<App client={client} />)
  await screen.findByText('Point me at your music folder')
  pickFolder.mockResolvedValueOnce(null).mockResolvedValueOnce(path)
  await act(async () => {
    click('Choose folder')
  })
  expect(set).not.toHaveBeenCalled()
  click('Choose folder')
  expect((await screen.findByRole('alert')).textContent).toBe(message)
  expect(set).toHaveBeenCalledWith(path)
  await act(async () => {
    click('Check again')
  })
  expect(set).toHaveBeenCalledTimes(2)
  expect(set).toHaveBeenLastCalledWith(path)
})

test('loading, offline, retry and failed command are visible', async () => {
  const client = setup(false)
  vi.mocked(client.state).mockRejectedValueOnce(new TypeError('network'))
  const play = vi
    .spyOn(client, 'play')
    .mockRejectedValue(new EngineError(501, 'POST /play: {"detail":"Playback unavailable"}'))
  render(<App client={client} />)
  expect(screen.getAllByText(/Connecting to engine/).length).toBeGreaterThan(0)
  act(() => client.store.setState({ status: 'offline' }))
  expect(screen.getAllByText(/Offline.*Reconnecting/).length).toBeGreaterThan(0)
  key(' ')
  expect(play).not.toHaveBeenCalled()
  act(() => client.store.setState({ status: 'online' }))
  expect(screen.getByText('Loading decks…')).toBeTruthy()
  await screen.findByText(/Could not load the decks/)
  click('Retry')
  await screen.findByText('Choose folder')
  key(' ')
  await screen.findByText(/Command failed.*Playback unavailable/)
  click('Dismiss error')
  expect(screen.queryByRole('alert')).toBeNull()
})

test('a failed match confirmation leaves the suggestion available to reject', async () => {
  const client = setup()
  const item = { position: 7, title: 'Original', artists: ['Artist'], album: null, duration_s: 200 }
  const entry = { item, score: 81, track_id: warm.track.id }
  const report = { playlist_id: 'test', matched: [], missing: [], fuzzy: [entry] }
  vi.spyOn(client, 'importPlaylist').mockResolvedValue({
    import: { playlist_id: 'test', items: [item], imported_at: '', name: 'Club' },
    report
  })
  vi.spyOn(client, 'tracks').mockResolvedValue([{ track: warm.track, palette: null }])
  const confirm = vi
    .spyOn(client, 'confirmMatch')
    .mockRejectedValueOnce(new Error('Try again.'))
    .mockResolvedValueOnce({ ...report, fuzzy: [], missing: [{ ...entry, track_id: null }] })
  render(<App client={client} />)
  await screen.findByText('Choose folder')
  click('Settings')
  fireEvent.change(screen.getByLabelText('YT Music playlist'), { target: { value: 'club' } })
  click('Match playlist')
  await screen.findByText(warm.track.path)
  click('Reject')
  await screen.findByText(/Could not update the playlist/)
  click('Reject')
  await screen.findByText('Missing · 1')
  expect(screen.queryByText('Reject')).toBeNull()
  expect(confirm).toHaveBeenCalledWith({ playlist_id: 'test', position: 7, accept: false })
})

test('shortcuts ignore fields and modifiers, preferences are forwarded, full screen wakes on motion', async () => {
  const client = setup()
  const skip = vi.spyOn(client, 'skip').mockResolvedValue({ ok: true })
  const play = vi.spyOn(client, 'play').mockResolvedValue({ ok: true })
  vi.stubGlobal('matchMedia', () => ({
    matches: true,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn()
  }))
  render(<App client={client} />)
  await screen.findByText('Choose folder')
  click('Settings')
  const field = screen.getByLabelText('YT Music playlist')
  for (const shortcut of [' ', 'n', 'l', 'g', '0', '1', '2', '3', 'q', 'f']) key(shortcut, field)
  fireEvent.keyDown(window, { key: 'n', ctrlKey: true })
  expect(skip).not.toHaveBeenCalled()
  expect(play).not.toHaveBeenCalled()
  expect(screen.getByRole('complementary', { name: 'Settings' })).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Quality'), { target: { value: 'Ultra' } })
  fireEvent.click(screen.getByLabelText('Background cover'))
  expect(screen.getByTestId('viz').dataset).toMatchObject({
    quality: 'Ultra',
    cover: 'false',
    reduced: 'true'
  })
  key('f')
  expect(document.querySelector('.quiet')).toBeTruthy()
  expect(screen.getByTestId('viz').dataset.expanded).toBe('true')
  fireEvent.mouseMove(window)
  expect(document.querySelector('.quiet')).toBeNull()
  expect(screen.getByTestId('viz').dataset.expanded).toBe('false')
  key('Escape')
  expect(button('Full screen')).toBeTruthy()
})

test('contrast guard and all three live palettes', async () => {
  const client = setup()
  vi.mocked(client.library).mockResolvedValue({ ...unset, status: 'ok' })
  vi.mocked(client.state).mockResolvedValue({ ...state, library_count: 3 })
  vi.stubGlobal(
    'URL',
    class extends URL {
      static revokeObjectURL = vi.fn()
    }
  )
  const { container } = render(<App client={client} />)
  await screen.findByText('Press play to start your set.')
  for (const fixture of [warm, violet, cyan]) {
    const now = fixture as NowPlayingEvent
    await act(async () => {
      client.store.setState({ nowPlaying: now })
    })
    const shell = container.querySelector('main')!
    const vars = ['--accent', '--accent-2', '--accent-glow']
    expect(vars.map((v) => shell.style.getPropertyValue(v))).toEqual(
      fixture.palette.colors.slice(0, 3).map((c) => c.hex)
    )
    expect(client.imageUrl).toHaveBeenCalledWith(fixture.cover_url)
  }
  const palette = structuredClone(warm.palette) as NowPlayingEvent['palette']
  palette.colors[0].oklab = [0.2, 0.4, -0.2]
  const result = accents(palette)['--accent']
  expect(result.startsWith('oklab(0.72 ')).toBe(true)
  const [, a, b] = result.slice(6, -1).split(' ').map(Number)
  expect(a!).toBeLessThan(0.4)
  expect(a! / b!).toBeCloseTo(-2)
})

test('playheads use rate and audible time and stay put on a paused deck', () => {
  const live = { ...deck, playing: true, position_s: 11, rate: 1.2, engine_ms: 2000 }
  expect(position(live, 2500)).toBeCloseTo(11.6)
  expect(position({ ...live, playing: false }, 2500)).toBe(11)
  expect(position(live, null)).toBe(11)
})

const libraryOk = { status: 'ok' as const, path: 'D:\\Music', audio_files: 3, message: '3 tracks' }
const playingSong = { ...warm, cover_url: null } as NowPlayingEvent
const detail: TrackDetail = {
  track: warm.track,
  analysis: analysis as Analysis,
  waveform: { track_id: warm.track.id, duration_s: 180, version: 1, peaks: [0.5], low: [0.2] },
  palette: null,
  vibe: null
}
const liveDeck = { ...deck, track_id: warm.track.id, gain: 1, playing: true }
const liveState = { ...state, deck_a: liveDeck, playing: true, library_count: 3 }

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}
async function mount(client: EngineClient) {
  await act(async () => {
    render(<App client={client} />)
  })
}
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}
function clock(
  client: EngineClient,
  ms: number,
  a = deck as AppState['deck_a'],
  b = deck as AppState['deck_b']
) {
  act(() =>
    client.store.setState({
      clock: {
        type: 'clock',
        engine_ms: ms,
        output_latency_ms: 0,
        deck_a: { ...a, engine_ms: ms },
        deck_b: { ...b, engine_ms: ms }
      }
    })
  )
}

test('an accepted folder polls until the scan finishes, without dropping state or retrying after success', async () => {
  vi.useFakeTimers()
  const client = setup()
  vi.spyOn(client, 'setLibrary').mockResolvedValue(libraryOk)
  pickFolder.mockResolvedValue(libraryOk.path)
  await mount(client)
  await act(async () => {
    click('Choose folder')
  })
  expect(screen.queryByText('Choose folder')).toBeNull()
  expect(screen.getByText('Scanning your music…')).toBeTruthy()
  expect(client.state).toHaveBeenCalledTimes(2)
  vi.mocked(client.state).mockRejectedValueOnce(new Error('Temporary failure'))
  await advance(1500)
  expect(screen.getByText('Scanning your music…')).toBeTruthy()
  expect((button('Play') as HTMLButtonElement).disabled).toBe(false)
  const next = deferred<AppState>()
  vi.mocked(client.state).mockReturnValueOnce(next.promise)
  await advance(1500)
  expect(screen.getByText('Scanning your music…')).toBeTruthy()
  expect(screen.queryByText('Loading decks…')).toBeNull()
  await act(async () => next.resolve({ ...state, library_count: 3 }))
  expect(screen.getByText('Press play to start your set.')).toBeTruthy()
  await advance(5000)
  expect(client.state).toHaveBeenCalledTimes(4)
})

test('missing configured folder can be rechecked, and never replaces a playing song', async () => {
  const client = setup()
  vi.mocked(client.library)
    .mockResolvedValueOnce({ ...libraryOk, status: 'missing', message: 'Drive missing' })
    .mockResolvedValue(libraryOk)
  vi.mocked(client.state).mockResolvedValue(liveState)
  vi.spyOn(client, 'track').mockResolvedValue(detail)
  client.store.setState({ nowPlaying: playingSong })
  await mount(client)
  expect(screen.getByRole('heading', { name: warm.track.title })).toBeTruthy()
  expect(screen.queryByText('Point me at your music folder')).toBeNull()
  click('Settings')
  expect(screen.getByText('Drive missing')).toBeTruthy()
  const set = vi.spyOn(client, 'setLibrary').mockResolvedValue(libraryOk)
  await act(async () => {
    click('Check again')
  })
  expect(set).toHaveBeenCalledWith(libraryOk.path)
  expect(screen.getByText('3 tracks')).toBeTruthy()
  expect(screen.getByRole('heading', { name: warm.track.title })).toBeTruthy()
})

test('clock and REST updates respect the last command, lock and chaos refresh on focus', async () => {
  const client = setup()
  vi.spyOn(client, 'engineMs').mockReturnValue(2000)
  vi.spyOn(client, 'pause').mockResolvedValue({ ok: true })
  vi.spyOn(client, 'track').mockResolvedValue(detail)
  const moving = { ...deck, track_id: warm.track.id, playing: true }
  await mount(client)
  clock(client, 1000, deck, moving)
  expect(button('Pause')).toBeTruthy()
  vi.mocked(client.state).mockResolvedValue({ ...state, locked: true, chaos: 1 })
  await act(async () => {
    click('Pause')
  })
  expect(client.state).toHaveBeenCalledTimes(2)
  expect(button('Lock').getAttribute('aria-pressed')).toBe('true')
  clock(client, 1900, moving)
  expect(button('Play')).toBeTruthy()
  clock(client, 2200, moving)
  expect(button('Pause')).toBeTruthy()
  vi.mocked(client.state).mockResolvedValue({ ...state, chaos: 3 })
  await act(async () => {
    fireEvent.focus(window)
  })
  expect(client.state).toHaveBeenCalledTimes(3)
  expect(button('Lock').getAttribute('aria-pressed')).toBe('false')
  expect(button('Chaos 3').getAttribute('aria-pressed')).toBe('true')
  expect(button('Pause')).toBeTruthy()
  clock(client, 3000, { ...liveDeck, playing: false })
  expect(button('Play')).toBeTruthy()
})

test('Play stays on while the first song loads, and /state can still stop it', async () => {
  vi.useFakeTimers()
  const client = setup()
  vi.mocked(client.library).mockResolvedValue(libraryOk)
  vi.mocked(client.state).mockResolvedValue({ ...state, library_count: 3 })
  vi.spyOn(client, 'play').mockResolvedValue({ ok: true })
  await mount(client)
  vi.mocked(client.state).mockResolvedValue({ ...state, playing: true, library_count: 3 })
  await act(async () => {
    click('Play')
  })
  clock(client, 5000)
  clock(client, 6000)
  expect(button('Pause')).toBeTruthy()
  vi.mocked(client.state).mockResolvedValue({ ...state, library_count: 3 })
  await advance(1500)
  expect(button('Play')).toBeTruthy()
})

test('a rejected folder never hides a library that still works', async () => {
  const client = setup()
  vi.mocked(client.library).mockResolvedValue(libraryOk)
  vi.mocked(client.state).mockResolvedValue({ ...state, library_count: 3 })
  vi.spyOn(client, 'setLibrary').mockResolvedValue({
    ...libraryOk,
    status: 'unreadable',
    message: 'No access'
  })
  pickFolder.mockResolvedValueOnce('E:\\Bad').mockResolvedValueOnce(null)
  client.store.setState({ nowPlaying: playingSong })
  await mount(client)
  click('Settings')
  await act(async () => {
    click('Change folder')
  })
  expect(screen.getByText('No access')).toBeTruthy()
  click('Settings')
  expect(screen.getByRole('heading', { name: warm.track.title })).toBeTruthy()
  expect(screen.queryByText('Point me at your music folder')).toBeNull()
  click('Settings')
  await act(async () => {
    click('Change folder')
  })
  expect(screen.queryByText('No access')).toBeNull()
})

test('a slow grid save leaves another open editor alone', async () => {
  const client = setup()
  const second = { ...liveDeck, track_id: violet.track.id, gain: 0, playing: false }
  vi.mocked(client.state).mockResolvedValue({ ...liveState, deck_b: second })
  vi.spyOn(client, 'track').mockImplementation(async (id) =>
    id === warm.track.id ? detail : { ...detail, track: violet.track }
  )
  const slow = deferred<{ ok: boolean }>()
  vi.spyOn(client, 'grid').mockReturnValue(slow.promise)
  await mount(client)
  click('Adjust deck A beat grid')
  click('Save grid')
  click('Close grid editor')
  expect(screen.queryByRole('dialog')).toBeNull()
  click('Adjust deck B beat grid')
  await act(async () => slow.resolve({ ok: true }))
  expect(screen.getByRole('dialog').textContent).toContain(violet.track.title)
})

test('busy buttons retain focus and a second Space stays local', async () => {
  const client = setup()
  const request = deferred<{ ok: boolean }>()
  const skip = vi.spyOn(client, 'skip').mockReturnValue(request.promise)
  const play = vi.spyOn(client, 'play').mockResolvedValue({ ok: true })
  await mount(client)
  const control = button('Skip') as HTMLButtonElement
  control.focus()
  fireEvent.click(control)
  expect(control.disabled).toBe(false)
  expect(control.getAttribute('aria-disabled')).toBe('true')
  expect(document.activeElement).toBe(control)
  key(' ', document.activeElement!)
  fireEvent.click(control)
  expect(skip).toHaveBeenCalledOnce()
  await act(async () => request.resolve({ ok: true }))
  expect(document.activeElement).toBe(control)
  key(' ', document.activeElement!)
  expect(play).not.toHaveBeenCalled()
})

test('next_up starts before Now Playing mounts and keeps time through remounts and state refresh', async () => {
  vi.useFakeTimers()
  const client = setup()
  vi.mocked(client.library).mockResolvedValue(libraryOk)
  vi.mocked(client.state).mockResolvedValue({ ...state, playing: true, library_count: 3 })
  await mount(client)
  const next = {
    track: violet.track,
    transition: { from_id: warm.track.id, transition: 'bass_swap' },
    starts_in_s: 20
  } as NextUpEvent
  act(() => client.store.setState({ nextUp: next }))
  await advance(3200)
  act(() => client.store.setState({ nowPlaying: playingSong }))
  expect(screen.getByText('0:17')).toBeTruthy()
  act(() => client.store.setState({ nowPlaying: null }))
  await advance(3000)
  act(() => client.store.setState({ nowPlaying: playingSong }))
  const refresh = deferred<AppState>()
  vi.mocked(client.state).mockReturnValueOnce(refresh.promise)
  fireEvent.focus(window)
  expect(screen.getByText('0:14')).toBeTruthy()
  await advance(1000)
  await act(async () => refresh.resolve({ ...state, playing: true, library_count: 3 }))
  expect(screen.getByText('0:13')).toBeTruthy()
})

test('playhead freezes and resumes without waiting for a clock or REST response', async () => {
  vi.useFakeTimers()
  const client = setup()
  vi.mocked(client.state)
    .mockResolvedValueOnce(liveState)
    .mockReturnValue(new Promise<AppState>(() => {}))
  vi.spyOn(client, 'track').mockResolvedValue(detail)
  vi.spyOn(client, 'engineMs').mockImplementation(() => performance.now())
  vi.spyOn(client, 'audibleMs').mockImplementation(() => performance.now())
  vi.spyOn(client, 'pause').mockResolvedValue({ ok: true })
  vi.spyOn(client, 'play').mockResolvedValue({ ok: true })
  await mount(client)
  const transform = () => document.querySelector<HTMLElement>('.progress')!.style.transform
  await advance(300)
  await act(async () => {
    click('Pause')
  })
  const frozen = transform()
  await advance(300)
  expect(transform()).toBe(frozen)
  await act(async () => {
    click('Play')
  })
  expect(transform()).toBe(frozen)
  await advance(300)
  expect(transform()).not.toBe(frozen)
})

test('10,000 search hits render only 150 and Escape closes the drawer from search', async () => {
  const client = setup()
  const results = Array.from({ length: 10000 }, (_, i) => ({
    track: { ...warm.track, id: String(i) },
    palette: null
  }))
  vi.spyOn(client, 'tracks').mockResolvedValue(results)
  await mount(client)
  key('q')
  await act(async () => {
    click('Find tracks')
  })
  expect(client.tracks).toHaveBeenCalledWith('')
  expect(document.querySelectorAll('.results .entry')).toHaveLength(150)
  expect(screen.getByText(/9850 more/)).toBeTruthy()
  key('Escape', screen.getByLabelText('Search library'))
  expect(screen.queryByRole('complementary')).toBeNull()
})

test('partial analysis polls both missing fields without clearing data and stops when complete', async () => {
  vi.useFakeTimers()
  const client = setup()
  vi.mocked(client.state).mockResolvedValue({
    ...liveState,
    playing: false,
    deck_a: { ...liveDeck, playing: false }
  })
  const refresh = deferred<TrackDetail>()
  const get = vi
    .spyOn(client, 'track')
    .mockResolvedValueOnce({ ...detail, waveform: null })
    .mockResolvedValueOnce({ ...detail, analysis: null })
    .mockReturnValueOnce(refresh.promise)
  await mount(client)
  expect(screen.getByText('Waiting for analysis')).toBeTruthy()
  await advance(6000)
  const wave = screen.getByLabelText('Ember Street waveform')
  expect((button('Adjust deck A beat grid') as HTMLButtonElement).disabled).toBe(true)
  await advance(6000)
  expect(screen.getByLabelText('Ember Street waveform')).toBe(wave)
  await act(async () => refresh.resolve(detail))
  expect((button('Adjust deck A beat grid') as HTMLButtonElement).disabled).toBe(false)
  await advance(12000)
  expect(get).toHaveBeenCalledTimes(3)
})

test('grid editor stays pinned across a track change', async () => {
  const client = setup()
  vi.mocked(client.state).mockResolvedValue(liveState)
  vi.spyOn(client, 'track')
    .mockResolvedValueOnce(detail)
    .mockResolvedValue({ ...detail, track: violet.track })
  const save = vi.spyOn(client, 'grid').mockResolvedValue({ ok: true })
  await mount(client)
  click('Adjust deck A beat grid')
  click('Nudge later by 10 ms')
  clock(client, 1000, { ...liveDeck, track_id: violet.track.id })
  await screen.findByLabelText('Neon Violet waveform')
  expect(screen.getByRole('dialog').textContent).toContain(warm.track.title)
  await act(async () => {
    click('Save grid')
  })
  expect(save).toHaveBeenCalledWith({ track_id: warm.track.id, offset_s: 0.01, downbeat_index: 0 })
})

test('checkbox and select keep native Space while other shortcuts work', async () => {
  const client = setup()
  const skip = vi.spyOn(client, 'skip').mockResolvedValue({ ok: true })
  const play = vi.spyOn(client, 'play').mockResolvedValue({ ok: true })
  await mount(client)
  click('Settings')
  for (const field of [screen.getByLabelText('Quality'), screen.getByLabelText('Background cover')]) {
    field.focus()
    expect(key(' ', field)).toBe(true)
    await act(async () => {
      key('n', field)
    })
  }
  // N on the select picks an option instead.
  expect(skip).toHaveBeenCalledTimes(1)
  expect(play).not.toHaveBeenCalled()
})

test('QR retry and reconnect each request a fresh image', async () => {
  const client = setup()
  vi.stubGlobal(
    'URL',
    class extends URL {
      static revokeObjectURL = vi.fn()
    }
  )
  vi.mocked(client.imageUrl).mockRejectedValueOnce(new Error('Unavailable'))
  await mount(client)
  key('q')
  await act(async () => {
    click('Requests')
  })
  expect(screen.getByText(/Could not load the request code/)).toBeTruthy()
  await act(async () => {
    click('Retry')
  })
  expect(screen.getByAltText('QR code for song requests')).toBeTruthy()
  act(() => client.store.setState({ status: 'offline' }))
  expect(screen.queryByAltText('QR code for song requests')).toBeNull()
  await act(async () => {
    client.store.setState({ status: 'online' })
  })
  expect(screen.getByAltText('QR code for song requests')).toBeTruthy()
  expect(client.imageUrl).toHaveBeenCalledTimes(3)
  expect(client.imageUrl).toHaveBeenLastCalledWith('/api/qr')
})

test('the grid editor starts on the beat that starts the phrases', () => {
  const grid = analysis as Analysis
  const beats = Array.from({ length: 160 }, (_, i) => i / 2)
  const downbeats = beats.filter((_, i) => i % 4 === 2)
  // Bar 9 is a phrase moved onto a section change. The pattern is 0, 8, 16...
  const song = { ...grid, beats, downbeats, phrases: [0, 9, 16, 24], grid_override: null }
  expect(phraseBeat(song)).toBe(2)
  expect(phraseBeat({ ...song, phrases: [3, 11, 19] })).toBe(14)
  expect(phraseBeat({ ...song, grid_override: { offset_s: 0, downbeat_index: 7 } })).toBe(7)
})

// Run the repository's fixture server directly. No Electron, audio devices or real library.
test('shell drives mock REST routes and receives queue, track and decision broadcasts', async () => {
  const child = spawn(
    process.execPath,
    [resolve(import.meta.dirname, '../../../scripts/mock-engine.mjs'), '--exit-with-parent'],
    { windowsHide: true }
  )
  let client: EngineClient | undefined
  try {
    const [line] = await once(child.stdout, 'data')
    vi.stubGlobal('WebSocket', createRequire(import.meta.url)('ws'))
    client = new EngineClient(Number(String(line).trim().split(' ')[1]), 'dev')
    vi.stubGlobal(
      'URL',
      class extends URL {
        static createObjectURL = () => 'blob:test'
        static revokeObjectURL = vi.fn()
      }
    )
    const grid = vi.spyOn(client, 'grid')
    const confirm = vi.spyOn(client, 'confirmMatch')
    const images = vi.spyOn(client, 'imageUrl')
    client.connect()
    const { container } = render(<App client={client} />)
    expect(container.querySelector('.title-bar')).toBeTruthy()
    expect(screen.getByTestId('viz')).toBeTruthy()
    await screen.findByRole('heading', { name: 'Ember Street' })
    await screen.findByLabelText('Neon Violet waveform')
    const detail = await client.track(warm.track.id)
    const ctx = {
      scale: vi.fn(),
      fillRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      fill: vi.fn()
    }
    const canvas = document.createElement('canvas')
    Object.defineProperties(canvas, {
      clientWidth: { value: 800 },
      clientHeight: { value: 48 },
      getContext: { value: () => ctx }
    })
    paintWave(canvas, detail)
    expect(ctx.fill).toHaveBeenCalledTimes(detail.analysis!.phrases.length)
    expect(ctx.fillRect.mock.calls.length).toBeGreaterThan(800 + detail.analysis!.beats.length)
    expect(container.querySelectorAll('.vocals')).toHaveLength(4)
    const ready = () => waitFor(() => expect(button('Skip').getAttribute('aria-disabled')).toBe('false'))
    key(' ')
    await screen.findByRole('button', { name: 'Play' })
    click('Play')
    await screen.findByRole('button', { name: 'Pause' })
    for (const level of [0, 1, 2, 3]) {
      key(String(level))
      await waitFor(() => expect(button('Chaos ' + level).getAttribute('aria-pressed')).toBe('true'))
    }
    key('l')
    await waitFor(() => expect(button('Lock').getAttribute('aria-pressed')).toBe('true'))
    key('g')
    await ready()
    expect(await client.state()).toMatchObject({ locked: true, playing: true, chaos: 3 })
    click('Decision log')
    await screen.findByText('Go crazy pressed')
    click('Adjust deck A beat grid')
    key('n')
    click('Nudge earlier by 10 ms')
    fireEvent.change(screen.getByLabelText(/Beat that starts a phrase/), { target: { value: '2' } })
    click('Save grid')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(grid).toHaveBeenCalledWith({ track_id: warm.track.id, offset_s: -0.01, downbeat_index: 2 })
    key('q')
    fireEvent.change(screen.getByLabelText('Search library'), { target: { value: 'Ember' } })
    click('Find tracks')
    fireEvent.click(await screen.findByRole('button', { name: 'Play Ember Street next' }))
    await screen.findByText(/will play next/)
    click('Add Ember Street to end')
    await screen.findByText(/added to the queue/)
    await screen.findByText('Up next · 4')
    click('Requests')
    expect(screen.getByLabelText('1 vote')).toBeTruthy()
    expect(images).toHaveBeenCalledWith('/api/qr')
    click('Playlist')
    fireEvent.change(screen.getByLabelText('YT Music playlist'), { target: { value: 'fixtures' } })
    click('Match playlist')
    await screen.findByText('Not In Your Folder')
    await waitFor(() => expect((button('Accept') as HTMLButtonElement).disabled).toBe(false))
    click('Accept')
    await screen.findByText('Matched · 2')
    expect(confirm).toHaveBeenCalledWith({ playlist_id: 'mock', position: 1, accept: true })
    click('Settings')
    pickFolder.mockResolvedValue('D:\\Music')
    click('Change folder')
    await screen.findByText('D:\\Music')
    await ready()
    key('n')
    await screen.findByRole('heading', { name: 'Neon Violet' })
    click('Decision log')
    expect(within(screen.getByRole('complementary')).getByText(/Skipped by you/)).toBeTruthy()
  } finally {
    cleanup()
    client?.close()
    child.stdin.end()
  }
})
