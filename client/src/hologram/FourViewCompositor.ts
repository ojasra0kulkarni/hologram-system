/**
 * Four-view hologram compositor.
 *
 * Renders the same scene from four virtual cameras 90 degrees apart, then
 * arranges those four images around the screen centre in the layout the
 * physical pyramid needs.
 *
 * Implementation choice -- render targets plus textured quads, rather than
 * four scissored viewport passes:
 *
 *   A scissor pass can place a view, but it cannot rotate or mirror it. The
 *   brief requires per-view rotate 0/90/180/270 and independent mirror X/Y,
 *   because the reflection parity through the acrylic is not knowable in
 *   advance. Rotating via camera roll would work; mirroring via a negative
 *   scale flips triangle winding and silently breaks backface culling.
 *   Compositing textures sidesteps both problems: the transform is applied to
 *   a quad after the scene is already rasterised, so it cannot affect scene
 *   rendering at all.
 *
 * Cost is four scene passes plus one composite pass. On the phone the scene
 * is a handful of additive primitives, so this holds 60 fps comfortably.
 */

import {
  AdditiveBlending,
  LinearFilter,
  Mesh,
  MeshBasicMaterial,
  OrthographicCamera,
  PerspectiveCamera,
  PlaneGeometry,
  RGBAFormat,
  Scene,
  Vector3,
  WebGLRenderTarget,
  type WebGLRenderer,
} from 'three'

import { VIEW_NAMES, type PyramidCalibration, type ViewName } from './calibration'

/** Direction each camera sits in, and which screen edge its view maps to. */
const VIEW_LAYOUT: Record<ViewName, { azimuth: number; dir: [number, number] }> = {
  // azimuth: camera position around Y. dir: unit vector toward the screen edge.
  front: { azimuth: 0, dir: [0, -1] },
  right: { azimuth: Math.PI / 2, dir: [1, 0] },
  back: { azimuth: Math.PI, dir: [0, 1] },
  left: { azimuth: -Math.PI / 2, dir: [-1, 0] },
}

interface ViewSlot {
  name: ViewName
  camera: PerspectiveCamera
  target: WebGLRenderTarget
  quad: Mesh
  material: MeshBasicMaterial
}

export interface CompositorOptions {
  /** Edge length of each render target, in pixels. */
  resolution?: number
  /** Camera elevation above the object, in world units. */
  elevation?: number
  /** Camera distance from the object. */
  distance?: number
  fov?: number
}

export class FourViewCompositor {
  private renderer: WebGLRenderer
  private slots: ViewSlot[] = []
  private compositeScene = new Scene()
  private compositeCamera = new OrthographicCamera(-1, 1, 1, -1, -10, 10)
  private geometry = new PlaneGeometry(1, 1)
  private width = 1
  private height = 1
  private resolution: number
  private elevationDeg: number
  private distance: number
  private target = new Vector3(0, 0, 0)

  constructor(renderer: WebGLRenderer, opts: CompositorOptions = {}) {
    this.renderer = renderer
    this.resolution = opts.resolution ?? 512
    this.elevationDeg = opts.elevation ?? 12
    this.distance = opts.distance ?? 6.5

    for (const name of VIEW_NAMES) {
      const camera = new PerspectiveCamera(opts.fov ?? 42, 1, 0.1, 100)
      const target = new WebGLRenderTarget(this.resolution, this.resolution, {
        format: RGBAFormat,
        minFilter: LinearFilter,
        magFilter: LinearFilter,
        depthBuffer: true,
        stencilBuffer: false,
      })
      const material = new MeshBasicMaterial({
        map: target.texture,
        // Additive, not opaque.
        //
        // Four square views placed around the centre necessarily overlap at
        // their corners unless they are pushed a full view-width apart, which
        // would waste most of the screen. With opaque quads the last one drawn
        // paints its black corners over its neighbour's content -- visible as
        // a rectangular bite taken out of the adjacent view.
        //
        // Additive blending makes that impossible: the scene renders emissive
        // marks on black, and black adds nothing. Overlapping corners
        // contribute zero, so the views can sit edge-to-edge at the centre
        // exactly as the pyramid needs.
        transparent: true,
        blending: AdditiveBlending,
        depthTest: false,
        depthWrite: false,
      })
      const quad = new Mesh(this.geometry, material)
      quad.frustumCulled = false
      this.compositeScene.add(quad)
      this.slots.push({ name, camera, target, quad, material })
    }
    this.positionCameras()
  }

  /** Frame the cameras for an object of the given radius. */
  setObjectRadius(radius: number): void {
    // Fit the sphere of `radius` into the vertical FOV, with margin so the
    // glow does not clip at the frame edge.
    const slot = this.slots[0]
    const fov = (slot.camera.fov * Math.PI) / 180
    this.distance = (radius * 1.35) / Math.tan(fov / 2)
    this.positionCameras()
  }

  /** Virtual camera elevation, in degrees above the object's horizon. */
  setElevationDegrees(deg: number): void {
    this.elevationDeg = deg
    this.positionCameras()
  }

  private positionCameras(): void {
    const el = (this.elevationDeg * Math.PI) / 180
    // Keep the object the same size on screen as elevation changes: move the
    // camera along a sphere of constant distance rather than straight up.
    const horiz = Math.cos(el) * this.distance
    const vert = Math.sin(el) * this.distance
    for (const slot of this.slots) {
      const { azimuth } = VIEW_LAYOUT[slot.name]
      slot.camera.position.set(
        Math.sin(azimuth) * horiz,
        vert,
        Math.cos(azimuth) * horiz,
      )
      slot.camera.lookAt(this.target)
      slot.camera.updateProjectionMatrix()
    }
  }

  setSize(width: number, height: number): void {
    this.width = Math.max(1, width)
    this.height = Math.max(1, height)
    this.compositeCamera.left = -this.width / 2
    this.compositeCamera.right = this.width / 2
    this.compositeCamera.top = this.height / 2
    this.compositeCamera.bottom = -this.height / 2
    this.compositeCamera.updateProjectionMatrix()
  }

  /**
   * Apply calibration to the composited quads.
   *
   * View size is derived from the screen so a square view always fits: with
   * four views arranged around the centre, each may occupy at most half the
   * smaller screen dimension.
   */
  applyCalibration(cal: PyramidCalibration): void {
    if (cal.pyramid.cameraElevationDeg !== this.elevationDeg) {
      this.setElevationDegrees(cal.pyramid.cameraElevationDeg)
    }
    const base = Math.min(this.width, this.height) / 2
    const globalRot = (cal.pyramid.rotation * Math.PI) / 180

    for (const slot of this.slots) {
      const view = cal.views[slot.name]
      slot.quad.visible = view.enabled
      if (!view.enabled) continue

      const size = base * cal.pyramid.scale * view.scale
      const dist = size / 2 + cal.pyramid.gap

      const [dx, dy] = VIEW_LAYOUT[slot.name].dir
      // Rotate the placement direction by the global rotation so turning the
      // whole arrangement moves the views together rather than spinning each
      // in place.
      const cos = Math.cos(globalRot)
      const sin = Math.sin(globalRot)
      const px = (dx * cos - dy * sin) * dist
      const py = (dx * sin + dy * cos) * dist

      slot.quad.position.set(
        px + cal.pyramid.offsetX + view.offsetX,
        py + cal.pyramid.offsetY + view.offsetY,
        0,
      )
      slot.quad.scale.set(size, size, 1)
      slot.quad.rotation.z = globalRot + (view.rotation * Math.PI) / 180

      // Mirroring is done on the texture, not the quad, so it cannot affect
      // winding order or interact with the rotation above.
      const tex = slot.material.map
      if (tex) {
        tex.repeat.set(view.mirrorX ? -1 : 1, view.mirrorY ? -1 : 1)
        tex.offset.set(view.mirrorX ? 1 : 0, view.mirrorY ? 1 : 0)
        tex.needsUpdate = true
      }
    }
  }

  /** Render `scene` from all four cameras, then composite to the canvas. */
  render(scene: Scene): void {
    const previousTarget = this.renderer.getRenderTarget()
    for (const slot of this.slots) {
      if (!slot.quad.visible) continue
      this.renderer.setRenderTarget(slot.target)
      this.renderer.clear()
      this.renderer.render(scene, slot.camera)
    }
    this.renderer.setRenderTarget(previousTarget)
    this.renderer.clear()
    this.renderer.render(this.compositeScene, this.compositeCamera)
  }

  /** Render a single view full-screen. Used by the dev UI's clean object panel. */
  renderSingle(scene: Scene, view: ViewName = 'front'): void {
    const slot = this.slots.find((s) => s.name === view) ?? this.slots[0]
    const aspect = this.width / this.height
    if (slot.camera.aspect !== aspect) {
      slot.camera.aspect = aspect
      slot.camera.updateProjectionMatrix()
    }
    this.renderer.setRenderTarget(null)
    this.renderer.clear()
    this.renderer.render(scene, slot.camera)
    // Restore the square aspect the render targets need.
    slot.camera.aspect = 1
    slot.camera.updateProjectionMatrix()
  }

  /** Change render-target resolution at runtime (quality setting). */
  setResolution(resolution: number): void {
    if (resolution === this.resolution) return
    this.resolution = resolution
    for (const slot of this.slots) {
      slot.target.setSize(resolution, resolution)
    }
  }

  getCamera(view: ViewName): PerspectiveCamera {
    return (this.slots.find((s) => s.name === view) ?? this.slots[0]).camera
  }

  dispose(): void {
    for (const slot of this.slots) {
      slot.target.dispose()
      slot.material.dispose()
    }
    this.geometry.dispose()
    this.slots = []
    this.compositeScene.clear()
  }
}
