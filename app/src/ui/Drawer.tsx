import { ArrowUpToLine, ListPlus, Search, ThumbsUp, X } from 'lucide-react'
import { memo, useCallback, useState } from 'react'
import type { DecisionEvent, QueueItem, Track } from '../shared/contracts'
import type { EngineClient } from '../shared/engine-client'
import { time, useAction, useLoad } from './hooks'
import { Library, type useLibrary } from './Library'
import { Playlist, PlaylistForm, type usePlaylist } from './Playlist'
import { Media } from './Media'
import { Favourites, type FavouritesModel } from './Favourites'
import { qualities, type usePreferences } from './settings'

const tabs = ['Queue', 'Requests', 'Playlist', 'Favourites'] as const
const searchLimit = 150
export type Panel = (typeof tabs)[number] | 'Decision log' | 'Settings'

function TrackName({ track }: { track: Track }) {
  return (
    <div className="grow">
      <strong className="cut" title={track.title}>
        {track.title}
      </strong>
      <span className="cut" title={track.artist}>
        {track.artist}
      </span>
    </div>
  )
}

const SearchLibrary = memo(function SearchLibrary({
  client,
  online
}: {
  client: EngineClient
  online: boolean
}) {
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState<string>()
  const [notice, setNotice] = useState('')
  const load = useCallback(() => client.tracks(search), [client, search])
  const { data, loading, error, retry } = useLoad(online && search !== undefined ? load : null)
  const action = useAction()
  function enqueue(track: Track, at: 'next' | 'end') {
    setNotice('')
    void action.run(async () => {
      await client.queue({ track_id: track.id, at })
      setNotice(track.title + (at === 'next' ? ' will play next.' : ' added to the queue.'))
    })
  }
  return (
    <div className="stack">
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault()
          if (search === query.trim()) retry()
          else setSearch(query.trim())
        }}
      >
        <input
          aria-label="Search library"
          type="search"
          placeholder="Search your library"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value)
            setSearch(undefined)
            setNotice('')
            action.clear()
          }}
        />
        <button className="surface" disabled={!online || loading} aria-label="Find tracks">
          <Search />
        </button>
      </form>
      {loading && <span role="status">Searching your library…</span>}
      {error && <p role="alert">Search failed. {error}</p>}
      {action.error && <p role="alert">Could not queue the track. {action.error}</p>}
      {(notice || action.busy) && (
        <span role="status" className="wrap">
          {action.busy ? 'Adding to queue…' : notice}
        </span>
      )}
      {data && (
        <div className="results">
          {!data.length && <p>No tracks found.</p>}
          {data.length > searchLimit && (
            <p role="status">
              Showing {searchLimit} tracks. {data.length - searchLimit} more match your search.
            </p>
          )}
          {data.slice(0, searchLimit).map(({ track }) => (
            <div className="row entry" key={track.id}>
              <TrackName track={track} />
              <button
                title="Play next"
                aria-label={'Play ' + track.title + ' next'}
                disabled={!online || action.busy}
                onClick={() => enqueue(track, 'next')}
              >
                <ArrowUpToLine />
              </button>
              <button
                title="Add to end"
                aria-label={'Add ' + track.title + ' to end'}
                disabled={!online || action.busy}
                onClick={() => enqueue(track, 'end')}
              >
                <ListPlus />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  )
})

function Tracks({ items, requests }: { items: QueueItem[]; requests: boolean }) {
  const list = requests ? items.filter((item) => item.source === 'request') : items
  return (
    <>
      {!list.length && <p>{requests ? 'No song requests yet.' : 'The queue is empty.'}</p>}
      <ol>
        {list.map(({ track, source, votes }, i) => (
          <li key={i} className="row entry">
            <span className="mono">{String(i + 1).padStart(2, '0')}</span>
            <TrackName track={track} />
            {source === 'request' && (
              <span className="votes" aria-label={votes + (votes === 1 ? ' vote' : ' votes')}>
                <ThumbsUp size={14} />
                {votes}
              </span>
            )}
            <span className="mono">{time(track.duration_s)}</span>
          </li>
        ))}
      </ol>
    </>
  )
}

export function Drawer({
  panel,
  change,
  client,
  items,
  decisions,
  library,
  playlist,
  settings,
  favourites
}: {
  panel: Panel
  change: (p: Panel | null) => void
  client: EngineClient
  items: QueueItem[]
  decisions: DecisionEvent[]
  library: ReturnType<typeof useLibrary>
  playlist: ReturnType<typeof usePlaylist>
  settings: ReturnType<typeof usePreferences>
  favourites: FavouritesModel
}) {
  const { online } = library
  return (
    <aside className="glass drawer" aria-label={panel}>
      <div className="row drawer-head">
        {panel === 'Settings' || panel === 'Decision log' ? (
          <h2>{panel}</h2>
        ) : (
          <nav aria-label="Queue views">
            {tabs.map((tab) => (
              <button key={tab} aria-pressed={tab === panel} onClick={() => change(tab)}>
                {tab}
              </button>
            ))}
          </nav>
        )}
        <button aria-label="Close drawer" onClick={() => change(null)}>
          <X />
        </button>
      </div>
      <div className="drawer-body stack" key={panel}>
        {panel === 'Queue' && (
          <>
            <SearchLibrary client={client} online={online} />
            <h3>Up next · {items.length}</h3>
            <Tracks items={items} requests={false} />
          </>
        )}
        {panel === 'Requests' && (
          <>
            <Tracks items={items} requests />
            <div className="qr">
              {online ? (
                <Media client={client} path="/api/qr" qr />
              ) : (
                <span role="status">Request code unavailable offline.</span>
              )}
              <strong>Request a track</strong>
              <p>Scan on the same Wi-Fi to request songs and vote.</p>
            </div>
          </>
        )}
        {panel === 'Playlist' && <Playlist model={playlist} />}
        {panel === 'Favourites' && <Favourites model={favourites} />}
        {panel === 'Decision log' && (
          <>
            {!decisions.length && <p>No mix decisions yet.</p>}
            <ol>
              {decisions.toReversed().map(({ kind, reason }, index) => (
                <li key={index} className="entry wrap">
                  <div className="eyebrow">{kind.replaceAll('_', ' ')}</div>
                  {reason}
                </li>
              ))}
            </ol>
          </>
        )}
        {panel === 'Settings' && (
          <>
            <Library model={library} />
            <PlaylistForm model={playlist} />
            <section className="stack">
              <h3>Visualizer</h3>
              <label className="row">
                Quality
                <select
                  value={settings.viz.quality}
                  onChange={(e) => settings.changeQuality(e.target.value as typeof settings.viz.quality)}
                >
                  {qualities.map((q) => (
                    <option key={q}>{q}</option>
                  ))}
                </select>
              </label>
              <label className="row">
                Background cover
                <input
                  type="checkbox"
                  checked={settings.viz.backgroundCover}
                  onChange={(e) => settings.changeBackground(e.target.checked)}
                />
              </label>
              {settings.viz.reducedMotion && <p>Reduced motion is on.</p>}
            </section>
          </>
        )}
      </div>
    </aside>
  )
}
