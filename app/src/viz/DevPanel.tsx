import { useEffect, useRef, useState, type CSSProperties } from 'react'
import type { TrackListing } from '../shared/contracts'
import { labToHex, ROLES } from './color'
import { defaultLook, makeLook, VIBE_KEYS } from './look'
import { PARAM_RANGES, type Params } from './params'
import { LEVELS } from './quality'
import type { VizOptions } from './options'
import type { VizStage } from './stage'

const METERS = ['bass', 'mid', 'high', 'rms', 'energy', 'crossfade', 'beatPhase', 'barPhase'] as const
const BANDS = Array.from({ length: 16 }, (_, i) => i)

const panel: CSSProperties = {
  position: 'fixed',
  top: 48,
  right: 12,
  bottom: 12,
  width: 300,
  padding: 12,
  overflowY: 'auto',
  zIndex: 1000,
  background: 'rgba(14,16,21,0.88)',
  border: '1px solid #232734',
  borderRadius: 14,
  color: '#E8EAF0',
  font: "12px/1.5 'JetBrains Mono', monospace"
}
const row: CSSProperties = {
  display: 'grid',
  gridTemplateColumns: '96px 1fr 44px',
  gap: 6,
  alignItems: 'center'
}
const track: CSSProperties = { height: 6, background: '#232734', borderRadius: 3, overflow: 'hidden' }
const fill: CSSProperties = {
  height: '100%',
  background: '#5FD6E6',
  transformOrigin: 'left',
  transform: 'scaleX(0)'
}
const swatch: CSSProperties = { flex: 1, height: 28, borderRadius: 4, fontSize: 9, textAlign: 'center' }

interface SliderProps {
  name: string
  range: [value: number, min: number, max: number]
  onChange(value: number): void
}

function Slider({ name, range: [initial, min, max], onChange }: SliderProps) {
  const [value, setValue] = useState(initial)
  return (
    <label style={row}>
      <span>{name}</span>
      <input
        type="range"
        min={min}
        max={max}
        step={(max - min) / 200}
        value={value}
        style={{ width: '100%' }}
        onChange={(event) => {
          setValue(event.target.valueAsNumber)
          onChange(event.target.valueAsNumber)
        }}
      />
      <output>{value.toFixed(3)}</output>
    </label>
  )
}

/** Ctrl+Shift+V. Live numbers are written straight to the DOM; React only renders the controls. */
export function DevPanel({ stage }: { stage: VizStage }) {
  const root = useRef<HTMLElement>(null)
  const [listings, setListings] = useState<TrackListing[]>([])
  const [options, setOptions] = useState(stage.currentOptions)
  const change = (next: Partial<VizOptions>) => {
    stage.setOptions(next)
    setOptions(stage.currentOptions)
  }

  useEffect(() => {
    let raf = 0
    const cell = (name: string) => root.current?.querySelector<HTMLElement>(`[data-live="${name}"]`)
    const cells = new Map<string, HTMLElement | null | undefined>()
    const live = (name: string) => {
      if (!cells.has(name)) cells.set(name, cell(name))
      return cells.get(name)
    }
    const draw = () => {
      raf = requestAnimationFrame(draw)
      const { fps, frameMs, cpuMs, gpuMs, refreshMs } = stage.stats
      const text = live('stats')
      if (text) {
        text.textContent =
          `${fps.toFixed(0)} fps  ${frameMs.toFixed(2)} ms  (display ${(1000 / refreshMs).toFixed(0)} Hz)\n` +
          `cpu ${cpuMs.toFixed(2)} ms  gpu ${gpuMs?.toFixed(2) ?? '-'} ms\n` +
          `quality ${stage.quality}  bpm ${stage.frame.bpm.toFixed(1)}  beat ${stage.frame.beatIndex}\n` +
          `${stage.frame.live ? 'live' : 'idle'}  ${stage.frame.transition?.name ?? 'no transition'} ${stage.frame.transitionProgress.toFixed(2)}`
      }
      for (const name of METERS) {
        const bar = live(name)
        if (bar) bar.style.transform = `scaleX(${stage.frame[name]})`
      }
      for (const i of BANDS) {
        const bar = live(`band${i}`)
        if (bar) bar.style.transform = `scaleY(${stage.frame.bands[i]})`
      }
      for (const role of ROLES) {
        const chip = live(role)
        const hex = labToHex(stage.look.live.lab[role])
        if (chip && chip.title !== hex) {
          chip.title = hex
          chip.style.background = hex
        }
      }
    }
    draw()
    return () => cancelAnimationFrame(raf)
  }, [stage])

  useEffect(() => {
    stage.client.tracks().then(
      (found) => setListings(found.slice(0, 12)),
      () => undefined
    )
  }, [stage])

  const showTrack = async (id: string) => {
    const { palette, vibe } = await stage.client.track(id)
    stage.setPreview(makeLook(id, palette, vibe, `/tracks/${id}/cover`))
  }

  return (
    <aside ref={root} style={panel}>
      <pre data-live="stats" style={{ margin: 0, font: 'inherit' }} />
      <p style={{ display: 'flex', gap: 8 }}>
        <select
          aria-label="Quality"
          value={options.quality}
          onChange={(event) => change({ quality: event.target.value as VizOptions['quality'] })}
        >
          {['auto', ...LEVELS].map((level) => (
            <option key={level}>{level}</option>
          ))}
        </select>
        <label>
          <input
            type="checkbox"
            checked={options.cover}
            onChange={(event) => change({ cover: event.target.checked })}
          />{' '}
          cover
        </label>
      </p>
      <div style={{ display: 'flex', gap: 4 }}>
        {ROLES.map((role) => (
          <div key={role} data-live={role} style={swatch}>
            <span style={{ mixBlendMode: 'difference', color: '#fff' }}>{role}</span>
          </div>
        ))}
      </div>
      <p>
        <button onClick={() => stage.setPreview(null)}>live</button>{' '}
        <button onClick={() => stage.setPreview(defaultLook())}>default</button>{' '}
        {listings.map(({ track: { id, title } }) => (
          <button key={id} onClick={() => void showTrack(id)}>
            {title}
          </button>
        ))}
      </p>
      <div style={{ display: 'flex', gap: 2, height: 48 }}>
        {BANDS.map((i) => (
          <div key={i} style={{ ...track, flex: 1, height: '100%' }}>
            <div data-live={`band${i}`} style={{ ...fill, transformOrigin: 'bottom' }} />
          </div>
        ))}
      </div>
      {METERS.map((name) => (
        <div key={name} style={row}>
          <span>{name}</span>
          <div style={track}>
            <div data-live={name} style={fill} />
          </div>
        </div>
      ))}
      {VIBE_KEYS.map((key) => (
        <Slider
          key={key}
          name={`vibe.${key}`}
          range={[stage.look.live.vibe[key], 0, 1]}
          onChange={(value) => stage.pinVibe(key, value)}
        />
      ))}
      {(Object.keys(PARAM_RANGES) as (keyof Params)[]).map((key) => (
        <Slider
          key={key}
          name={key}
          range={[stage.params[key], PARAM_RANGES[key][1], PARAM_RANGES[key][2]]}
          onChange={(value) => stage.setParam(key, value)}
        />
      ))}
    </aside>
  )
}
