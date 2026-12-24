import { AudioLines, CircleAlert, X } from 'lucide-react'
import { useState, type ComponentType, type CSSProperties } from 'react'
import { useStore } from 'zustand'
import { engineClient, type EngineClient } from '../shared/engine-client'
import { Visualizer } from '../viz'
import { Controls, useTransport } from './Controls'
import { Decks } from './Decks'
import { Drawer, type Panel } from './Drawer'
import { usePoll } from './hooks'
import { Library, useLibrary } from './Library'
import { NowPlaying, useCountdown } from './NowPlaying'
import { decksEmpty, useSession } from './session'
import { RateBar, useFavourites } from './Favourites'
import { accents } from './palette'
import { usePlaylist } from './Playlist'
import { useScreen } from './screen'
import { usePreferences, type VizPreferences } from './settings'

const Stage: ComponentType<VizPreferences> = Visualizer

export function App({ client = engineClient() }: { client?: EngineClient }) {
  const status = useStore(client.store, (s) => s.status)
  const now = useStore(client.store, (s) => s.nowPlaying)
  const next = useStore(client.store, (s) => s.nextUp)
  const decisions = useStore(client.store, (s) => s.decisions)
  const lastError = useStore(client.store, (s) => s.lastError)
  const queue = useStore(client.store, (s) => s.queue)
  const hello = useStore(client.store, (s) => s.hello)
  const online = status === 'online'
  const [panel, change] = useState<Panel | null>(null)
  const settings = usePreferences()
  const session = useSession(client, online)
  const favourites = useFavourites(client, online)
  const state = session.state
  const items = session.before === queue && state ? state.queue : queue
  const transport = useTransport(client, state, session.commanded)
  const countdown = useCountdown(client, next, state?.playing)
  const screen = useScreen(panel, change, transport.command)
  const playlist = usePlaylist(client, online, () => change('Playlist'))
  const library = useLibrary(client, online, () => {
    playlist.reset()
    session.retry()
  })
  const info = library.library.data
  const needsFolder = info && info.status !== 'ok' && !(now && state?.playing)
  const scanning = info?.status === 'ok' && state?.library_count === 0
  const starting = !!state?.playing && decksEmpty(state)
  usePoll((scanning || starting) && !session.pending, 1500, session.retry)
  const error = transport.action.error
  const connection = online
    ? 'Engine online'
    : status === 'offline'
      ? 'Offline · Reconnecting…'
      : hello
        ? 'Reconnecting…'
        : 'Connecting to engine…'
  return (
    <main
      className={'shell' + (panel ? ' open' : '') + (screen.hidden ? ' quiet' : '')}
      style={accents(now?.palette) as CSSProperties}
    >
      <div className="stage">
        <Stage {...settings.viz} expanded={screen.hidden} />
      </div>
      <div className="chrome" inert={screen.hidden}>
        <header className="title-bar">
          <AudioLines size={20} />
          <strong>AI DJ</strong>
          <span className={'connection ' + status} role="status">
            {connection}
          </span>
        </header>
        <div className="workspace">
          <div className="top">
            {!online ? (
              <div className="glass message">{connection}</div>
            ) : session.loading ? (
              <div className="glass message" role="status">
                Loading decks…
              </div>
            ) : !state && session.error ? (
              <div className="glass message" role="alert">
                Could not load the decks. {session.error}
                <button onClick={session.retry}>Retry</button>
              </div>
            ) : needsFolder && panel !== 'Settings' ? (
              <section className="glass message">
                <Library model={library} empty />
              </section>
            ) : scanning && !state.playing ? (
              <div className="glass message" role="status">
                Scanning your music…
              </div>
            ) : now ? (
              <NowPlaying
                client={client}
                now={now}
                next={next}
                countdown={countdown}
                playing={!!state?.playing}
              />
            ) : library.library.error && panel !== 'Settings' ? (
              <div className="glass message" role="alert">
                Could not check the folder. {library.library.error}{' '}
                <button onClick={library.library.retry}>Retry</button>
              </div>
            ) : (
              <div className="glass message">
                {state?.library_count ? 'Press play to start your set.' : 'Waiting for music'}
              </div>
            )}
          </div>
          <Decks client={client} state={state} online={online} />
          {panel && (
            <Drawer
              panel={panel}
              change={change}
              client={client}
              items={items}
              decisions={decisions}
              library={library}
              playlist={playlist}
              settings={settings}
              favourites={favourites}
            />
          )}
          <Controls
            model={transport}
            reduced={settings.viz.reducedMotion}
            panel={panel}
            toggle={screen.toggle}
            full={screen.full}
            fullscreen={screen.fullscreen}
            count={items.length}
            rate={<RateBar model={favourites} />}
          />
        </div>
      </div>
      {screen.hidden && (
        <div className="minimal cut">
          {now ? now.track.title + ' · ' + now.track.artist : 'AI DJ'}
          {!online && ' · ' + connection}
        </div>
      )}
      {(error || lastError || screen.error) && (
        <div className="failure row wrap" role="alert">
          <CircleAlert />
          {error ? 'Command failed. ' + error : (lastError?.message ?? 'Full screen is unavailable.')}
          <button
            aria-label="Dismiss error"
            onClick={() => {
              transport.action.clear()
              client.store.setState({ lastError: null })
              screen.clear()
            }}
          >
            <X />
          </button>
        </div>
      )}
    </main>
  )
}
