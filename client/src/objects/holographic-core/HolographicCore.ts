/**
 * HolographicCore -- an original futuristic AI reactor core.
 *
 * Deliberately NOT modelled on any film asset: the design is concentric
 * geometry, counter-rotating rings, radial spokes and a pulsing energy
 * sphere, all built procedurally from primitives. No copied artwork.
 *
 * This is the object Jarvis will eventually drive (Phase 19). It already
 * implements `handleEnergy`, so once the PC-side audio tap exists the core
 * reacts to speech with no change here: quiet speech nudges the rings,
 * loud speech drives the whole assembly.
 */

import {
  AdditiveBlending,
  BackSide,
  BufferGeometry,
  Color,
  Float32BufferAttribute,
  Group,
  IcosahedronGeometry,
  Mesh,
  MeshBasicMaterial,
  Points,
  PointsMaterial,
  SphereGeometry,
  TorusGeometry,
  Vector3,
} from 'three'

import type {
  FrameContext,
  HologramObject,
  HologramObjectFactory,
  HologramObjectMetadata,
  InteractionInput,
  VisualEnergy,
} from '../HologramObject'

const CORE_COLOR = 0x7fe8ff
const RING_COLOR = 0x35b6ff
const SPOKE_COLOR = 0x9fd8ff

interface Ring {
  mesh: Mesh
  axis: 'x' | 'y' | 'z'
  speed: number
  baseScale: number
}

class HolographicCore implements HologramObject {
  readonly metadata: HologramObjectMetadata = {
    id: 'core',
    name: 'Holographic Core',
    description: 'Original glowing AI reactor core with counter-rotating rings; reacts to audio energy.',
    radius: 2.8,
  }

  private root = new Group()
  private rings: Ring[] = []
  private sphere?: Mesh
  private halo?: Mesh
  private spokes = new Group()
  private particles?: Points
  private disposables: Array<{ dispose(): void }> = []

  private t = 0
  private energy = 0
  private energyTarget = 0
  private targetScale = 1
  private currentScale = 1
  private paused = false
  private targetPos = new Vector3()

  createScene(): Group {
    this.root.name = 'HolographicCore'
    this.buildSphere()
    this.buildRings()
    this.buildSpokes()
    this.buildParticles()
    return this.root
  }

  private track<T extends { dispose(): void }>(x: T): T {
    this.disposables.push(x)
    return x
  }

  private buildSphere(): void {
    const geo = this.track(new IcosahedronGeometry(0.62, 3))
    const mat = this.track(new MeshBasicMaterial({
      color: new Color(CORE_COLOR),
      wireframe: true,
      transparent: true,
      opacity: 0.9,
      blending: AdditiveBlending,
      depthWrite: false,
    }))
    this.sphere = new Mesh(geo, mat)
    this.sphere.name = 'EnergySphere'
    this.root.add(this.sphere)

    const haloGeo = this.track(new SphereGeometry(1.05, 24, 24))
    const haloMat = this.track(new MeshBasicMaterial({
      color: new Color(CORE_COLOR),
      transparent: true,
      opacity: 0.16,
      blending: AdditiveBlending,
      side: BackSide,
      depthWrite: false,
    }))
    this.halo = new Mesh(haloGeo, haloMat)
    this.halo.name = 'CoreHalo'
    this.root.add(this.halo)
  }

  private buildRings(): void {
    const specs: Array<{ r: number; tube: number; axis: 'x' | 'y' | 'z'; speed: number }> = [
      { r: 1.25, tube: 0.028, axis: 'y', speed: 0.9 },
      { r: 1.6, tube: 0.022, axis: 'x', speed: -0.65 },
      { r: 1.95, tube: 0.018, axis: 'z', speed: 0.45 },
      { r: 2.3, tube: 0.014, axis: 'y', speed: -0.3 },
    ]
    for (const [i, s] of specs.entries()) {
      const geo = this.track(new TorusGeometry(s.r, s.tube, 8, 96))
      const mat = this.track(new MeshBasicMaterial({
        color: new Color(RING_COLOR),
        transparent: true,
        opacity: 0.75 - i * 0.1,
        blending: AdditiveBlending,
        depthWrite: false,
      }))
      const mesh = new Mesh(geo, mat)
      mesh.name = `Ring${i + 1}`
      // Offset each ring so they never sit coplanar, which would alias badly
      // at the small on-screen size each pyramid view gets.
      mesh.rotation.set(i * 0.4, i * 0.7, i * 0.25)
      this.root.add(mesh)
      this.rings.push({ mesh, axis: s.axis, speed: s.speed, baseScale: 1 })
    }
  }

  private buildSpokes(): void {
    this.spokes.name = 'RadialSpokes'
    const geo = this.track(new TorusGeometry(0.9, 0.008, 6, 24, Math.PI / 7))
    const mat = this.track(new MeshBasicMaterial({
      color: new Color(SPOKE_COLOR),
      transparent: true,
      opacity: 0.5,
      blending: AdditiveBlending,
      depthWrite: false,
    }))
    const count = 8
    for (let i = 0; i < count; i++) {
      const spoke = new Mesh(geo, mat)
      spoke.rotation.z = (i / count) * Math.PI * 2
      this.spokes.add(spoke)
    }
    this.root.add(this.spokes)
  }

  private buildParticles(): void {
    // A single Points cloud: one draw call for the whole particle field.
    const count = 220
    const positions = new Float32Array(count * 3)
    for (let i = 0; i < count; i++) {
      // Deterministic spiral shell, not Math.random(), so every device shows
      // the identical hologram.
      const t = i / count
      const phi = Math.acos(1 - 2 * t)
      const theta = Math.PI * (1 + Math.sqrt(5)) * i
      const r = 1.15 + (i % 7) * 0.14
      positions[i * 3] = Math.sin(phi) * Math.cos(theta) * r
      positions[i * 3 + 1] = Math.cos(phi) * r * 0.75
      positions[i * 3 + 2] = Math.sin(phi) * Math.sin(theta) * r
    }
    const geo = this.track(new BufferGeometry())
    geo.setAttribute('position', new Float32BufferAttribute(positions, 3))
    const mat = this.track(new PointsMaterial({
      color: new Color(CORE_COLOR),
      size: 0.035,
      transparent: true,
      opacity: 0.7,
      blending: AdditiveBlending,
      depthWrite: false,
      sizeAttenuation: true,
    }))
    this.particles = new Points(geo, mat)
    this.particles.name = 'CoreParticles'
    this.root.add(this.particles)
  }

  // -------------------------------------------------------------- runtime

  update(ctx: FrameContext): void {
    const rate = this.paused ? 0 : 1
    this.t += ctx.dt * rate

    // Ease energy toward its target so a burst of speech does not strobe.
    this.energy += (this.energyTarget - this.energy) * Math.min(1, ctx.dt * 9)
    const e = this.energy

    for (const ring of this.rings) {
      const spin = ring.speed * ctx.dt * rate * (1 + e * 2.5)
      if (ring.axis === 'x') ring.mesh.rotation.x += spin
      else if (ring.axis === 'y') ring.mesh.rotation.y += spin
      else ring.mesh.rotation.z += spin
      ring.mesh.scale.setScalar(ring.baseScale * (1 + e * 0.12))
    }

    const pulse = 1 + Math.sin(this.t * 2.2) * 0.06 + e * 0.4
    this.sphere?.scale.setScalar(pulse)
    this.sphere && (this.sphere.rotation.y += ctx.dt * 0.35 * rate)
    if (this.halo) {
      this.halo.scale.setScalar(pulse * 1.02)
      ;(this.halo.material as MeshBasicMaterial).opacity = 0.12 + e * 0.4
    }
    this.spokes.rotation.z += ctx.dt * 0.22 * rate
    if (this.particles) {
      this.particles.rotation.y -= ctx.dt * 0.18 * rate
      ;(this.particles.material as PointsMaterial).opacity = 0.45 + e * 0.5
    }

    this.currentScale += (this.targetScale - this.currentScale) * Math.min(1, ctx.dt * 12)
    this.root.scale.setScalar(this.currentScale)
    this.root.position.lerp(this.targetPos, Math.min(1, ctx.dt * 14))
  }

  handleInteraction(input: InteractionInput): void {
    this.paused = input.interaction === 'paused'
    if (this.paused) return
    const [px, py, pz] = input.positionDelta
    if (px || py || pz) {
      this.targetPos.set(
        clamp(this.targetPos.x + px, -2.2, 2.2),
        clamp(this.targetPos.y + py, -2.2, 2.2),
        clamp(this.targetPos.z + pz, -2.2, 2.2),
      )
    }
    if (input.scaleDelta) {
      this.targetScale = clamp(this.targetScale * Math.exp(input.scaleDelta), 0.35, 4)
    }
    // Pinching hard also charges the core, so the gesture has a visible
    // effect even before the user starts dragging.
    this.energyTarget = Math.max(this.energyTarget, (1 - input.pinch) * 0.5)
  }

  handleEnergy(e: VisualEnergy): void {
    this.energyTarget = clamp(e.energy, 0, 1)
  }

  dispose(): void {
    for (const d of this.disposables) d.dispose()
    this.disposables = []
    this.rings = []
    this.spokes.clear()
    this.root.clear()
  }
}

function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v
}

export const holographicCoreFactory: HologramObjectFactory = {
  metadata: {
    id: 'core',
    name: 'Holographic Core',
    description: 'Original glowing AI reactor core with counter-rotating rings; reacts to audio energy.',
    radius: 2.8,
  },
  create: () => new HolographicCore(),
}
