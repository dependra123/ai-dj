import { CanvasTexture } from 'three'
import type { Cue, Sample } from './fixture'
import { config as c } from './config'
function layer(w: number, h: number) {
  const canvas = document.createElement('canvas')
  canvas.width = w
  canvas.height = h
  const texture = new CanvasTexture(canvas)
  texture.generateMipmaps = false
  return { ctx: canvas.getContext('2d')!, texture }
}
export class Lyrics {
  ink = layer(1920, 1080)
  mask = layer(...c.sim)
  blur = layer(...c.sim)
  opacity = 0
  private cue?: Cue
  private count = 0
  private loaded = false
  private changed = 0
  wakeAge = 1
  private layout?: ReturnType<typeof layout>
  private history = new Uint8ClampedArray(c.sim[0] * c.sim[1] * 4)
  reset() {
    this.history.fill(0)
    this.cue = undefined
    this.count = -1
  }
  get visible() {
    return this.count > 0
  }
  private ready = false
  private face?: FontFace
  constructor() {
    const face = new FontFace(
      'SmokeBlack',
      `url("${new URL('./fonts/Montserrat-Black.ttf', import.meta.url).href}")`,
      { weight: '900' }
    )
    this.face = face
    face
      .load()
      .then(() => {
        if (!this.face) return
        document.fonts.add(face)
        this.ready = true
      })
      .catch(() => {})
  }
  update(sample: Sample | null, width: number, height: number, now: number) {
    const n = sample?.count ?? 0,
      cue = n ? sample!.cue : undefined
    this.opacity = sample?.opacity ?? 0
    this.wakeAge = Math.min(1, (now - this.changed) / c.wakeMs)
    const { ink, mask, blur } = this,
      g = ink.ctx
    const resize = g.canvas.width !== width || g.canvas.height !== height
    const fresh =
      !!cue && (cue.start !== this.cue?.start || n !== this.count || cue.lineId !== this.cue?.lineId)
    if (this.count === n && this.cue === cue && this.loaded === this.ready && !resize) return false
    if (resize) {
      g.canvas.width = width
      g.canvas.height = height
      ink.texture.dispose()
    }
    if (cue && (resize || cue !== this.cue || this.loaded !== this.ready || !this.layout))
      this.layout = layout(g, cue, width, height)
    this.loaded = this.ready
    this.count = n
    this.cue = cue
    g.globalCompositeOperation = 'source-over'
    g.fillStyle = 'black'
    g.fillRect(0, 0, width, height)
    const m = mask.ctx,
      b = blur.ctx
    m.clearRect(0, 0, ...c.sim)
    b.clearRect(0, 0, ...c.sim)
    if (cue) {
      const { items, stack, size, cap } = this.layout!,
        last = items[n - 1]!
      g.globalCompositeOperation = 'lighter'
      for (let i = last.first; i < n; i++) {
        const item = items[i]!
        const y =
          height * (stack ? c.stackedCenterY : 0.5) +
          (cap * item.scale) / 2 +
          (stack ? (i - (last.first + n - 1) / 2) * size * c.lineHeight : 0)
        for (const ctx of [g, m, b]) {
          if (ctx === b && i !== n - 1) continue
          ctx.save()
          if (ctx !== g) ctx.scale(c.sim[0] / width, c.sim[1] / height)
          ctx.translate(item.x, y)
          ctx.scale(item.scale, item.scale)
          ctx.font = g.font
          ctx.letterSpacing = g.letterSpacing
          ctx.lineJoin = 'round'
          ctx.lineWidth = (c.strokePx * height) / 1080 / item.scale
          ctx.fillStyle = ctx.strokeStyle = 'red'
          if (ctx === g) {
            ctx.shadowColor = 'lime'
            ctx.shadowBlur = (c.shadowBlurPx * height) / 1080
          }
          if (ctx === b) ctx.filter = 'blur(2px)'
          if (item.solid || ctx === b) ctx.fillText(item.text, 0, 0)
          else ctx.strokeText(item.text, 0, 0)
          ctx.restore()
        }
      }
      g.save()
      g.translate(width / 2, height / 2)
      g.scale(last.ghost, last.ghost)
      g.fillStyle = 'blue'
      g.fillText(last.text, last.dx, last.dy)
      g.restore()
    }
    // Retain per-pixel remaining lifetime across subsequent reveals.
    const pixels = m.getImageData(0, 0, ...c.sim),
      d = pixels.data,
      h = this.history
    packMask(d, h, this.wakeAge)
    m.putImageData(pixels, 0, 0)
    this.changed = now
    this.wakeAge = 0
    ink.texture.needsUpdate = mask.texture.needsUpdate = blur.texture.needsUpdate = true
    return fresh
  }
  dispose() {
    if (this.face) document.fonts.delete(this.face)
    this.face = undefined
    for (const l of [this.ink, this.mask, this.blur]) l.texture.dispose()
  }
}

export function layout(g: CanvasRenderingContext2D, cue: Cue, width: number, height: number) {
  const solo = cue.words.length === 1,
    stack = !solo && (cue.style === 'hook' || cue.style === 'title')
  const cap = height * (solo ? c.heroCap : stack ? c.hookCap : c.verseCap)
  const font = 'px SmokeBlack, sans-serif'
  g.font = '900 100px SmokeBlack, sans-serif'
  const size = (100 * cap) / (g.measureText('H').actualBoundingBoxAscent || 70)
  g.font = '900 ' + size + font
  g.letterSpacing = size * c.trackingEm + 'px'
  const margin = width * c.verseX,
    center = width * (solo ? 0.5 : c.stackedCenterX)
  const limit = stack ? 2 * (Math.min(center, width - center) - margin) : width - 2 * margin
  const flip = cue.lineId && (cue.repeat ?? 0) % 2 === 1 ? 1 : 0
  const explicit = cue.words.some((w) => w.punch)
  let first = 0,
    cursor = margin
  const gap = g.measureText(' ').width
  const items = cue.words.map((w, i) => {
    const text = w.word.toUpperCase(),
      m = g.measureText(text)
    const left = m.actualBoundingBoxLeft,
      right = m.actualBoundingBoxRight
    const span = Math.max(m.width, left + right),
      rise = m.actualBoundingBoxAscent,
      fall = m.actualBoundingBoxDescent
    const scale = Math.min(1, limit / span)
    if (stack) first = i - (i % 3)
    else if (cursor > margin && cursor + span * scale > width - margin) {
      cursor = margin
      first = i
    }
    const dx = (left - right) / 2
    const x = stack || solo ? center + dx * scale : cursor + left * scale
    cursor += span * scale + gap
    return {
      text,
      x,
      first,
      scale,
      dx,
      dy: (rise - fall) / 2,
      ghost: Math.min(scale * c.ghostScale, (0.9 * width) / span, (0.9 * height) / (rise + fall)),
      solid:
        solo || (stack ? (i - first + flip) % 2 === 0 : explicit ? !!w.punch : i === cue.words.length - 1)
    }
  })
  return { items, size, cap, stack }
}

export function packMask(d: Uint8ClampedArray, h: Uint8ClampedArray, age: number) {
  for (let i = 0; i < d.length; i += 4) {
    const old = h[i]!,
      current = d[i + 3]!
    d[i] = current
    d[i + 1] = old > current ? old : h[i + 1]!
    d[i + 2] = old > current ? 255 : h[i + 2]! - 255 * age
    d[i + 3] = 255
  }
  h.set(d)
}
