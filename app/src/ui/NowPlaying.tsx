import { CornerDownRight } from 'lucide-react'
import { useLayoutEffect, useRef, type RefObject } from 'react'
import type { EngineClient } from '../shared/engine-client'
import type { NextUpEvent, NowPlayingEvent } from '../shared/contracts'
import { Media } from './Media'
import { time } from './hooks'

// Own the timer in App so replacing the panel never restarts next_up.
export function useCountdown(client: EngineClient, next: NextUpEvent | null, playing: boolean | undefined) {
  const label = useRef<HTMLSpanElement>(null)
  const timer = useRef<{ next: NextUpEvent; remaining: number } | null>(null)
  const arrival = useRef<{ next: NextUpEvent; ms: number } | null>(null)
  useLayoutEffect(
    () =>
      client.store.subscribe(({ nextUp }, previous) => {
        if (nextUp && nextUp !== previous.nextUp) arrival.current = { next: nextUp, ms: performance.now() }
      }),
    [client]
  )
  useLayoutEffect(() => {
    if (!next) {
      timer.current = null
      return
    }
    if (timer.current?.next !== next) {
      const elapsed =
        arrival.current?.next === next && playing !== false
          ? (performance.now() - arrival.current.ms) / 1000
          : 0
      timer.current = { next, remaining: Math.max(0, next.starts_in_s - elapsed) }
    }
    const clock = timer.current
    const end = performance.now() + clock.remaining * 1000
    function tick() {
      if (playing !== false) clock.remaining = Math.max(0, (end - performance.now()) / 1000)
      const value = time(Math.ceil(clock.remaining))
      if (label.current && label.current.textContent !== value) label.current.textContent = value
    }
    tick()
    if (playing === false) return
    const id = window.setInterval(tick, 200)
    return () => {
      tick()
      clearInterval(id)
    }
  }, [next, playing])
  useLayoutEffect(() => {
    if (label.current && timer.current && !label.current.textContent)
      label.current.textContent = time(Math.ceil(timer.current.remaining))
  })
  return label
}

export function NowPlaying({
  client,
  now,
  next,
  countdown,
  playing
}: {
  client: EngineClient
  now: NowPlayingEvent
  next: NextUpEvent | null
  countdown: RefObject<HTMLSpanElement | null>
  playing: boolean
}) {
  const { track, analysis_summary: info } = now
  const following = next?.transition.from_id === track.id ? next : null
  return (
    <section className="glass now" aria-label="Now playing">
      <div className="art">
        <Media key={now.cover_url} client={client} path={now.cover_url} />
      </div>
      <div className="song">
        <div className="eyebrow live">
          {playing ? 'Now playing' : 'Paused'} · Deck {now.deck}
        </div>
        <h1 className="cut" title={track.title}>
          {track.title}
        </h1>
        <div className="cut" title={track.artist}>
          {track.artist}
        </div>
      </div>
      <div className="metrics">
        <div>
          <small>BPM</small>
          <span className="mono">{info.bpm.toFixed(1)}</span>
        </div>
        <div title={info.key_name}>
          <small>Key</small>
          <span className="mono">{info.camelot}</span>
        </div>
        <div>
          <small>Energy</small>
          <meter
            min="0"
            max="1"
            value={info.energy}
            aria-label="Energy"
            title={Math.round(info.energy * 100) + '%'}
          />
        </div>
        <div className="mix">
          <small>Next mix in</small>
          {following ? <span className="mono" ref={countdown} /> : <span className="mono">–:––</span>}
        </div>
      </div>
      <div className="next">
        <CornerDownRight size={14} />
        <strong>Next</strong>
        <span className="cut">
          {following ? following.track.title + ' · ' + following.track.artist : 'Waiting for the next track'}
        </span>
        {following && (
          <span className="method cut">{following.transition.transition.replaceAll('_', ' ')}</span>
        )}
      </div>
    </section>
  )
}
