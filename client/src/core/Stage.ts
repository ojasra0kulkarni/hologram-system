/**
 * The render stage: owns the WebGL renderer, the scene, the active object,
 * and the requestAnimationFrame loop.
 *
 * Rules enforced here:
 *  - one rAF loop, never setTimeout/setInterval for rendering
 *  - no allocation inside the loop (the InteractionInput object is reused)
 *  - the object is told about interaction only when something arrived
 *  - dt is clamped, so returning from a backgrounded tab does not fling the
 *    object across a whole second of accumulated animation
 */

import { Scene, WebGLRenderer } from 'three'

import { FourViewCompositor } from '../hologram/FourViewCompositor'
import type { PyramidCalibration } from '../hologram/calibration'
import type { ViewName } from '../hologram/calibration'
import { createObject } from '../objects/registry'
import type { HologramObject, InteractionInput } from '../objects/HologramObject'
import { clearPending, hot, noteFrame } from '../state/realtime'
import { TestPattern } from '../hologram/testPattern'

export type StageMode = 'four-view' | 'single'

export class WebGLUnavailableError extends Error {}

export class Stage {
  readonly renderer: WebGLRenderer
  readonly scene = new Scene()
  readonly compositor: FourViewCompositor

  private object: HologramObject | null = null
  private objectId = ''
  private raf = 0
  private lastTime = 0
  private elapsed = 0
  private running = false
  private calibration: PyramidCalibration | null = null
  private testPattern: TestPattern | null = null
  private showTestPattern = false

  mode: StageMode = 'four-view'
  singleView: ViewName = 'front'
  performanceMode = false

  // Reused every frame: allocating this inside the loop would create ~60
  // short-lived objects per second and hand the GC work during animation.
  private readonly input: InteractionInput = {
    rotationDelta: [0, 0, 0],
    scaleDelta: 0,
    positionDelta: [0, 0, 0],
    interaction: 'idle',
    gesture: 'none',
    pinch: 1,
    hands: 0,
    confidence: 0,
  }

  constructor(canvas: HTMLCanvasElement, opts: { resolution?: number } = {}) {
    let renderer: WebGLRenderer
    try {
      renderer = new WebGLRenderer({
        canvas,
        antialias: true,
        alpha: false,
        powerPreference: 'high-performance',
        // The pyramid shows reflected light on black; preserving the buffer
        // is unnecessary and costs memory bandwidth on mobile GPUs.
        preserveDrawingBuffer: false,
      })
    } catch (err) {
      throw new WebGLUnavailableError(
        `WebGL is unavailable in this browser: ${String(err)}`,
      )
    }
    if (!renderer.getContext()) {
      throw new WebGLUnavailableError('WebGL context could not be created.')
    }

    this.renderer = renderer
    // Cap DPR at 2. iPhone reports 3, which would mean 9x the fragments for
    // no visible gain through acrylic.
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    this.renderer.setClearColor(0x000000, 1)
    this.renderer.autoClear = false

    this.compositor = new FourViewCompositor(this.renderer, {
      resolution: opts.resolution ?? 512,
    })

    // Context loss is real on mobile Safari when the tab is backgrounded.
    canvas.addEventListener('webglcontextlost', (e) => {
      e.preventDefault()
      this.stop()
      console.warn('[stage] WebGL context lost')
    })
    canvas.addEventListener('webglcontextrestored', () => {
      console.warn('[stage] WebGL context restored')
      this.start()
    })
  }

  setObject(id: string): void {
    if (id === this.objectId) return
    this.object?.dispose()
    if (this.object) this.scene.clear()
    this.object = createObject(id)
    this.objectId = id
    hot.objectId = id
    this.scene.add(this.object.createScene())
    this.compositor.setObjectRadius(this.object.metadata.radius)
    if (this.testPattern) this.scene.add(this.testPattern.root)
  }

  getObjectId(): string {
    return this.objectId
  }

  setCalibration(cal: PyramidCalibration): void {
    this.calibration = cal
    this.compositor.applyCalibration(cal)
    this.renderer.setClearColor(cal.pyramid.background, 1)
  }

  setTestPattern(enabled: boolean): void {
    this.showTestPattern = enabled
    if (enabled && !this.testPattern) {
      this.testPattern = new TestPattern()
      this.scene.add(this.testPattern.root)
    }
    if (this.testPattern) this.testPattern.root.visible = enabled
    if (this.object) {
      // Hide the object during calibration so only the alignment marks show.
      this.scene.children.forEach((c) => {
        if (c !== this.testPattern?.root) c.visible = !enabled
      })
    }
  }

  setSize(width: number, height: number): void {
    this.renderer.setSize(width, height, false)
    this.compositor.setSize(width, height)
    if (this.calibration) this.compositor.applyCalibration(this.calibration)
  }

  setPerformanceMode(on: boolean): void {
    this.performanceMode = on
    // Halving render-target resolution quarters the fragment work for the
    // four scene passes, which is where the phone's time actually goes.
    this.compositor.setResolution(on ? 384 : 512)
    this.renderer.setPixelRatio(on ? 1 : Math.min(window.devicePixelRatio || 1, 2))
  }

  start(): void {
    if (this.running) return
    this.running = true
    this.lastTime = performance.now()
    const loop = (now: number) => {
      if (!this.running) return
      this.raf = requestAnimationFrame(loop)
      this.frame(now)
    }
    this.raf = requestAnimationFrame(loop)
  }

  stop(): void {
    this.running = false
    if (this.raf) cancelAnimationFrame(this.raf)
    this.raf = 0
  }

  private frame(now: number): void {
    // Clamp: a backgrounded tab can hand us a dt of many seconds.
    const dt = Math.min(0.1, (now - this.lastTime) / 1000)
    this.lastTime = now
    this.elapsed += dt

    if (this.object) {
      if (hot.hasPending) {
        const i = this.input
        i.rotationDelta[0] = hot.pendingRotation[0]
        i.rotationDelta[1] = hot.pendingRotation[1]
        i.rotationDelta[2] = hot.pendingRotation[2]
        i.scaleDelta = hot.pendingScale
        i.positionDelta[0] = hot.pendingPosition[0]
        i.positionDelta[1] = hot.pendingPosition[1]
        i.positionDelta[2] = hot.pendingPosition[2]
        i.interaction = hot.interaction
        i.gesture = hot.gesture
        i.pinch = hot.pinch
        i.hands = hot.hands
        i.confidence = hot.confidence
        this.object.handleInteraction(i)
        clearPending()
      }

      if (hot.energy > 0 || hot.speaking) {
        this.object.handleEnergy?.({
          amplitude: hot.amplitude,
          energy: hot.energy,
          speaking: hot.speaking,
          bands: [],
        })
      }

      this.object.update({ dt, elapsed: this.elapsed })
    }

    if (this.testPattern && this.showTestPattern) {
      this.testPattern.update(dt)
    }

    if (this.mode === 'four-view') {
      this.compositor.render(this.scene)
    } else {
      this.compositor.renderSingle(this.scene, this.singleView)
    }

    noteFrame(performance.now() - now)
  }

  dispose(): void {
    this.stop()
    this.object?.dispose()
    this.testPattern?.dispose()
    this.compositor.dispose()
    this.renderer.dispose()
  }
}
