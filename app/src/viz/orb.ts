import * as THREE from 'three'
import { FILL_FRAGMENT, LINE_FRAGMENT, ORB_VERTEX, RIPPLES } from './shaders'

const RIPPLE_LIFE_S = 3

const color = () => ({ value: new THREE.Vector3() })
const number = (value = 0) => ({ value })

/** Colours are linear-light vectors, not THREE.Color, because they come straight from OKLab. */
export const orbUniforms = () => ({
  uCore: color(),
  uEdge: color(),
  uGlow: color(),
  /** Second palette, shown where the wipe has reached. */
  uCore2: color(),
  uEdge2: color(),
  uWipe: number(),
  uWipeDir: { value: new THREE.Vector3(1, 0, 0) },
  /** Share of triangles missing, 0..1. */
  uDissolve: number(),
  uFreq: number(2),
  uAmp: number(),
  uFine: number(1),
  uFlow: { value: new THREE.Vector3() },
  uBass: number(),
  uPunch: number(),
  uSharp: number(),
  uRipple: { value: Array.from({ length: RIPPLES }, () => new THREE.Vector4(0, 0, 0, 0)) },
  uRippleAge: { value: new Array<number>(RIPPLES).fill(0) },
  uWidth: number(1),
  uHighSharp: number(),
  uLineGain: number(1),
  uRimGain: number(1),
  uFillAlpha: number(0.06),
  uFlash: number(),
  uGain: number(1)
})
export type OrbUniforms = ReturnType<typeof orbUniforms>

/** Unshared vertices, each triangle carrying its own barycentric corners. */
function wireSphere(detail: number): THREE.BufferGeometry {
  const geometry = new THREE.IcosahedronGeometry(1, detail)
  geometry.deleteAttribute('normal')
  geometry.deleteAttribute('uv')
  const count = geometry.getAttribute('position').count
  const corners = new Uint8Array(count * 3)
  for (let i = 0; i < count; i++) corners[i * 3 + (i % 3)] = 255
  geometry.setAttribute('bary', new THREE.BufferAttribute(corners, 3, true))
  return geometry
}

const material = (fragmentShader: string, uniforms: OrbUniforms) =>
  new THREE.ShaderMaterial({
    vertexShader: ORB_VERTEX,
    fragmentShader,
    uniforms,
    blending: THREE.AdditiveBlending,
    depthTest: false,
    depthWrite: false,
    side: THREE.DoubleSide,
    transparent: true
  })

export interface OrbShell {
  readonly group: THREE.Group
  readonly uniforms: OrbUniforms
  dispose(): void
}

/** The orb: one displaced sphere drawn as lines, then as a faint fill. */
export class Orb implements OrbShell {
  readonly group = new THREE.Group()
  readonly uniforms = orbUniforms()
  private readonly meshes = new Set<THREE.Mesh>()
  private readonly main: OrbShell
  private geometry: THREE.BufferGeometry
  private nextRipple = 0

  constructor(detail: number) {
    this.geometry = wireSphere(detail)
    this.main = this.shell({}, this.group)
  }

  /**
   * Another orb on the same geometry. It follows every uniform of the main orb except the ones you
   * pass in, so a ghost needs only its own `uGain` and a scale. Add `group` to the scene yourself.
   */
  shell(own: Partial<OrbUniforms>, group = new THREE.Group()): OrbShell {
    const uniforms: OrbUniforms = { ...this.uniforms, ...own }
    const materials = [material(LINE_FRAGMENT, uniforms), material(FILL_FRAGMENT, uniforms)]
    const meshes = materials.map((m) => new THREE.Mesh(this.geometry, m))
    for (const mesh of meshes) {
      mesh.frustumCulled = false
      this.meshes.add(mesh)
      group.add(mesh)
    }
    return {
      group,
      uniforms,
      dispose: () => {
        group.removeFromParent()
        meshes.forEach((mesh) => this.meshes.delete(mesh))
        materials.forEach((m) => m.dispose())
      }
    }
  }

  setDetail(detail: number): void {
    const old = this.geometry
    this.geometry = wireSphere(detail)
    this.meshes.forEach((mesh) => (mesh.geometry = this.geometry))
    old.dispose()
  }

  /** Start a ripple at a random point on the sphere, replacing the oldest. */
  ripple(size: number): void {
    const { uRipple, uRippleAge } = this.uniforms
    const z = Math.random() * 2 - 1
    const angle = Math.random() * Math.PI * 2
    const r = Math.sqrt(1 - z * z)
    uRipple.value[this.nextRipple]!.set(r * Math.cos(angle), r * Math.sin(angle), z, size)
    uRippleAge.value[this.nextRipple] = 0
    this.nextRipple = (this.nextRipple + 1) % RIPPLES
  }

  ageRipples(dt: number): void {
    const { uRipple, uRippleAge } = this.uniforms
    for (let i = 0; i < RIPPLES; i++) {
      const age = uRippleAge.value[i]! + dt
      uRippleAge.value[i] = age
      if (age > RIPPLE_LIFE_S) uRipple.value[i]!.w = 0
    }
  }

  dispose(): void {
    this.main.dispose()
    this.geometry.dispose()
  }
}
