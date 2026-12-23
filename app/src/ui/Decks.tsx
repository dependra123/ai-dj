import { Minus, Plus, ScanLine, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useStore } from 'zustand'
import type { Analysis, AppState, DeckState, TrackDetail } from '../shared/contracts'
import type { EngineClient } from '../shared/engine-client'
import { time, useAction, useLoad, usePoll } from './hooks'
import { paintWave, position } from './waveform'

// The beat that starts the 8-bar phrases now, so saving without touching it changes nothing.
export function phraseBeat({ beats, downbeats, phrases, grid_override }: Analysis) {
  if (grid_override) return grid_override.downbeat_index
  const count = Array<number>(8).fill(0)
  // Single phrases can sit a bar off the pattern, so go by the most common position.
  for (const bar of phrases) count[bar % 8]!++
  return Math.max(0, beats.indexOf(downbeats[count.indexOf(Math.max(...count))]!))
}

function GridEditor({
  detail,
  client,
  close,
  saved
}: {
  detail: TrackDetail
  client: EngineClient
  close: () => void
  saved: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const grid = detail.analysis?.grid_override
  const [ms, setMs] = useState(String(Math.round((grid?.offset_s ?? 0) * 1000)))
  const [index, setIndex] = useState(String(detail.analysis ? phraseBeat(detail.analysis) : 0))
  const action = useAction()
  useEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])
  return (
    <dialog ref={dialog} aria-labelledby="grid-heading" onCancel={close}>
      <div className="row">
        <h2 id="grid-heading">Adjust beat grid</h2>
        <button aria-label="Close grid editor" onClick={close}>
          <X />
        </button>
      </div>
      <p className="wrap">
        {detail.track.title} · {detail.track.artist}
      </p>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          void action.run(async () => {
            await client.grid({
              track_id: detail.track.id,
              offset_s: Number(ms) / 1000,
              downbeat_index: Number(index)
            })
            saved()
            close()
          })
        }}
      >
        <label htmlFor="offset">Grid offset (ms)</label>
        <div className="row">
          <button
            type="button"
            aria-label="Nudge earlier by 10 ms"
            onClick={() => setMs(String(Number(ms) - 10))}
          >
            <Minus />
          </button>
          <input id="offset" type="number" required value={ms} onChange={(e) => setMs(e.target.value)} />
          <button
            type="button"
            aria-label="Nudge later by 10 ms"
            onClick={() => setMs(String(Number(ms) + 10))}
          >
            <Plus />
          </button>
        </div>
        <label htmlFor="downbeat">Beat that starts a phrase (first beat is 0)</label>
        <input
          id="downbeat"
          type="number"
          min="0"
          step="1"
          required
          value={index}
          onChange={(e) => setIndex(e.target.value)}
        />
        {action.error && <p role="alert">Could not save the grid. {action.error}</p>}
        <button className="primary" disabled={action.busy}>
          {action.busy ? 'Saving…' : 'Save grid'}
        </button>
      </form>
    </dialog>
  )
}

function Wave({ detail }: { detail: TrackDetail }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const node = canvas.current!
    const paint = () => paintWave(node, detail)
    paint()
    const observer = new ResizeObserver(paint)
    observer.observe(node)
    return () => observer.disconnect()
  }, [detail])
  const scale = 100 / detail.waveform!.duration_s
  return (
    <>
      <canvas ref={canvas} aria-label={detail.track.title + ' waveform'} />
      {detail.analysis?.vocal_spans.map(({ start, end }, i) => (
        <i
          key={i}
          className="vocals"
          style={{ left: start * scale + '%', width: (end - start) * scale + '%' }}
        />
      ))}
    </>
  )
}

type GridTarget = { detail: TrackDetail; saved: () => void }

function Deck({
  client,
  deck,
  name,
  online,
  edit,
  active
}: {
  client: EngineClient
  deck: DeckState
  name: string
  online: boolean
  edit: (target: GridTarget) => void
  active: boolean
}) {
  const id = deck.track_id
  const load = useCallback(() => client.track(id!), [client, id])
  const { data, error, loading, retry, pending } = useLoad(id && online ? load : null)
  usePoll(!!data && (!data.analysis || !data.waveform) && !pending, 6000, retry)
  const progress = useRef<HTMLDivElement>(null)
  const elapsed = useRef<HTMLSpanElement>(null)
  const duration = data?.waveform?.duration_s || data?.track.duration_s
  useEffect(() => {
    if (!duration || !online) return
    let frame = 0
    function draw() {
      if (!elapsed.current || !duration) return
      const seconds = Math.min(duration, position(deck, client.audibleMs()))
      const value = time(seconds)
      if (elapsed.current.textContent !== value) elapsed.current.textContent = value
      if (progress.current)
        progress.current.style.transform = 'translateX(' + (seconds / duration - 1) * 100 + '%)'
      if (deck.playing) frame = requestAnimationFrame(draw)
    }
    draw()
    return () => cancelAnimationFrame(frame)
  }, [client, deck, duration, online, data?.waveform])

  return (
    <div className={'deck' + (active ? ' active' : '')} role="group" aria-label={'Deck ' + name}>
      <div className="deck-info">
        <b className="letter mono">{name}</b>
        <div className="grow">
          <strong className="cut" title={data?.track.title}>
            {data?.track.title ?? 'Deck ' + name}
          </strong>
          <div className="mono">
            <span ref={elapsed} key={id && duration ? id : 'empty'} /> {duration ? '/ ' + time(duration) : ''}
          </div>
        </div>
      </div>
      <div className="wave">
        {data?.waveform?.peaks.length ? (
          <>
            <Wave detail={data} />
            <div className="progress" ref={progress} />
          </>
        ) : (
          <div className="wave-state">
            {!online
              ? 'Engine offline'
              : !id
                ? 'No track loaded'
                : loading
                  ? 'Loading waveform…'
                  : error
                    ? 'Could not load waveform.'
                    : 'Waiting for analysis'}
            {id && online && !loading && <button onClick={retry}>Retry</button>}
          </div>
        )}
      </div>
      <button
        aria-label={'Adjust deck ' + name + ' beat grid'}
        title="Adjust beat grid"
        disabled={!data?.analysis}
        onClick={() => data && edit({ detail: data, saved: retry })}
      >
        <ScanLine />
      </button>
    </div>
  )
}

function Crossfader({ client, playing }: { client: EngineClient; playing: boolean }) {
  const thumb = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let frame = 0
    function draw() {
      const value = client.telemetry.current?.crossfade
      if (thumb.current && value !== undefined)
        thumb.current.style.transform = 'translateX(' + value * 100 + '%)'
      if (playing) frame = requestAnimationFrame(draw)
    }
    draw()
    return () => cancelAnimationFrame(frame)
  }, [client, playing])
  return (
    <div className="fader" aria-label="Crossfader position" role="img">
      <div ref={thumb} />
    </div>
  )
}

export function Decks({
  client,
  state,
  online
}: {
  client: EngineClient
  state?: AppState
  online: boolean
}) {
  const [editing, setEditing] = useState<GridTarget>()
  const live = useStore(client.store, (s) => s.nowPlaying?.deck)
  return (
    <>
      {state && (
        <section className="glass decks" aria-label="Decks">
          <Deck
            edit={setEditing}
            key={'a' + state.deck_a.track_id}
            name="A"
            deck={state.deck_a}
            active={live === 'a'}
            client={client}
            online={online}
          />
          <Crossfader client={client} playing={online && state.playing} />
          <Deck
            edit={setEditing}
            key={'b' + state.deck_b.track_id}
            name="B"
            deck={state.deck_b}
            active={live === 'b'}
            client={client}
            online={online}
          />
        </section>
      )}
      {editing && (
        <GridEditor
          {...editing}
          client={client}
          close={() => setEditing((open) => (open === editing ? undefined : open))}
        />
      )}
    </>
  )
}
