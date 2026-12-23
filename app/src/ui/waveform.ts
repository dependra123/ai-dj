import type { DeckState, TrackDetail } from '../shared/contracts'

export function position(deck: DeckState, audibleMs: number | null) {
  const elapsed = deck.playing && audibleMs !== null ? (audibleMs - deck.engine_ms) / 1000 : 0
  return Math.max(0, deck.position_s + elapsed * deck.rate)
}

// Paint only when the data or canvas size changes. Accent and playback layers are CSS.
export function paintWave(canvas: HTMLCanvasElement, detail: TrackDetail) {
  const { waveform, analysis } = detail
  const { clientWidth: w, clientHeight: h } = canvas
  if (!waveform || !w || !h || !waveform.duration_s) return
  const dpr = window.devicePixelRatio
  canvas.width = Math.round(w * dpr)
  canvas.height = Math.round(h * dpr)
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.scale(dpr, dpr)
  const x = (t: number) => Math.round((t * w) / waveform.duration_s)
  const mid = h / 2
  const { peaks, low } = waveform
  const count = Math.min(peaks.length, Math.ceil(w / 2))
  const stride = w / count
  // Aggregate peaks so short transients survive a narrow window.
  for (let i = 0; i < count; i++) {
    let peak = 0,
      bass = 0
    for (
      let k = Math.floor((i * peaks.length) / count);
      k < Math.floor(((i + 1) * peaks.length) / count);
      k++
    ) {
      peak = Math.max(peak, peaks[k] ?? 0)
      bass = Math.max(bass, low[k] ?? 0)
    }
    const height = Math.max(1, Math.round(peak * (mid - 4)))
    const width = Math.max(1, stride - 0.7)
    ctx.fillStyle = '#bac3d6'
    ctx.fillRect(i * stride, mid - height, width, 2 * height)
    ctx.fillStyle = '#6f7a94'
    const depth = Math.min(height, bass * mid * 0.58)
    ctx.fillRect(i * stride, mid - depth, width, 2 * depth)
  }
  if (!analysis) return
  ctx.fillStyle = 'rgba(255,255,255,.24)'
  for (const t of analysis.beats) ctx.fillRect(x(t), h - 4, 1, 4)
  ctx.fillStyle = 'rgba(7,8,11,.36)'
  for (const t of analysis.downbeats) ctx.fillRect(x(t), 7, 1, h - 7)
  ctx.fillStyle = 'rgba(255,255,255,.78)'
  for (const bar of analysis.phrases) {
    const start = analysis.downbeats[bar]
    if (start === undefined) continue
    const left = x(start)
    ctx.fillRect(left, 1, 1, h - 1)
    ctx.beginPath()
    ctx.moveTo(left, 0)
    ctx.lineTo(left + 6, 0)
    ctx.lineTo(left, 6)
    ctx.fill()
  }
}
