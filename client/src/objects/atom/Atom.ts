/**
 * Stylised atom.
 *
 * Explicitly NOT a quantum-mechanically accurate visualisation -- the brief
 * asks for visual clarity, so this is the classical Bohr picture: a nucleus
 * of packed nucleons with electrons on tilted circular orbits.
 *
 * Scene graph, as specified:
 *
 *   Atom
 *   |- Nucleus
 *   |   |- Proton  x N
 *   |   \- Neutron x N
 *   |- ElectronOrbit1 -> Electron
 *   |- ElectronOrbit2 -> Electron
 *   \- ElectronOrbit3 -> Electron
 *
 * Everything is additively blended and emissive. That is a deliberate choice
 * for pyramid holography: the acrylic reflects light rather than blocking it,
 * so bright marks on black read as solid and dark pixels read as absent. A
 * conventionally lit model with dark shading would mostly disappear.
 */

import {
  AdditiveBlending,
  BackSide,
  Color,
  Group,
  IcosahedronGeometry,
  Mesh,
  MeshBasicMaterial,
  RingGeometry,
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

const PROTON_COLOR = 0x9fe8ff
const NEUTRON_COLOR = 0x3fa2ff
const ELECTRON_COLOR = 0xd8feff
const ORBIT_COLOR = 0x39c4ff

interface Orbit {
  group: Group
  electron: Mesh
  speed: number
  radius: number
  phase: number
}

class Atom implements HologramObject {
  readonly metadata: HologramObjectMetadata = {
    id: 'atom',
    name: 'Atom',
    description: 'Stylised Bohr-model atom with a glowing nucleus and three electron orbits.',
    radius: 2.6,
    selectable: ['nucleus', 'electron1', 'electron2', 'electron3'],
  }

  private root = new Group()
  private nucleus = new Group()
  private orbits: Orbit[] = []
  private glow?: Mesh
  private disposables: Array<{ dispose(): void }> = []

  private targetScale = 1
  private currentScale = 1
  private pulse = 0
  private energy = 0
  private paused = false
  private selected: string | null = null
  private targetPos = new Vector3()

  createScene(): Group {
    this.root.name = 'Atom'

    this.buildNucleus()
    this.buildGlow()
    this.buildOrbit(1.35, 0.0, 0.0, 1.9)
    this.buildOrbit(1.75, Math.PI / 2.6, Math.PI / 3, -1.35)
    this.buildOrbit(2.15, -Math.PI / 3.2, -Math.PI / 4, 1.05)

    this.root.add(this.nucleus)
    return this.root
  }

  // ------------------------------------------------------------- building

  private track<T extends { dispose(): void }>(x: T): T {
    this.disposables.push(x)
    return x
  }

  private buildNucleus(): void {
    this.nucleus.name = 'Nucleus'
    // One geometry and two materials shared across every nucleon. Twelve
    // separate geometries would be twelve draw calls for identical spheres.
    const geo = this.track(new IcosahedronGeometry(0.17, 2))
    const protonMat = this.track(new MeshBasicMaterial({ color: PROTON_COLOR }))
    const neutronMat = this.track(new MeshBasicMaterial({ color: NEUTRON_COLOR }))

    // Deterministic quasi-uniform packing (golden-angle spiral). A random
    // arrangement would differ on every device showing the same hologram.
    const count = 12
    const golden = Math.PI * (3 - Math.sqrt(5))
    for (let i = 0; i < count; i++) {
      const y = 1 - (i / (count - 1)) * 2
      const r = Math.sqrt(Math.max(0, 1 - y * y))
      const theta = golden * i
      const isProton = i % 2 === 0
      const nucleon = new Mesh(geo, isProton ? protonMat : neutronMat)
      nucleon.name = isProton ? 'Proton' : 'Neutron'
      nucleon.position.set(
        Math.cos(theta) * r * 0.34,
        y * 0.34,
        Math.sin(theta) * r * 0.34,
      )
      this.nucleus.add(nucleon)
    }
  }

  private buildGlow(): void {
    // Back-side additive sphere: a cheap volumetric halo that costs one draw
    // call and no post-processing. Real bloom would mean an EffectComposer
    // pass per view, i.e. four times the cost on the phone.
    const geo = this.track(new SphereGeometry(0.85, 24, 24))
    const mat = this.track(new MeshBasicMaterial({
      color: new Color(0x4fc8ff),
      transparent: true,
      opacity: 0.30,
      blending: AdditiveBlending,
      side: BackSide,
      depthWrite: false,
    }))
    this.glow = new Mesh(geo, mat)
    this.glow.name = 'NucleusGlow'
    this.root.add(this.glow)
  }

  private buildOrbit(radius: number, tiltX: number, tiltZ: number, speed: number): void {
    const group = new Group()
    group.name = `ElectronOrbit${this.orbits.length + 1}`
    group.rotation.set(tiltX, 0, tiltZ)

    const ringGeo = this.track(new TorusGeometry(radius, 0.012, 8, 128))
    const ringMat = this.track(new MeshBasicMaterial({
      color: ORBIT_COLOR,
      transparent: true,
      opacity: 0.55,
      blending: AdditiveBlending,
      depthWrite: false,
    }))
    const ring = new Mesh(ringGeo, ringMat)
    ring.name = 'OrbitRing'
    group.add(ring)

    const eGeo = this.track(new SphereGeometry(0.085, 16, 16))
    const eMat = this.track(new MeshBasicMaterial({ color: ELECTRON_COLOR }))
    const electron = new Mesh(eGeo, eMat)
    electron.name = 'Electron'
    group.add(electron)

    const haloGeo = this.track(new RingGeometry(0.1, 0.2, 16))
    const haloMat = this.track(new MeshBasicMaterial({
      color: ELECTRON_COLOR,
      transparent: true,
      opacity: 0.35,
      blending: AdditiveBlending,
      depthWrite: false,
    }))
    const halo = new Mesh(haloGeo, haloMat)
    halo.name = 'ElectronHalo'
    electron.add(halo)

    this.root.add(group)
    this.orbits.push({
      group,
      electron,
      speed,
      radius,
      phase: this.orbits.length * 2.1,
    })
  }

  // -------------------------------------------------------------- runtime

  update(ctx: FrameContext): void {
    const rate = this.paused ? 0 : 1

    for (const orbit of this.orbits) {
      orbit.phase += orbit.speed * ctx.dt * rate
      orbit.electron.position.set(
        Math.cos(orbit.phase) * orbit.radius,
        0,
        Math.sin(orbit.phase) * orbit.radius,
      )
      // Keep the halo disc facing outward so it reads as a glow, not a coin.
      orbit.electron.lookAt(0, 0, 0)
    }

    this.pulse += ctx.dt * (1.6 + this.energy * 5)
    const breathe = 1 + Math.sin(this.pulse) * 0.045 + this.energy * 0.25
    this.nucleus.scale.setScalar(breathe)
    if (this.glow) {
      this.glow.scale.setScalar(breathe * (1 + this.energy * 0.5))
      const mat = this.glow.material as MeshBasicMaterial
      mat.opacity = 0.26 + this.energy * 0.35
    }

    // Ease toward the target scale instead of snapping. Gesture input is
    // noisy at the edges and an eased scale hides a dropped packet entirely.
    this.currentScale += (this.targetScale - this.currentScale) * Math.min(1, ctx.dt * 12)
    this.root.scale.setScalar(this.currentScale)

    // The atom spins on its own: there is no manual rotation binding any more,
    // and a static object in a pyramid reads as a photograph.
    this.root.rotation.y += ctx.dt * 0.35 * rate
    this.root.position.lerp(this.targetPos, Math.min(1, ctx.dt * 14))
  }

  handleInteraction(input: InteractionInput): void {
    this.paused = input.interaction === 'paused'
    if (this.paused) return


    if (input.scaleDelta) {
      // Scale arrives in log space, so exp() makes it exactly reversible:
      // any hand motion that returns to its starting separation restores the
      // original size. See pc/hologram_pc/interaction/engine.py::_scale.
      this.targetScale = clamp(this.targetScale * Math.exp(input.scaleDelta), 0.35, 4)
    }

    const [px, py, pz] = input.positionDelta
    if (px || py || pz) {
      this.targetPos.set(
        clamp(this.targetPos.x + px, -2.2, 2.2),
        clamp(this.targetPos.y + py, -2.2, 2.2),
        clamp(this.targetPos.z + pz, -2.2, 2.2),
      )
    }

    // A 'point' gesture selects; the nucleus brightens so the operator can
    // see the selection landed. Ray-picking individual electrons is a Phase 9
    // concern and needs the pointer ray, which the protocol does not carry yet.
    const selected = input.interaction === 'select' ? (input.target ?? 'nucleus') : null
    if (selected !== this.selected) {
      this.selected = selected
      if (this.glow) {
        (this.glow.material as MeshBasicMaterial).color.set(
          selected ? 0xbfefff : 0x4fc8ff)
      }
    }
  }

  handleEnergy(e: VisualEnergy): void {
    this.energy = clamp(e.energy, 0, 1)
  }

  dispose(): void {
    for (const d of this.disposables) d.dispose()
    this.disposables = []
    this.orbits = []
    this.root.clear()
    this.nucleus.clear()
  }
}

function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v
}

export const atomFactory: HologramObjectFactory = {
  metadata: {
    id: 'atom',
    name: 'Atom',
    description: 'Stylised Bohr-model atom with a glowing nucleus and three electron orbits.',
    radius: 2.6,
    selectable: ['nucleus', 'electron1', 'electron2', 'electron3'],
  },
  create: () => new Atom(),
}
