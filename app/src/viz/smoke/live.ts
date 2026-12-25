import type { Cue } from './fixture'
export type LyricWord = {
  type: 'lyric_word'
  track_id: string
  line_id: string
  word: string
  start_ms: number
  end_ms: number
  title: boolean
  hook: boolean
  echo: boolean
  punch?: boolean
  repeat_index?: number
}

// One buffer per stage. Passing null starts a new clock epoch before resend.
export function lyricFeed() {
  const cues: Cue[] = []
  const groups = new Map<string, Map<number, LyricWord>>()
  function accept(e: LyricWord | null) {
    if (!e) {
      groups.clear()
      cues.length = 0
      return
    }
    if (
      !e.word.trim() ||
      !Number.isFinite(e.start_ms) ||
      !Number.isFinite(e.end_ms) ||
      e.start_ms < 0 ||
      e.end_ms <= e.start_ms
    )
      return
    const key = JSON.stringify([e.track_id, e.line_id])
    const group = groups.get(key) ?? new Map<number, LyricWord>()
    const oldWord = group.get(e.start_ms)
    if (
      oldWord &&
      oldWord.word === e.word &&
      oldWord.end_ms === e.end_ms &&
      oldWord.title === e.title &&
      oldWord.hook === e.hook &&
      oldWord.echo === e.echo &&
      oldWord.punch === e.punch &&
      oldWord.repeat_index === e.repeat_index
    )
      return
    groups.set(key, group)
    group.set(e.start_ms, e)
    const sorted = [...group.values()].sort((a, b) => a.start_ms - b.start_ms)
    const first = sorted[0]!,
      start = first.start_ms
    const cue: Cue = {
      start,
      lineId: first.line_id,
      repeat: first.repeat_index,
      style: first.title ? 'title' : first.hook ? 'hook' : 'verse',
      words: sorted.map((w) => ({
        word: w.word,
        start: w.start_ms - start,
        end: w.end_ms - start,
        punch: w.punch,
        echo: w.echo
      }))
    }
    const old = cues.findIndex((x) => x.lineId === e.line_id && owners.get(x) === e.track_id)
    if (old >= 0) cues.splice(old, 1)
    owners.set(cue, e.track_id)
    cues.push(cue)
    cues.sort((a, b) => a.start - b.start)
  }
  const owners = new WeakMap<Cue, string>()
  return { cues, accept }
}
