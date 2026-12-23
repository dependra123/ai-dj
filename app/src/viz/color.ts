import type { Palette, PaletteColor } from '../shared/contracts'

export type Lab = [number, number, number]
type Role = PaletteColor['role']

export const ROLES = ['core', 'edge', 'glow', 'accent', 'shadow'] as const satisfies readonly Role[]
export type PaletteLab = Record<Role, Lab>

const GUARD_L = 0.72
const GAMUT_SLACK = 1e-4

/** Push linear colour away from grey. Offsets the washing out that ACES does to bright colours. */
export function vivid(color: { x: number; y: number; z: number }, amount: number): void {
  const luma = 0.2126 * color.x + 0.7152 * color.y + 0.0722 * color.z
  color.x = Math.max(0, luma + (color.x - luma) * amount)
  color.y = Math.max(0, luma + (color.y - luma) * amount)
  color.z = Math.max(0, luma + (color.z - luma) * amount)
}

/** OKLab to linear-light sRGB. Writes into `out` so the render loop never allocates. */
export function labToLinear(
  lab: readonly number[],
  out: { set(r: number, g: number, b: number): unknown }
): void {
  const [L = 0, a = 0, b = 0] = lab
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3
  out.set(
    Math.max(0, 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
    Math.max(0, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
    Math.max(0, -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s)
  )
}

const toLinear = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
const toSrgb = (c: number) => (c <= 0.0031308 ? c * 12.92 : 1.055 * c ** (1 / 2.4) - 0.055)

export function hexToLab(hex: string): Lab {
  const n = Number.parseInt(hex.slice(1), 16)
  const r = toLinear(((n >> 16) & 255) / 255)
  const g = toLinear(((n >> 8) & 255) / 255)
  const b = toLinear((n & 255) / 255)
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s
  ]
}

export function labToHex(lab: readonly number[]): string {
  let hex = '#'
  labToLinear(lab, {
    set(...rgb) {
      for (const c of rgb) {
        const byte = Math.round(Math.min(1, toSrgb(c)) * 255)
        hex += byte.toString(16).padStart(2, '0').toUpperCase()
      }
    }
  })
  return hex
}

function inGamut([L, a, b]: Lab): boolean {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3
  const rgb = [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s
  ]
  return rgb.every((c) => c >= -GAMUT_SLACK && c <= 1 + GAMUT_SLACK)
}

/** Raise L to stay readable on the dark background, keep the hue, and shrink chroma into sRGB. */
export function contrastGuard([L, a, b]: Lab, minL = GUARD_L): Lab {
  const l = Math.min(1, Math.max(L, minL))
  if (inGamut([l, a, b])) return [l, a, b]
  let low = 0
  let high = 1
  for (let i = 0; i < 20; i++) {
    const mid = (low + high) / 2
    if (inGamut([l, a * mid, b * mid])) low = mid
    else high = mid
  }
  return [l, a * low, b * low]
}

export const DEFAULT_PALETTE: PaletteLab = {
  core: hexToLab('#5FD6E6'),
  edge: hexToLab('#D8FBFF'),
  glow: hexToLab('#7FE9F5'),
  accent: hexToLab('#A9F3FF'),
  shadow: hexToLab('#0B1E24')
}

/** Palette roles as guarded OKLab. The shadow is the one colour meant to stay dark. */
export function paletteToLab(palette: Palette | null): PaletteLab {
  const lab = { ...DEFAULT_PALETTE }
  for (const { role, oklab } of palette?.colors ?? []) {
    lab[role] = role === 'shadow' ? [...oklab] : contrastGuard(oklab)
  }
  return lab
}
