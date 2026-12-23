import { Check, ChevronDown, ChevronRight, X } from 'lucide-react'
import { useCallback, useMemo, useState } from 'react'
import type { MatchEntry, PlaylistImportResult } from '../shared/contracts'
import type { EngineClient } from '../shared/engine-client'
import { useAction, useLoad } from './hooks'

export function usePlaylist(client: EngineClient, online: boolean, openReport: () => void) {
  const [url, setUrl] = useState(() => localStorage.getItem('dj.playlist') ?? '')
  const [result, setResult] = useState<PlaylistImportResult>()
  const action = useAction()
  function match() {
    if (!url.trim()) return
    void action.run(async () => {
      const response = await client.importPlaylist(url.trim())
      setResult(response)
      localStorage.setItem('dj.playlist', url.trim())
      openReport()
    })
  }
  function confirm(position: number, accept: boolean) {
    if (!result) return
    void action.run(async () => {
      const report = await client.confirmMatch({ playlist_id: result.report.playlist_id, position, accept })
      setResult({ ...result, report })
    })
  }
  return { url, setUrl, result, action, match, confirm, online, client, reset: () => setResult(undefined) }
}

type Model = ReturnType<typeof usePlaylist>

export function PlaylistForm({ model }: { model: Model }) {
  const { url, setUrl, match, action, online } = model
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault()
        match()
      }}
    >
      <h3>
        <label htmlFor="playlist">YT Music playlist</label>
      </h3>
      <p>Paste a YT Music playlist link to match it against your files</p>
      <input
        id="playlist"
        type="text"
        placeholder="Playlist URL or ID"
        value={url}
        onChange={(e) => setUrl(e.target.value)}
        disabled={action.busy}
      />
      <button className="surface" disabled={!online || !url.trim() || action.busy}>
        {action.busy ? 'Updating matches…' : 'Match playlist'}
      </button>
      {action.error && <p role="alert">Could not update the playlist. {action.error}</p>}
    </form>
  )
}

function Items({ name, items }: { name: string; items: MatchEntry[] }) {
  const [open, setOpen] = useState(name === 'Missing')
  return (
    <div>
      <button
        aria-expanded={open && items.length > 0}
        disabled={!items.length}
        onClick={() => setOpen(!open)}
      >
        {open && items.length > 0 ? <ChevronDown /> : <ChevronRight />}
        {name} · {items.length}
      </button>
      {open &&
        items.map(({ item }) => (
          <div className="entry wrap" key={item.position}>
            <strong>{item.title}</strong>
            <p>{item.artists.join(', ')}</p>
          </div>
        ))}
    </div>
  )
}

export function Playlist({ model }: { model: Model }) {
  const { result, client, confirm, action, online } = model
  const report = result?.report
  const fetchTracks = useCallback(() => client.tracks(), [client])
  const { data, loading, error, retry } = useLoad(online && report?.fuzzy.length ? fetchTracks : null)
  const tracks = useMemo(() => new Map(data?.map(({ track }) => [track.id, track])), [data])
  return (
    <div className="stack">
      <PlaylistForm model={model} />
      {report && (
        <section className="stack">
          <h3 className="wrap">{result.import.name}</h3>
          <strong role="status">Needs review · {report.fuzzy.length}</strong>
          {loading && <p>Loading local matches…</p>}
          {error && (
            <div role="alert">
              Could not load local matches. <button onClick={retry}>Retry</button>
            </div>
          )}
          {report.fuzzy.map(({ item, track_id, score }) => {
            const local = track_id ? tracks.get(track_id) : undefined
            return (
              <article key={item.position} className="review wrap">
                <strong>
                  {item.title} · {item.artists.join(', ')}
                </strong>
                <p>{score}% match</p>
                <p>{local ? local.title + ' · ' + local.artist : !loading && 'Local file unavailable'}</p>
                {local && <p className="path">{local.path}</p>}
                <div className="row">
                  <button
                    className="surface"
                    disabled={!online || action.busy || !local}
                    onClick={() => confirm(item.position, true)}
                  >
                    <Check />
                    Accept
                  </button>
                  <button disabled={!online || action.busy} onClick={() => confirm(item.position, false)}>
                    <X />
                    Reject
                  </button>
                </div>
              </article>
            )
          })}
          <Items name="Missing" items={report.missing} />
          <Items name="Matched" items={report.matched} />
        </section>
      )}
    </div>
  )
}
