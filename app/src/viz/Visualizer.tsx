import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import { engineClient } from '../shared/engine-client'

/** Scaffold orb: a rotating wireframe sphere tinted by the current palette. Job G replaces it. */
export function Visualizer() {
  const host = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const parent = host.current
    if (!parent) return
    const client = engineClient()
    const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
    renderer.setPixelRatio(window.devicePixelRatio)
    renderer.setClearColor('#07080B')
    parent.append(renderer.domElement)

    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 20)
    camera.position.z = 3.6
    const geometry = new THREE.IcosahedronGeometry(1, 6)
    const material = new THREE.MeshBasicMaterial({ color: '#5FD6E6', wireframe: true })
    const orb = new THREE.Mesh(geometry, material)
    scene.add(orb)

    const target = new THREE.Color('#5FD6E6')
    const setPalette = () => {
      const colors = client.store.getState().nowPlaying?.palette.colors
      target.set(colors?.find((c) => c.role === 'core')?.hex ?? '#5FD6E6')
    }
    setPalette()
    const stopStore = client.store.subscribe(setPalette)

    const resize = new ResizeObserver(() => {
      const { clientWidth: width, clientHeight: height } = parent
      if (!width || !height) return
      renderer.setSize(width, height)
      camera.aspect = width / height
      camera.updateProjectionMatrix()
    })
    resize.observe(parent)

    let last = performance.now()
    renderer.setAnimationLoop((now) => {
      const dt = Math.min(0.1, (now - last) / 1000)
      last = now
      const ease = 1 - Math.exp(-dt / 0.15)
      orb.rotation.y += dt * 0.4
      orb.rotation.x += dt * 0.1
      const size = 1 + 0.12 * (client.telemetry.current?.bass ?? 0)
      orb.scale.setScalar(orb.scale.x + (size - orb.scale.x) * ease)
      material.color.lerp(target, ease)
      renderer.render(scene, camera)
    })

    return () => {
      renderer.setAnimationLoop(null)
      resize.disconnect()
      stopStore()
      geometry.dispose()
      material.dispose()
      renderer.dispose()
      renderer.domElement.remove()
    }
  }, [])

  return <div ref={host} style={{ position: 'fixed', inset: 0 }} />
}
