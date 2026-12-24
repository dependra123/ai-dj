import { useEffect, useRef, type ReactNode } from 'react'
import {
  ListMusic,
  Lock,
  LockOpen,
  Maximize,
  Minimize,
  Pause,
  Play,
  ScrollText,
  Settings,
  SkipForward,
  Zap
} from 'lucide-react'
import type { AppState } from '../shared/contracts'
import type { EngineClient } from '../shared/engine-client'
import type { Panel } from './Drawer'
import { useAction } from './hooks'

export function useTransport(
  client: EngineClient,
  state: AppState | undefined,
  commanded: (patch: Partial<Pick<AppState, 'playing' | 'locked' | 'chaos'>>) => void
) {
  const action = useAction()
  const disabled = !state
  function command(key: string) {
    if (!state || action.busy) return
    void action.run(async () => {
      switch (key) {
        case ' ':
          await (state.playing ? client.pause() : client.play())
          commanded({ playing: !state.playing })
          break
        case 'n':
          await client.skip()
          commanded({})
          break
        case 'l':
          await client.lock(!state.locked)
          commanded({ locked: !state.locked })
          break
        case 'g':
          await client.goCrazy()
          commanded({})
          break
        default:
          await client.setChaos(Number(key))
          commanded({ chaos: Number(key) })
      }
    })
  }
  return { command, action, state, disabled, client }
}

function Pulse({ client, enabled }: { client: EngineClient; enabled: boolean }) {
  const glow = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const node = glow.current!
    if (!enabled) return
    let frame = 0
    function pulse() {
      const ms = client.audibleMs()
      const sample = ms === null ? null : client.history.findLast((s) => s.engine_ms <= ms)
      if (sample && ms !== null) {
        const phase = (sample.beat.phase + ((ms - sample.engine_ms) * sample.bpm) / 60000) % 1
        node.style.opacity = String(Math.exp(-phase * 6))
      }
      frame = requestAnimationFrame(pulse)
    }
    pulse()
    return () => {
      cancelAnimationFrame(frame)
      node.style.opacity = '0'
    }
  }, [client, enabled])
  return <span ref={glow} className="pulse" aria-hidden="true" />
}

export function Controls({
  model,
  reduced,
  panel,
  toggle,
  full,
  fullscreen,
  count,
  rate
}: {
  model: ReturnType<typeof useTransport>
  reduced: boolean
  panel: Panel | null
  toggle: (panel: Panel) => void
  full: boolean
  fullscreen: () => void
  count: number
  rate?: ReactNode
}) {
  const { client, command, disabled, state } = model
  const availability = { disabled, 'aria-disabled': disabled || model.action.busy }
  const playing = !!state?.playing
  const queue = ['Queue', 'Requests', 'Playlist', 'Favourites'].includes(panel ?? '')
  const play = playing ? 'Pause' : 'Play'
  return (
    <>
      <div className="tools glass">
        <button title="Queue (Q)" aria-label="Queue" aria-expanded={queue} onClick={() => toggle('Queue')}>
          <ListMusic /> Queue <span className="mono">{count}</span>
        </button>
        <button
          title="Full screen (F)"
          aria-label={full ? 'Exit full screen' : 'Full screen'}
          onClick={fullscreen}
        >
          {full ? <Minimize /> : <Maximize />}
        </button>
      </div>
      <footer>
        <div className="glass transport">
          <button
            className="play"
            aria-label={play}
            title={play + ' (Space)'}
            {...availability}
            onClick={() => command(' ')}
          >
            {playing ? <Pause fill="currentColor" /> : <Play fill="currentColor" />}
          </button>
          <button aria-label="Skip" title="Skip (N)" {...availability} onClick={() => command('n')}>
            <SkipForward fill="currentColor" />
          </button>
          <button
            aria-label="Lock"
            aria-pressed={state?.locked ?? false}
            title="Lock (L)"
            {...availability}
            onClick={() => command('l')}
          >
            {state?.locked ? <Lock /> : <LockOpen />}
            {state?.locked ? 'Locked' : 'Lock'}
          </button>
          <div className="chaos" role="group" aria-label="Chaos">
            <small>Chaos</small>
            <div>
              {[0, 1, 2, 3].map((level) => (
                <button
                  className="mono"
                  key={level}
                  aria-label={'Chaos ' + level}
                  aria-pressed={state?.chaos === level}
                  {...availability}
                  onClick={() => command(String(level))}
                >
                  {level}
                </button>
              ))}
            </div>
          </div>
          <button
            className="primary crazy"
            title="Go crazy (G)"
            {...availability}
            onClick={() => command('g')}
          >
            <Pulse client={client} enabled={playing && !!state?.chaos && !reduced} />
            <Zap size={17} fill="currentColor" />
            Go crazy
          </button>
        </div>
        {rate}
        <div className="glass utilities">
          <button aria-expanded={panel === 'Decision log'} onClick={() => toggle('Decision log')}>
            <ScrollText />
            Decision log
          </button>
          <button
            title="Settings"
            aria-label="Settings"
            aria-expanded={panel === 'Settings'}
            onClick={() => toggle('Settings')}
          >
            <Settings />
          </button>
        </div>
      </footer>
    </>
  )
}
