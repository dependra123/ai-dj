import { config as c } from './config'
import { clamp } from '../smooth'
// Beat offsets in the mock's 20-second, 120 BPM track cycle.
function line(start: number, text: string, times: number[], style = 'verse') {
  return {
    start,
    style,
    words: text.split(' ').map((word, i) => ({ word, start: times[i]!, end: times[i + 1]! }))
  }
}

export type Cue = {
  start: number
  style: string
  lineId?: string
  repeat?: number
  words: { word: string; start: number; end: number; punch?: boolean; echo?: boolean }[]
}
const lines: Cue[] = [
  line(0, 'Vela nori zumei', [0.25, 1, 1.6, 3.5]),
  line(4, 'ZYLO VA', [0.2, 1, 2.5], 'hook'),
  line(8, 'Sivra kelo vyn', [0.2, 1.4, 2, 3.7], 'stutter'),
  line(12, 'Oru feylo', [0.2, 1.2, 3], 'backspin'),
  line(16, 'Mavi lo zaa', [0.2, 1, 1.6, 2.5], 'echo'),
  line(20, 'Zyvor', [0, 1.6], 'hero'),
  line(22, 'Tavi ro nuvei', [0.25, 1, 2, 3.5], 'acapella_over_beat'),
  line(26, 'ZYLO VA', [0.25, 1, 2.4], 'title'),
  line(28.5, 'Zyvoralunemavikora', [0, 1.4], 'hero'),
  line(30, 'Ruvo shai', [0.25, 1.5, 3.4]),
  line(34, 'Nivra so lumae', [0.25, 1, 2, 3], 'echo'),
  line(37, 'Nivo Zai Vyra', [0, 0.5, 1, 2.2], 'hook')
]

export class Sample {
  cue?: Cue
  active = -1
  count = 0
  opacity = 0
  read(list: Cue[], time: number, unitMs: number) {
    let i = list.length
    while (i && list[i - 1]!.start > time) i--
    const cue = (this.cue = list[i - 1])
    this.count = 0
    this.active = -1
    this.opacity = 0
    if (!cue) return null
    const age = time - cue.start
    const tail = (age - cue.words.at(-1)!.end) * unitMs
    if (tail >= c.fadeMs) return null
    this.opacity = clamp(1 - tail / c.fadeMs)
    for (const w of cue.words) {
      if (age < w.start) break
      if (age < w.end) this.active = this.count
      this.count++
    }
    return this
  }
}
export function lyricAt(beat: number, bpm = 120, out = new Sample()) {
  return out.read(lines, beat % 40, 60000 / bpm)
}
