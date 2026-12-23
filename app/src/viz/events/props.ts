import * as THREE from 'three'
import type { VizContext } from '../effects'
import type { OrbShell, OrbUniforms } from '../orb'
import { GlitchPass, TrailPass } from './passes'

const CLOUD_POINTS = 6000
const number = (value = 0) => ({ value })
const color = () => ({ value: new THREE.Vector3() })

const additive = (
  vertexShader: string,
  fragmentShader: string,
  uniforms: Record<string, THREE.IUniform>
): THREE.ShaderMaterial =>
  new THREE.ShaderMaterial({
    vertexShader,
    fragmentShader,
    uniforms,
    blending: THREE.AdditiveBlending,
    depthTest: false,
    depthWrite: false,
    transparent: true
  })

/** Everything the effects put on screen beyond the stage's own uniforms. Built once per stage. */
export class Props {
  readonly ghosts: OrbShell[]
  /** A second skin that draws only a white rim. */
  readonly rim: OrbShell
  /** The incoming track's own orb for a double drop. */
  readonly twin: OrbShell
  readonly twinColors = { uCore: color(), uEdge: color(), uGlow: color() }
  readonly ring: THREE.Mesh<THREE.SphereGeometry, THREE.ShaderMaterial>
  /** Points thrown off the surface of the orb. */
  readonly cloud: THREE.Points<THREE.BufferGeometry, THREE.ShaderMaterial>
  readonly trail = new TrailPass()
  readonly glitch = new GlitchPass()
  private readonly removers: (() => void)[]
  private readonly shells: OrbShell[]

  constructor(private readonly ctx: VizContext) {
    const { orb, scene, particles } = ctx
    const shell = (own: Partial<OrbUniforms>, fill: boolean) => {
      const made = orb.shell(own)
      // A shell is lines then fill. Ghosts skip the fill, which saves half their cost.
      made.group.children[1]!.visible = fill
      made.group.visible = false
      scene.add(made.group)
      return made
    }
    this.ghosts = [0, 1, 2].map(() => shell({ uGain: number() }, false))
    this.rim = shell(
      { uGain: number(), uFlash: number(1), uLineGain: number(0.2), uRimGain: number(14) },
      false
    )
    this.twin = shell({ ...this.twinColors, uWipe: number(), uGain: number(1) }, true)
    this.shells = [...this.ghosts, this.rim, this.twin]

    this.ring = new THREE.Mesh(
      new THREE.SphereGeometry(1, 96, 64),
      additive(
        /* glsl */ `
        varying vec3 vDir;
        void main() {
          vDir = normalize(position);
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        }`,
        /* glsl */ `
        uniform vec3 uEdge;
        uniform float uAt, uGain;
        varying vec3 vDir;
        void main() {
          // Distance along the surface from the point facing the camera.
          float off = (acos(clamp(vDir.z, -1.0, 1.0)) - uAt * 3.14159265) / 0.07;
          gl_FragColor = vec4(mix(uEdge, vec3(1.0), 0.5) * exp(-off * off) * uGain, 1.0);
        }`,
        { uEdge: orb.uniforms.uEdge, uAt: number(), uGain: number() }
      )
    )

    const points = new THREE.BufferGeometry()
    const seed = Float32Array.from({ length: CLOUD_POINTS * 4 }, () => Math.random())
    points.setAttribute('seed', new THREE.BufferAttribute(seed, 4))
    this.cloud = new THREE.Points(
      points,
      additive(
        /* glsl */ `
        attribute vec4 seed;
        uniform float uOut, uPixels;
        varying float vBright;
        void main() {
          float z = seed.x * 2.0 - 1.0;
          float a = seed.y * 6.2831853 + uOut * (seed.w - 0.5) * 2.5;
          vec3 p = vec3(sqrt(1.0 - z * z) * vec2(cos(a), sin(a)), z);
          p *= 1.02 + uOut * (0.1 + 1.1 * seed.z * seed.z);
          vec4 view = modelViewMatrix * vec4(p, 1.0);
          gl_Position = projectionMatrix * view;
          gl_PointSize = max(uPixels * (0.7 + seed.w) / -view.z, 1.5);
          vBright = 0.5 + 0.5 * seed.w;
        }`,
        /* glsl */ `
        uniform vec3 uCore, uEdge;
        uniform float uGain;
        varying float vBright;
        void main() {
          float r = length(gl_PointCoord - 0.5) * 2.0;
          gl_FragColor = vec4(mix(uCore, uEdge, vBright) * vBright * uGain * smoothstep(1.0, 0.0, r), 1.0);
        }`,
        {
          uCore: orb.uniforms.uCore,
          uEdge: orb.uniforms.uEdge,
          uPixels: particles.uniforms.uPixels,
          uOut: number(),
          uGain: number()
        }
      )
    )
    for (const object of [this.ring, this.cloud]) {
      object.frustumCulled = false
      object.visible = false
      scene.add(object)
    }
    // Each goes in right after the scene render, so the trail ends up first.
    this.removers = [ctx.addPass(this.glitch), ctx.addPass(this.trail)]
  }

  /** Back to nothing showing. Called every frame before the live effects draw, so none can stick. */
  reset(): void {
    const { orb, particles } = this.ctx
    const { uDissolve, uWipe } = orb.uniforms
    uDissolve.value = uWipe.value = 0
    orb.group.position.x = 0
    particles.points.scale.setScalar(1)
    for (const shell of this.shells) {
      shell.group.visible = false
      shell.group.position.x = 0
    }
    this.ring.visible = this.cloud.visible = false
    this.trail.enabled = this.glitch.enabled = false
    this.glitch.uniforms.uAmount.value = 0
  }

  /** Draw the new shaders once, unseen, so the first real effect doesn't stall a frame on compiling. */
  warm(): void {
    // A lost context can leave the last effect's brightness behind.
    this.ring.material.uniforms.uGain!.value = this.cloud.material.uniforms.uGain!.value = 0
    this.ring.visible = this.cloud.visible = true
    this.trail.enabled = this.glitch.enabled = true
  }

  /** Put a shell over the orb, turned the same way. */
  place(shell: OrbShell, scale: number): void {
    const { group } = this.ctx.orb
    shell.group.visible = true
    shell.group.rotation.copy(group.rotation)
    shell.group.scale.setScalar(scale)
  }

  /** Show the thrown points: `out` is how far they have flown, 0..1. */
  throwPoints(out: number, gain: number): void {
    const { cloud } = this
    const { uOut, uGain } = cloud.material.uniforms
    cloud.visible = true
    cloud.rotation.copy(this.ctx.orb.group.rotation)
    // Follow the quality level through the stage's own particle count.
    cloud.geometry.setDrawRange(0, this.ctx.particles.points.geometry.drawRange.count)
    uOut!.value = out
    uGain!.value = gain
  }

  dispose(): void {
    this.reset()
    for (const shell of this.shells) shell.dispose()
    for (const object of [this.ring, this.cloud]) {
      object.removeFromParent()
      object.geometry.dispose()
      object.material.dispose()
    }
    this.removers.forEach((remove) => remove())
  }
}
