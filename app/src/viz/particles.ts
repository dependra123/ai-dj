import * as THREE from 'three'
import { PARTICLE_FRAGMENT, PARTICLE_VERTEX } from './shaders'

function seeds(count: number): THREE.BufferGeometry {
  const geometry = new THREE.BufferGeometry()
  const values = Float32Array.from({ length: count * 4 }, () => Math.random())
  geometry.setAttribute('seed', new THREE.BufferAttribute(values, 4))
  // The shader places the points, so there is no position attribute to take a count from.
  geometry.setDrawRange(0, count)
  return geometry
}

export class Particles {
  readonly uniforms = {
    uAccent: { value: new THREE.Vector3() },
    uTime: { value: 0 },
    uTwinkleTime: { value: 0 },
    /** Extra radius while a burst is out. */
    uBurst: { value: 0 },
    /** Share of the points that show. */
    uPopulation: { value: 0.5 },
    uTwinkle: { value: 0 },
    uPixels: { value: 8 },
    uGain: { value: 1 }
  }
  readonly points: THREE.Points<THREE.BufferGeometry, THREE.ShaderMaterial>

  constructor(count: number) {
    const material = new THREE.ShaderMaterial({
      vertexShader: PARTICLE_VERTEX,
      fragmentShader: PARTICLE_FRAGMENT,
      uniforms: this.uniforms,
      blending: THREE.AdditiveBlending,
      depthTest: false,
      depthWrite: false,
      transparent: true
    })
    this.points = new THREE.Points(seeds(count), material)
    this.points.frustumCulled = false
  }

  setCount(count: number): void {
    this.points.geometry.dispose()
    this.points.geometry = seeds(count)
  }

  dispose(): void {
    this.points.removeFromParent()
    this.points.geometry.dispose()
    this.points.material.dispose()
  }
}
