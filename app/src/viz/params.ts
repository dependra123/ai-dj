type Range = readonly [value: number, min: number, max: number]

/** Every tunable mapping from docs/VISUALIZER.md, as [default, min, max]. The dev panel edits them live. */
export const PARAM_RANGES = {
  bassSize: [0.12, 0, 0.3],
  bassBloom: [0.3, 0, 1],
  ampIdle: [0.075, 0, 0.3],
  ampBase: [0.055, 0, 0.3],
  ampEnergy: [0.045, 0, 0.3],
  ampMid: [0.05, 0, 0.3],
  highFine: [1.6, 0, 4],
  highSharp: [0.35, 0, 1],
  highTwinkle: [1.2, 0, 4],
  rippleSize: [0.05, 0, 0.2],
  punch: [0.04, 0, 0.2],
  punchPhrase: [0.07, 0, 0.3],
  beatFlash: [0.35, 0, 2],
  deepPulse: [0.16, 0, 0.4],
  spin: [1, 0, 4],
  speed: [0.16, 0, 1],
  freqMin: [1.2, 0.5, 6],
  freqMax: [3.5, 0.5, 8],
  lineMin: [0.6, 0.2, 3],
  lineMax: [1.6, 0.2, 4],
  lineGain: [0.6, 0, 3],
  rimGain: [1.4, 0, 6],
  fillMin: [0.04, 0, 0.3],
  fillMax: [0.09, 0, 0.3],
  bloomMin: [0.6, 0, 3],
  bloomMax: [1.4, 0, 4],
  exposureMin: [0.85, 0.1, 3],
  exposureMax: [1.2, 0.1, 3],
  vivid: [1.25, 1, 2],
  shadow: [0.25, 0, 1],
  fog: [0.17, 0, 0.5],
  cover: [0.06, 0, 0.5],
  particleGain: [0.45, 0, 3]
} as const satisfies Record<string, Range>

export type Params = Record<keyof typeof PARAM_RANGES, number>

export const defaultParams = (): Params =>
  Object.fromEntries(Object.entries(PARAM_RANGES).map(([key, [value]]) => [key, value])) as Params
