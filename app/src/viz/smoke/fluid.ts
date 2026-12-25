import * as T from 'three'
import { config as c } from './config'
import { header, passes, vertexShader } from './shaders'
import { Lyrics } from './lyrics'
import { contrastGuard, DEFAULT_PALETTE, labToLinear, type PaletteLab } from '../color'

import type { Sample } from './fixture'
export class Fluid {
  static create() {
    const renderer = new T.WebGLRenderer({ antialias: false })
    if (renderer.extensions.has('EXT_color_buffer_float')) return new Fluid(renderer)
    renderer.dispose()
    renderer.forceContextLoss()
    return null
  }
  private camera = new T.Camera()
  private mesh = new T.Mesh(new T.PlaneGeometry(2, 2), new T.ShaderMaterial())
  private targets: T.WebGLRenderTarget[] = []
  private shaders = new Map<keyof typeof passes, T.ShaderMaterial>()
  private uniforms: Record<string, T.IUniform> = {}
  private lyrics = new Lyrics()
  private pair(w: number, h: number) {
    const make = () => {
      const rt = new T.WebGLRenderTarget(w, h, {
        type: T.HalfFloatType,
        depthBuffer: false
      })
      this.targets.push(rt)
      this.renderer.setRenderTarget(rt)
      this.renderer.setClearColor(0)
      this.renderer.clear()
      return rt
    }
    return {
      a: make(),
      b: make(),
      swap() {
        const tmp = this.a
        this.a = this.b
        this.b = tmp
      }
    }
  }
  private vel
  private pressure
  private div
  private dye
  private saved
  private palettes: Partial<Record<'A' | 'B', PaletteLab>> = {}
  private constructor(readonly renderer: T.WebGLRenderer) {
    this.vel = this.pair(...c.sim)
    this.pressure = this.pair(...c.sim)
    this.div = this.pair(...c.sim)
    this.dye = this.pair(...c.dye)
    this.saved = this.pair(...c.sim)
    this.renderer.setPixelRatio(1)
    this.mesh.frustumCulled = false
    this.mesh.material.dispose()
    this.set({
      velocity: null,
      pressure: null,
      divs: null,
      dye: null,
      lyrics: 0,
      wakeAge: 1,
      word: 0,
      dt: 0,
      grid: new T.Vector2(1 / c.sim[0], 1 / c.sim[1]),
      texel: new T.Vector2(1 / c.dye[0], 1 / c.dye[1]),
      mask: this.lyrics.mask.texture,
      blurMap: this.lyrics.blur.texture,
      ink: this.lyrics.ink.texture
    })
    for (const name of Object.keys(passes) as (keyof typeof passes)[]) {
      this.shaders.set(
        name,
        new T.ShaderMaterial({
          vertexShader,
          fragmentShader: header + passes[name] + '}',
          uniforms: this.uniforms,
          depthTest: false,
          depthWrite: false
        })
      )
    }
  }
  set(values: Record<string, unknown>) {
    for (const key in values) (this.uniforms[key] ??= { value: null }).value = values[key]
  }
  palette(side: 'A' | 'B', lab: PaletteLab) {
    if (this.palettes[side] === lab) return
    this.palettes[side] = lab
    for (const role of ['core', 'edge', 'glow', 'accent'] as const) {
      const key = role + side
      const rgb: T.Vector3 = (this.uniforms[key] ??= { value: new T.Vector3() }).value
      tone(role, lab, rgb)
      rgb.set(Math.sqrt(rgb.x), Math.sqrt(rgb.y), Math.sqrt(rgb.z))
    }
  }
  private draw(name: keyof typeof passes, target?: typeof this.vel) {
    this.uniforms.velocity!.value = this.vel.a.texture
    this.uniforms.pressure!.value = this.pressure.a.texture
    this.uniforms.divs!.value = this.div.a.texture
    this.uniforms.dye!.value = this.dye.a.texture
    this.mesh.material = this.shaders.get(name)!
    this.renderer.setRenderTarget(target?.b ?? null)
    this.renderer.render(this.mesh, this.camera)
    target?.swap()
  }
  resetLyrics() {
    this.lyrics.reset()
  }
  render(sample: Sample | null, dt: number, roll: number, wall: number, still: boolean) {
    const canvas = this.renderer.domElement
    const fresh = this.lyrics.update(sample, canvas.width, canvas.height, wall)
    this.uniforms.wakeAge!.value = this.lyrics.wakeAge
    this.uniforms.lyrics!.value = this.lyrics.visible ? this.lyrics.opacity : 0
    this.uniforms.word!.value = fresh && !still ? 1 : 0
    this.uniforms.dt!.value = dt
    if (roll >= 0) {
      const src = roll === 0 ? this.vel : this.saved,
        dst = roll === 0 ? this.saved : this.vel
      this.renderer.copyTextureToTexture(src.a.texture, dst.a.texture)
    }
    if (dt > 0) {
      this.draw('advect', this.vel)
      this.draw('curl', this.div)
      this.draw('force', this.vel)
      this.draw('divergence', this.div)
      for (let i = 0; i < c.jacobi; i++) this.draw('solve', this.pressure)
      this.draw('project', this.vel)
      this.draw('paint', this.dye)
    }
    this.draw('display')
  }
  dispose() {
    this.lyrics.dispose()
    for (const target of this.targets) target.dispose()
    for (const shader of this.shaders.values()) shader.dispose()
    this.mesh.geometry.dispose()
    this.renderer.domElement.remove()
    this.renderer.dispose()
    this.renderer.forceContextLoss()
  }
}
export function tone(role: keyof PaletteLab, lab: PaletteLab, rgb: T.Vector3) {
  const l = lab[role][0]
  let [, a, b] = lab[role]
  if (role === 'accent' || role === 'edge') {
    if (Math.hypot(a, b) < c.minChroma) [, a, b] = DEFAULT_PALETTE.core
    labToLinear(contrastGuard([Math.min(0.8, l), a * c.chromaGain, b * c.chromaGain]), rgb)
  } else labToLinear(lab[role], rgb)
  if (role === 'core') {
    const y = 0.2126 * rgb.x + 0.7152 * rgb.y + 0.0722 * rgb.z
    if (!y) rgb.setScalar(c.coreY)
    else rgb.multiplyScalar(c.coreY / y)
    const peak = Math.max(rgb.x, rgb.y, rgb.z)
    if (peak > 1) rgb.lerp(grey, (peak - 1) / (peak - c.coreY))
  }
  return rgb.clampScalar(0, 1)
}
const grey = new T.Vector3().setScalar(c.coreY)
