import { Pass } from 'postprocessing'
import * as THREE from 'three'

const VERTEX = /* glsl */ `
varying vec2 vUv;
void main() {
  vUv = position.xy * 0.5 + 0.5;
  gl_Position = vec4(position.xy, 1.0, 1.0);
}`

const fullscreen = (fragmentShader: string, uniforms: Record<string, THREE.IUniform>) =>
  new THREE.ShaderMaterial({
    vertexShader: VERTEX,
    fragmentShader,
    uniforms,
    depthTest: false,
    depthWrite: false,
    toneMapped: false
  })

const target = () => new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, depthBuffer: false })

/** Motion trail: each frame keeps the brighter of the picture and a faded copy of the last one. */
export class TrailPass extends Pass {
  /** Share of the last frame that survives, 0..1. */
  damp = 0
  /** Forget the history before the next frame, so an old picture never smears into a new effect. */
  fresh = true
  private history = target()
  private next = target()
  private readonly uniforms = {
    tInput: { value: null as THREE.Texture | null },
    tHistory: { value: null as THREE.Texture | null },
    uDamp: { value: 0 }
  }

  constructor() {
    super('TrailPass')
    this.fullscreenMaterial = fullscreen(
      /* glsl */ `
      uniform sampler2D tInput, tHistory;
      uniform float uDamp;
      varying vec2 vUv;
      void main() {
        gl_FragColor = max(texture2D(tInput, vUv), texture2D(tHistory, vUv) * uDamp);
      }`,
      this.uniforms
    )
  }

  override setSize(width: number, height: number): void {
    this.history.setSize(width, height)
    this.next.setSize(width, height)
    this.fresh = true
  }

  override render(
    renderer: THREE.WebGLRenderer,
    input: THREE.WebGLRenderTarget,
    output: THREE.WebGLRenderTarget
  ): void {
    const u = this.uniforms
    u.tInput.value = input.texture
    u.tHistory.value = this.history.texture
    u.uDamp.value = this.fresh ? 0 : this.damp
    this.fresh = false
    renderer.setRenderTarget(this.next)
    renderer.render(this.scene, this.camera)
    u.tInput.value = this.next.texture
    u.uDamp.value = 0
    renderer.setRenderTarget(this.renderToScreen ? null : output)
    renderer.render(this.scene, this.camera)
    ;[this.history, this.next] = [this.next, this.history]
  }
}

/** RGB split that grows toward the edges, with sideways slices jumping about. */
export class GlitchPass extends Pass {
  readonly uniforms = {
    tInput: { value: null as THREE.Texture | null },
    uAmount: { value: 0 },
    /** Changes a few times a beat, which moves the slices. */
    uSeed: { value: 0 }
  }

  constructor() {
    super('GlitchPass')
    this.fullscreenMaterial = fullscreen(
      /* glsl */ `
      uniform sampler2D tInput;
      uniform float uAmount, uSeed;
      varying vec2 vUv;
      float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
      void main() {
        float row = floor(vUv.y * 24.0);
        float jump = step(0.72, hash(vec2(row, uSeed))) * (hash(vec2(uSeed, row)) - 0.5);
        vec2 uv = vUv + vec2(jump * 0.09 * uAmount, 0.0);
        // Chromatic aberration from the centre, plus a flat sideways split.
        vec2 split = (vUv - 0.5) * 0.035 * uAmount + vec2(0.006 * uAmount, 0.0);
        gl_FragColor = vec4(
          texture2D(tInput, uv + split).r,
          texture2D(tInput, uv).g,
          texture2D(tInput, uv - split).b,
          1.0);
      }`,
      this.uniforms
    )
  }

  override render(
    renderer: THREE.WebGLRenderer,
    input: THREE.WebGLRenderTarget,
    output: THREE.WebGLRenderTarget
  ): void {
    this.uniforms.tInput.value = input.texture
    renderer.setRenderTarget(this.renderToScreen ? null : output)
    renderer.render(this.scene, this.camera)
  }
}
