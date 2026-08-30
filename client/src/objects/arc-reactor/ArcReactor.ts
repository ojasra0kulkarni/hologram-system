/**
 * Arc Reactor -- a downloaded glTF model, not procedural geometry.
 *
 * The model is a Sketchfab export: 140 meshes, ~188k triangles, 38 PBR
 * materials, 29 textures. Two consequences drive everything below.
 *
 * 1. PBR MATERIALS NEED LIGHT.
 *    Every other object in this project is unlit emissive geometry on black,
 *    so the scene has no lights at all. Dropped in unchanged this model would
 *    render pure black. The object therefore carries its own lights, added to
 *    its own group -- the Stage stays lighting-agnostic and the other objects
 *    are unaffected.
 *
 * 2. DARK PBR SHADING DISAPPEARS IN A PYRAMID.
 *    Pepper's ghost shows reflected *emitted* light, so mid-grey metal reads
 *    as nothing. On load every material gets its emissive channel lifted from
 *    its own base colour, which keeps the model's shape and colour while
 *    making it self-luminous enough to survive the acrylic.
 *
 * The model is loaded from /models/arc_reactor.glb, served by the PC as a
 * static file rather than bundled -- see server/app.py.
 */

import {
  AmbientLight,
  Box3,
  Color,
  DirectionalLight,
  Group,
  Mesh,
  MeshStandardMaterial,
  PointLight,
  Vector3,
} from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'

import type {
  FrameContext,
  HologramObject,
  HologramObjectFactory,
  HologramObjectMetadata,
  InteractionInput,
  VisualEnergy,
} from '../HologramObject'

const MODEL_URL = './models/arc_reactor.glb'

// Tint the whole model toward arc-reactor blue rather than leaving it steel
// grey. The pyramid shows emitted light, so this colour IS the hologram's
// colour -- a neutral model reads as a white smudge in the acrylic.
const BODY_GLOW = 0x6fb4ff     // cool blue-white for the housing
const CORE_GLOW = 0x8ff2ff     // bright cyan for the glowing core

const METADATA: HologramObjectMetadata = {
  id: 'arcreactor',
  name: 'Arc Reactor',
  description: 'Downloaded glTF arc reactor model, relit for pyramid holography.',
  radius: 2.6,
}

class ArcReactor implements HologramObject {
  readonly metadata = METADATA

  private root = new Group()
  private spinner = new Group()
  private coreLight?: PointLight

  private targetScale = 1
  private currentScale = 1
  private targetPos = new Vector3()
  private energy = 0
  private paused = false
  private spin = 0
  private loaded = false

  createScene(): Group {
    this.root.name = 'ArcReactor'
    this.root.add(this.spinner)

    // Lights live inside this object's group. They light only what is in the
    // scene at the time, which is fine because one object is shown at a time.
    const ambient = new AmbientLight(0x5590d0, 0.7)
    const key = new DirectionalLight(0xcfe6ff, 1.5)
    key.position.set(3, 5, 4)
    const rim = new DirectionalLight(0x3b8fe0, 1.4)
    rim.position.set(-4, -2, -3)
    this.coreLight = new PointLight(0x66d9ff, 3.0, 12)
    this.root.add(ambient, key, rim, this.coreLight)

    this.load()
    return this.root
  }

  private load(): void {
    loadSharedModel()
      .then((template) => {
        // Clone per instance. The dev UI runs two Stages (clean object and
        // hologram output), each with its own ArcReactor, and without the
        // shared cache each would download the same 20.8 MB file separately.
        // clone(true) shares geometries and materials, so the clone is cheap.
        const model = template.clone(true)
        this.spinner.add(model)
        this.normalise(model)
        this.loaded = true
      })
      .catch((err) => {
        // A failed model load must not take the renderer down -- the rest of
        // the hologram keeps working and the console says why.
        console.error(
          `[ArcReactor] could not load ${MODEL_URL}.`,
          'Check the file exists in models/ and that the server is serving it.',
          err,
        )
      })
  }

  /**
   * Centre the model on the origin and scale it so its largest dimension
   * matches metadata.radius.
   *
   * Downloaded models arrive in arbitrary units and with arbitrary origins --
   * this one could be 0.01 units or 1000 units across, and pivoted anywhere.
   * Without this the object would be invisible or fill the entire view, and
   * would rotate around a point somewhere off-screen.
   */
  private normalise(model: Group): void {
    // Order matters. A node's matrix composes as T * R * S, so `position` is
    // applied in the PARENT frame, after rotation. Measuring the bounding box
    // first and then setting a rotation leaves the centring offset pointing
    // the wrong way, and the model drifts off the pivot.
    //
    // So: rotate first, flush the world matrices, THEN measure and centre.
    model.rotation.x = -Math.PI / 2
    model.scale.setScalar(1)
    model.position.set(0, 0, 0)
    model.updateMatrixWorld(true)

    const box = new Box3().setFromObject(model)
    const size = new Vector3()
    const centre = new Vector3()
    box.getSize(size)
    box.getCenter(centre)

    const largest = Math.max(size.x, size.y, size.z) || 1
    const scale = (METADATA.radius * 1.7) / largest
    model.scale.setScalar(scale)
    // centre was measured in the parent frame at scale 1, so scaling it here
    // is the correct compensation.
    model.position.copy(centre).multiplyScalar(-scale)
  }

  update(ctx: FrameContext): void {
    const rate = this.paused ? 0 : 1

    // Continuous spin. The reactor is rotationally symmetric, so its own
    // rotation is nearly invisible in the pyramid -- what makes motion
    // readable is translation. The spin is kept slow and constant.
    this.spin += ctx.dt * 0.55 * rate * (1 + this.energy * 1.5)
    this.spinner.rotation.z = this.spin

    if (this.coreLight) {
      this.coreLight.intensity = 3.0 + Math.sin(ctx.elapsed * 2.4) * 0.6
        + this.energy * 4
    }

    this.currentScale += (this.targetScale - this.currentScale)
      * Math.min(1, ctx.dt * 12)
    this.root.scale.setScalar(this.currentScale)

    // Ease toward the target position so hand jitter does not shake the model.
    this.root.position.lerp(this.targetPos, Math.min(1, ctx.dt * 14))
  }

  handleInteraction(input: InteractionInput): void {
    this.paused = input.interaction === 'paused'
    if (this.paused) return

    if (input.scaleDelta) {
      this.targetScale = clamp(
        this.targetScale * Math.exp(input.scaleDelta), 0.3, 3.5)
    }

    const [px, py, pz] = input.positionDelta
    if (px || py || pz) {
      this.targetPos.x = clamp(this.targetPos.x + px, -2.2, 2.2)
      this.targetPos.y = clamp(this.targetPos.y + py, -2.2, 2.2)
      this.targetPos.z = clamp(this.targetPos.z + pz, -2.2, 2.2)
    }
  }

  handleEnergy(e: VisualEnergy): void {
    this.energy = clamp(e.energy, 0, 1)
  }

  get isLoaded(): boolean {
    return this.loaded
  }

  dispose(): void {
    // Geometries and materials belong to the shared cached template and are
    // intentionally not disposed here -- another Stage may still be using
    // them, and the cache is meant to outlive individual instances.
    this.spinner.clear()
    this.root.clear()
  }
}

/**
 * Load the GLB once for the whole application.
 *
 * The dev UI runs two Stage instances, and each would otherwise fetch the
 * same 20.8 MB file. Switching objects back and forth would refetch again.
 * The cached template is relit once and cloned per instance; clones share
 * geometries and materials, so they are nearly free.
 *
 * Cached resources are deliberately never disposed -- they outlive any single
 * object instance by design, and disposing them from one instance would blank
 * the model in the other.
 */
let sharedModel: Promise<Group> | null = null

function loadSharedModel(): Promise<Group> {
  if (sharedModel) return sharedModel
  sharedModel = new Promise<Group>((resolve, reject) => {
    new GLTFLoader().load(
      MODEL_URL,
      (gltf) => {
        relightModel(gltf.scene)
        resolve(gltf.scene)
      },
      undefined,
      (err) => {
        sharedModel = null      // let a later attempt retry
        reject(err)
      },
    )
  })
  return sharedModel
}

/** Lift every material so it survives an unlit pyramid. Applied once. */
function relightModel(model: Group): void {
  model.traverse((child) => {
    const mesh = child as Mesh
    if (!mesh.isMesh) return
    const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material]
    for (const m of mats) {
      const mat = m as MeshStandardMaterial
      if (!mat) continue

      const wasEmissive = mat.emissive && mat.emissive.getHex() !== 0x000000
      if (!mat.emissive) mat.emissive = new Color(0x000000)

      if (wasEmissive) {
        // The already-emissive material is the glowing core. Drive it to
        // full cyan so it is unmistakably the brightest thing in the model.
        mat.emissive.set(CORE_GLOW)
        mat.emissiveIntensity = 2.4
      } else {
        // Self-illuminate through the BASE COLOUR TEXTURE, not the base
        // colour factor.
        //
        // 34 of this model's 38 materials have a white baseColorFactor and
        // carry all their detail in a texture. Deriving emissive from the
        // factor therefore produced flat white on almost every surface and
        // erased all 29 textures -- the reactor rendered as a white blob.
        // Using the map as the emissive map keeps every panel line and
        // shadow while still making the surface self-luminous.
        if (mat.map) mat.emissiveMap = mat.map
        mat.emissive.set(BODY_GLOW)
        mat.emissiveIntensity = 0.85
      }
      // Fully rough metal goes almost black without an environment map, and
      // there is no envmap here. Backing metalness off restores the form.
      if (typeof mat.metalness === 'number') mat.metalness = Math.min(mat.metalness, 0.45)
      if (typeof mat.roughness === 'number') mat.roughness = Math.min(mat.roughness, 0.65)
      mat.needsUpdate = true
    }
  })
}

function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v
}

export const arcReactorFactory: HologramObjectFactory = {
  metadata: METADATA,
  create: () => new ArcReactor(),
}
