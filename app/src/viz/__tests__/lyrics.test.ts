import { lyricFeed, type LyricWord } from '../smoke/live'
import { Lyrics, layout, packMask } from '../smoke/lyrics'
import { expect, test } from 'vitest'
import { lyricAt } from '../smoke/fixture'
test('word boundaries are half-open and repeat on the mock clock', () => {
  expect(lyricAt(0.2)?.active).toBe(-1)
  expect(lyricAt(0.25)?.active).toBe(0)
  expect(lyricAt(1)?.active).toBe(1)
  expect(lyricAt(41.6)?.active).toBe(2)
  expect(lyricAt(7.5)).toBeNull()
})

test.each([60, 120, 180])('375ms release at %i BPM', (bpm) => {
  expect(lyricAt(18.5, bpm)?.active).toBe(-1)
  expect(lyricAt(18.5 + (0.1875 * bpm) / 60, bpm)?.opacity).toBeCloseTo(0.5)
  expect(lyricAt(18.5 + (0.375 * bpm) / 60, bpm)).toBeNull()
})
test('resends replace by track, line and start, seek invalidates before replay', () => {
  const f = lyricFeed()
  const e: LyricWord = {
    type: 'lyric_word',
    track_id: 'a',
    line_id: 'v',
    word: 'Vyla',
    start_ms: 20,
    end_ms: 30,
    hook: true,
    title: false,
    echo: false,
    repeat_index: 1
  }
  f.accept(e)
  f.accept({ ...e, start_ms: 10, end_ms: 20 })
  f.accept({ ...e, end_ms: 40 })
  f.accept({ ...e, track_id: 'b' })
  f.accept({ ...e, line_id: 'z', start_ms: 1 })
  expect(f.cues.map((x) => x.start)).toEqual([1, 10, 20])
  expect(f.cues[1]?.words.map((w) => w.end)).toEqual([10, 30])
  f.accept(null)
  expect(f.cues).toHaveLength(0)
  f.accept(e)
  expect(f.cues[0]).toMatchObject({ style: 'hook', repeat: 1 })
})
const ctx = {
  measureText: (text: string) => ({
    width: text.length * 90,
    actualBoundingBoxLeft: 0,
    actualBoundingBoxRight: text.length * 90,
    actualBoundingBoxAscent: 70,
    actualBoundingBoxDescent: 2
  })
} as CanvasRenderingContext2D
test('verse anchor, fitted ghost and identified repeats', () => {
  const verse = layout(ctx, lyricAt(1)!.cue!, 1920, 1080)
  expect(verse.items[0]?.x).toBe(96)
  expect(verse.items.map((w) => w.solid)).toEqual([false, false, true])
  const long = layout(ctx, lyricAt(29)!.cue!, 1920, 1080).items[0]!
  expect(long.ghost * long.text.length * 90).toBeLessThanOrEqual(1728.01)
  const hook = { ...lyricAt(38)!.cue!, repeat: 1 }
  expect(layout(ctx, hook, 1920, 1080).items.map((w) => w.solid)).toEqual([true, false, true])
  expect(layout(ctx, { ...hook, lineId: 'z' }, 1920, 1080).items.map((w) => w.solid)).toEqual([
    false,
    true,
    false
  ])
})

test('mask reads only foreground alpha and does not restart released pixels', () => {
  const history = new Uint8ClampedArray(4)
  const draw = (coverage: number, age: number) =>
    packMask(new Uint8ClampedArray([0, 255, 255, coverage]), history, age)
  draw(140, 0)
  expect(history[0]).toBe(140)
  draw(0, 0)
  expect([...history]).toEqual([0, 140, 255, 255])
  draw(0, 0.4)
  expect(history[2]).toBe(153)
  draw(0, 0.6)
  expect(history[2]).toBe(0)
})

test('font readiness redraws without a second impulse, idle frames skip uploads', () => {
  const noop = () => {}
  const layer = () => ({
    texture: { needsUpdate: false },
    ctx: {
      ...ctx,
      canvas: { width: 1920, height: 1080 },
      save: noop,
      restore: noop,
      translate: noop,
      scale: noop,
      fillRect: noop,
      clearRect: noop,
      fillText: noop,
      strokeText: noop,
      getImageData: () => ({ data: new Uint8ClampedArray(4) }),
      putImageData: noop
    }
  })
  const ink = layer()
  const lyrics: Lyrics = Object.assign(Object.create(Lyrics.prototype), {
    ink,
    mask: layer(),
    blur: layer(),
    ready: false,
    count: 0,
    changed: 0,
    history: new Uint8ClampedArray(4)
  })
  const draw = (time: number) => lyrics.update(lyricAt(1), 1920, 1080, time)
  expect(draw(10)).toBe(true)
  ink.texture.needsUpdate = false
  expect(draw(20)).toBe(false)
  expect(ink.texture.needsUpdate).toBe(false)
  Object.assign(lyrics, { ready: true })
  expect(draw(30)).toBe(false)
  expect(ink.texture.needsUpdate).toBe(true)
})
