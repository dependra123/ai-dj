import { Pencil, Play, Square, ThumbsDown, ThumbsUp, Trash2, Undo2 } from 'lucide-react'
import { useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from 'react'
import { EngineError, type EngineClient } from '../shared/engine-client'
import { useAction, useLoad } from './hooks'

// Local until the schemas have these (docs/contract-requests/n.md).
export interface RatingState {
  mix: string | null
  transition: string
  from_title: string
  to_title: string
  rating: 'up' | 'down' | null
  saved: boolean
  message: string
}
export interface SavedMix {
  id: string
  name: string
  recipe: { transition: string }
  created_at: string
  problem: string | null
}
type Thumb = 'up' | 'down' | 'undo'

export interface RatingsApi {
  rating(): Promise<RatingState>
  rate(mix: string, rating: Thumb): Promise<RatingState>
  list(): Promise<SavedMix[]>
  rename(id: string, name: string): Promise<unknown>
  remove(id: string): Promise<unknown>
  audio(id: string): Promise<ArrayBuffer>
}

export function ratingsApi(port: number, token: string): RatingsApi {
  async function call(method: 'GET' | 'POST', path: string, body?: unknown) {
    const headers: Record<string, string> = { Authorization: `Bearer ${token}` }
    if (body !== undefined) headers['Content-Type'] = 'application/json'
    const response = await fetch(`http://127.0.0.1:${port}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body)
    })
    if (!response.ok) throw new EngineError(response.status, `${method} ${path}: ${await response.text()}`)
    return response
  }
  const json = async <T,>(method: 'GET' | 'POST', path: string, body?: unknown) =>
    (await (await call(method, path, body)).json()) as T
  const one = (id: string) => `/favourites/${encodeURIComponent(id)}`
  return {
    rating: () => json<RatingState>('GET', '/ratings'),
    rate: (mix, rating) => json<RatingState>('POST', '/ratings', { mix, rating }),
    list: () => json<SavedMix[]>('GET', '/favourites'),
    rename: (id, name) => json('POST', one(id) + '/rename', { name }),
    remove: (id) => json('POST', one(id) + '/delete'),
    audio: async (id) => (await call('GET', one(id) + '/audio')).arrayBuffer()
  }
}

const thumbKeys: Record<string, Thumb> = { u: 'up', d: 'down', z: 'undo' }

/** Keys U, D and Z. Same rules as the other shortcuts: never while typing or in a dialog. */
function useThumbKeys(rate: (thumb: Thumb) => void) {
  const shortcut = useEffectEvent((e: KeyboardEvent) => {
    const thumb = thumbKeys[e.key.toLowerCase()]
    if (!thumb || e.defaultPrevented || e.isComposing || e.repeat) return
    if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || document.querySelector('dialog[open]')) return
    const el = e.target instanceof HTMLElement ? e.target : null
    if (el?.closest('input,textarea,select,[contenteditable]:not([contenteditable="false"])')) return
    e.preventDefault()
    rate(thumb)
  })
  useEffect(() => {
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [])
}

/** The thumbs and the list share this, so a thumbs up shows in the list at once. */
export function useFavourites(client: EngineClient, online: boolean, given?: RatingsApi) {
  const api = useMemo(() => given ?? ratingsApi(window.dj.port, window.dj.token), [given])
  const [changes, setChanges] = useState(0)
  const [mixes, setMixes] = useState(0)
  useEffect(
    () =>
      client.on('transition', (event) => {
        if (event.phase === 'start') setMixes((n) => n + 1)
      }),
    [client]
  )
  // A new function is a new load, which drops what the last mix said.
  const loadRating = useMemo(() => (mixes >= 0 && online ? () => api.rating() : null), [api, online, mixes])
  const rating = useLoad(loadRating)
  const action = useAction()
  const state = rating.data
  function rate(thumb: Thumb) {
    const mix = state?.mix
    if (!mix || (thumb === 'undo' && !state.rating)) return
    void action.run(async () => {
      try {
        rating.replace(await api.rate(mix, thumb))
        setChanges((n) => n + 1)
      } catch (error) {
        rating.retry()
        throw error
      }
    })
  }
  useThumbKeys(rate)
  return { api, client, online, state, rate, action, changes, loadError: rating.error, retry: rating.retry }
}

export type FavouritesModel = ReturnType<typeof useFavourites>

export function RateBar({ model }: { model: FavouritesModel }) {
  const { state, rate, action, online, loadError, retry } = model
  const off = !online || !state?.mix || action.busy
  const what = state?.mix ? `${state.from_title} into ${state.to_title}` : (state?.message ?? '')
  const note = action.busy ? 'Saving…' : action.error || (state?.mix ? state.message : '')
  return (
    <div className="glass utilities" role="group" aria-label="Rate the last mix" title={what}>
      <button
        aria-label="Thumbs up"
        title="Thumbs up (U)"
        aria-pressed={state?.rating === 'up'}
        disabled={off}
        onClick={() => rate('up')}
      >
        <ThumbsUp />
      </button>
      <button
        aria-label="Thumbs down"
        title="Thumbs down (D)"
        aria-pressed={state?.rating === 'down'}
        disabled={off}
        onClick={() => rate('down')}
      >
        <ThumbsDown />
      </button>
      <button
        aria-label="Undo rating"
        title="Undo rating (Z)"
        disabled={off || !state?.rating}
        onClick={() => rate('undo')}
      >
        <Undo2 />
      </button>
      {note && (
        <small role="status" className="cut" style={{ maxWidth: '16em' }} title={note}>
          {note}
        </small>
      )}
      {loadError && (
        <>
          <small role="alert" className="cut" style={{ maxWidth: '16em' }} title={loadError}>
            Could not read the rating. {loadError}
          </small>
          <button onClick={retry}>Retry rating</button>
        </>
      )}
    </div>
  )
}

/** Plays a saved mix in the window. The set is paused first, so the two never sound together. */
function usePreview(client: EngineClient, api: RatingsApi) {
  const [playing, setPlaying] = useState<string>()
  const context = useRef<AudioContext | null>(null)
  const wanted = useRef(0)
  const resume = useRef(false)
  const [error, setError] = useState('')
  const stop = useCallback(() => {
    wanted.current++
    void context.current?.close()
    context.current = null
    setPlaying(undefined)
    if (resume.current) {
      resume.current = false
      void client.play().catch(() => setError('Could not resume the set. Press Play to retry.'))
    }
  }, [client])
  useEffect(() => stop, [stop])
  async function play(id: string) {
    // Switching previews keeps the same pause until the last one finishes.
    const pausedHere = resume.current
    resume.current = false
    stop()
    resume.current = pausedHere
    const turn = wanted.current
    setError('')
    try {
      const state = pausedHere ? null : await client.state()
      if (turn !== wanted.current) return
      if (state?.playing) {
        await client.pause()
        if (turn !== wanted.current) {
          await client.play()
          return
        }
        resume.current = true
      }
      const bytes = await api.audio(id)
      if (turn !== wanted.current) return
      const audio = new AudioContext()
      context.current = audio
      const source = audio.createBufferSource()
      source.buffer = await audio.decodeAudioData(bytes)
      if (turn !== wanted.current) return
      source.connect(audio.destination)
      source.onended = () => {
        if (turn === wanted.current) stop()
      }
      source.start()
      setPlaying(id)
    } catch (cause) {
      if (turn === wanted.current) stop()
      throw cause
    }
  }
  return { playing, play, stop, error }
}

function Entry({
  mix,
  model,
  preview,
  action,
  changed
}: {
  mix: SavedMix
  model: FavouritesModel
  preview: ReturnType<typeof usePreview>
  action: ReturnType<typeof useAction>
  changed: () => void
}) {
  const [mode, setMode] = useState<'view' | 'rename' | 'delete'>('view')
  const [name, setName] = useState(mix.name)
  const off = !model.online || action.busy
  const playing = preview.playing === mix.id
  function send(task: () => Promise<unknown>) {
    void action.run(async () => {
      await task()
      setMode('view')
      changed()
    })
  }
  return (
    <li className="entry stack">
      {mode === 'rename' ? (
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault()
            if (name.trim()) send(() => model.api.rename(mix.id, name.trim()))
          }}
        >
          <input
            aria-label="Favourite name"
            autoFocus
            value={name}
            maxLength={120}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault()
                setMode('view')
              }
            }}
          />
          <button className="surface" disabled={off || !name.trim()}>
            Save
          </button>
          <button type="button" onClick={() => setMode('view')}>
            Cancel
          </button>
        </form>
      ) : (
        <div className="row">
          <div className="grow">
            <strong className="cut" title={mix.name}>
              {mix.name}
            </strong>
            <span className="cut">{mix.recipe.transition.replaceAll('_', ' ')}</span>
          </div>
          <button
            aria-label={(playing ? 'Stop ' : 'Play ') + mix.name}
            title={playing ? 'Stop' : 'Listen. Pauses the set.'}
            disabled={!playing && off}
            onClick={() => {
              if (playing) preview.stop()
              else
                void action.run(async () => {
                  try {
                    await preview.play(mix.id)
                  } finally {
                    changed()
                  }
                })
            }}
          >
            {playing ? <Square /> : <Play />}
          </button>
          <button
            aria-label={'Rename ' + mix.name}
            title="Rename"
            disabled={off}
            onClick={() => {
              setName(mix.name)
              setMode('rename')
            }}
          >
            <Pencil />
          </button>
          <button
            aria-label={'Delete ' + mix.name}
            title="Delete"
            disabled={off}
            onClick={() => setMode('delete')}
          >
            <Trash2 />
          </button>
        </div>
      )}
      {mix.problem && (
        <p className="wrap" style={{ color: 'var(--danger)' }}>
          {mix.problem}
        </p>
      )}
      {mode === 'delete' && (
        <div className="row" role="group" aria-label="Confirm delete">
          <span>Delete this favourite?</span>
          <button autoFocus onClick={() => setMode('view')}>
            Keep
          </button>
          <button
            className="surface"
            disabled={off}
            onClick={() => {
              if (playing) preview.stop()
              send(() => model.api.remove(mix.id))
            }}
          >
            Delete
          </button>
        </div>
      )}
    </li>
  )
}

export function Favourites({ model }: { model: FavouritesModel }) {
  const { api, client, online, changes } = model
  const load = useMemo(() => (changes >= 0 && online ? () => api.list() : null), [api, online, changes])
  const { data, loading, error, retry } = useLoad(load)
  const preview = usePreview(client, api)
  const action = useAction()
  if (!online) return <p role="status">Favourites are unavailable offline.</p>
  return (
    <div className="stack">
      {loading && <p role="status">Loading favourites…</p>}
      {error && (
        <div role="alert">
          Could not load favourites. {error} <button onClick={retry}>Retry</button>
        </div>
      )}
      {preview.error && <p role="alert">{preview.error}</p>}
      {action.error && <p role="alert">{action.error}</p>}
      {action.busy && <p role="status">Working…</p>}
      {data && !data.length && <p>No favourites yet. Thumbs up a mix to save it here.</p>}
      {!!data?.length && (
        <ol>
          {data.map((mix) => (
            <Entry key={mix.id} mix={mix} model={model} preview={preview} action={action} changed={retry} />
          ))}
        </ol>
      )}
    </div>
  )
}
