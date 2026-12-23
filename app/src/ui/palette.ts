import type { Palette, PaletteColor } from '../shared/contracts'

// OKLab to linear sRGB. Search along a constant hue to avoid clipping channels.
function inGamut(L: number, a: number, b: number) {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s
  ].every((channel) => channel >= 0 && channel <= 1)
}

function guarded(color: PaletteColor) {
  const [L, a, b] = color.oklab
  if (L >= 0.72) return color.hex
  let low = 0
  let high = 1
  for (let i = 0; i < 14; i++) {
    const scale = (low + high) / 2
    if (inGamut(0.72, a * scale, b * scale)) low = scale
    else high = scale
  }
  return `oklab(0.72 ${a * low} ${b * low})`
}

export function accents(palette?: Palette) {
  function role(name: PaletteColor['role'], fallback: string) {
    const color = palette?.colors.find((c) => c.role === name)
    return color ? guarded(color) : fallback
  }
  return {
    '--accent': role('core', '#5FD6E6'),
    '--accent-2': role('edge', '#D8FBFF'),
    '--accent-glow': role('glow', '#7FE9F5')
  }
}
