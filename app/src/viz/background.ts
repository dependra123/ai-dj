import * as THREE from 'three'
import { BACKGROUND_FRAGMENT, BACKGROUND_VERTEX } from './shaders'

const COVER_PX = 128
/** 80 px on a 1920 px wide window, at this texture's size. */
const BLUR_PX = 5

function blurred(image: HTMLImageElement): THREE.Texture {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = COVER_PX
  const context = canvas.getContext('2d')!
  context.filter = `blur(${BLUR_PX}px)`
  const side = Math.min(image.naturalWidth, image.naturalHeight)
  const x = (image.naturalWidth - side) / 2
  const y = (image.naturalHeight - side) / 2
  // Drawn past the edges so the blur has colour to pull in.
  const bleed = BLUR_PX * 2
  context.drawImage(image, x, y, side, side, -bleed, -bleed, COVER_PX + bleed * 2, COVER_PX + bleed * 2)
  const texture = new THREE.CanvasTexture(canvas)
  texture.colorSpace = THREE.SRGBColorSpace
  return texture
}

interface Cover {
  texture: THREE.Texture | null
}

/** Dark base, fog behind the orb and the drifting blurred cover. */
export class Background {
  private readonly blank = new THREE.DataTexture(new Uint8Array([0, 0, 0, 255]), 1, 1)
  readonly uniforms = {
    uBase: { value: new THREE.Vector3() },
    uShadow: { value: new THREE.Vector3() },
    uGlow: { value: new THREE.Vector3() },
    uShadowMix: { value: 0 },
    uFog: { value: 0 },
    uLift: { value: 1 },
    uAspect: { value: 1 },
    /** Height of the orb's centre, 0..1 from the bottom. */
    uCenter: { value: 0.5 },
    uTime: { value: 0 },
    uCover: { value: 0 },
    uCoverT: { value: 0 },
    uCoverA: { value: this.blank as THREE.Texture },
    uCoverB: { value: this.blank as THREE.Texture }
  }
  readonly mesh: THREE.Mesh<THREE.BufferGeometry, THREE.ShaderMaterial>
  private readonly covers = new Map<string, Cover>()
  private disposed = false

  /** `load` turns a control API path into an object URL. */
  constructor(private readonly load: (path: string) => Promise<string>) {
    this.blank.needsUpdate = true
    const triangle = new THREE.BufferGeometry()
    const corners = new Float32Array([-1, -1, 0, 3, -1, 0, -1, 3, 0])
    triangle.setAttribute('position', new THREE.BufferAttribute(corners, 3))
    const material = new THREE.ShaderMaterial({
      vertexShader: BACKGROUND_VERTEX,
      fragmentShader: BACKGROUND_FRAGMENT,
      uniforms: this.uniforms,
      depthTest: false,
      depthWrite: false
    })
    this.mesh = new THREE.Mesh(triangle, material)
    this.mesh.frustumCulled = false
    this.mesh.renderOrder = -1
  }

  setCovers(from: string | null, to: string | null, t: number): void {
    this.uniforms.uCoverA.value = this.texture(from)
    this.uniforms.uCoverB.value = this.texture(to)
    this.uniforms.uCoverT.value = t
    if (this.covers.size <= 2) return
    for (const [path, entry] of this.covers) {
      if (path === from || path === to) continue
      entry.texture?.dispose()
      this.covers.delete(path)
    }
  }

  private texture(path: string | null): THREE.Texture {
    if (!path) return this.blank
    let entry = this.covers.get(path)
    if (!entry) {
      entry = { texture: null }
      this.covers.set(path, entry)
      void this.fetch(path, entry)
    }
    return entry.texture ?? this.blank
  }

  private async fetch(path: string, entry: Cover): Promise<void> {
    let url: string | null = null
    try {
      url = await this.load(path)
      const image = new Image()
      image.src = url
      await image.decode()
      if (!this.disposed && this.covers.get(path) === entry) entry.texture = blurred(image)
    } catch {
      // No cover for this track: the fog alone is fine.
    } finally {
      if (url) URL.revokeObjectURL(url)
    }
  }

  dispose(): void {
    this.disposed = true
    this.covers.forEach((entry) => entry.texture?.dispose())
    this.covers.clear()
    this.blank.dispose()
    this.mesh.removeFromParent()
    this.mesh.geometry.dispose()
    this.mesh.material.dispose()
  }
}
