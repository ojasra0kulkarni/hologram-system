/**
 * Physical alignment test pattern.
 *
 * Rendered *inside the scene*, so it goes through the same four virtual
 * cameras and the same compositor as the object does. That is the whole
 * point: a pattern drawn as a 2D overlay on the final canvas would prove the
 * canvas is aligned but say nothing about whether the view mapping is right.
 * Passing it through the real pipeline means if the pattern lines up on the
 * acrylic, the object will too.
 *
 * Contains everything the brief asks for: a large cross, FRONT/RIGHT/BACK/LEFT
 * labels, a centre point, a grid, and numbered corners.
 */

import {
  BufferGeometry,
  CanvasTexture,
  Float32BufferAttribute,
  Group,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  MeshBasicMaterial,
  PlaneGeometry,
  SphereGeometry,
  Sprite,
  SpriteMaterial,
} from 'three'

const GRID_COLOR = 0x1e6f8f
const CROSS_COLOR = 0x39d0ff
const EXTENT = 2.4

export class TestPattern {
  readonly root = new Group()
  private disposables: Array<{ dispose(): void }> = []
  private spin = 0
  private marker?: Mesh

  constructor() {
    this.root.name = 'CalibrationTestPattern'
    this.buildGrid()
    this.buildCross()
    this.buildCentre()
    this.buildLabels()
    this.buildCorners()
  }

  private track<T extends { dispose(): void }>(x: T): T {
    this.disposables.push(x)
    return x
  }

  private buildGrid(): void {
    const pts: number[] = []
    const step = EXTENT / 4
    for (let i = -4; i <= 4; i++) {
      const v = i * step
      pts.push(-EXTENT, 0, v, EXTENT, 0, v)
      pts.push(v, 0, -EXTENT, v, 0, EXTENT)
    }
    const geo = this.track(new BufferGeometry())
    geo.setAttribute('position', new Float32BufferAttribute(pts, 3))
    const mat = this.track(new LineBasicMaterial({
      color: GRID_COLOR, transparent: true, opacity: 0.5,
    }))
    const grid = new LineSegments(geo, mat)
    grid.name = 'Grid'
    this.root.add(grid)
  }

  private buildCross(): void {
    const pts = [
      -EXTENT, 0, 0, EXTENT, 0, 0,
      0, 0, -EXTENT, 0, 0, EXTENT,
      0, -EXTENT * 0.6, 0, 0, EXTENT * 0.9, 0,
    ]
    const geo = this.track(new BufferGeometry())
    geo.setAttribute('position', new Float32BufferAttribute(pts, 3))
    const mat = this.track(new LineBasicMaterial({ color: CROSS_COLOR }))
    const cross = new LineSegments(geo, mat)
    cross.name = 'Cross'
    this.root.add(cross)
  }

  private buildCentre(): void {
    const geo = this.track(new SphereGeometry(0.08, 16, 16))
    const mat = this.track(new MeshBasicMaterial({ color: 0xffffff }))
    const dot = new Mesh(geo, mat)
    dot.name = 'CentrePoint'
    this.root.add(dot)

    // A slowly spinning marker: if the four views are consistent it sweeps
    // around all four faces in step. Inconsistent rotation shows up
    // immediately as the marker jumping between faces.
    const mGeo = this.track(new SphereGeometry(0.1, 12, 12))
    const mMat = this.track(new MeshBasicMaterial({ color: 0xffc451 }))
    this.marker = new Mesh(mGeo, mMat)
    this.marker.name = 'RotationMarker'
    this.root.add(this.marker)
  }

  private label(text: string, color: string): Sprite {
    // Canvas-drawn sprite: no font files to load, so the calibration pattern
    // works with no network access at all.
    const canvas = document.createElement('canvas')
    canvas.width = 256
    canvas.height = 128
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = 'rgba(0,0,0,0)'
    ctx.fillRect(0, 0, 256, 128)
    ctx.font = 'bold 56px system-ui, -apple-system, sans-serif'
    ctx.fillStyle = color
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillText(text, 128, 64)
    const tex = this.track(new CanvasTexture(canvas))
    const mat = this.track(new SpriteMaterial({ map: tex, transparent: true }))
    const sprite = new Sprite(mat)
    sprite.scale.set(1.1, 0.55, 1)
    return sprite
  }

  private buildLabels(): void {
    // Each label sits on the side of the scene that the correspondingly named
    // camera looks from, so the FRONT camera sees the word FRONT.
    const specs: Array<[string, string, [number, number, number]]> = [
      ['FRONT', '#5ce1ff', [0, 0.35, EXTENT * 0.82]],
      ['RIGHT', '#7dff9b', [EXTENT * 0.82, 0.35, 0]],
      ['BACK', '#ffa1f0', [0, 0.35, -EXTENT * 0.82]],
      ['LEFT', '#ffd166', [-EXTENT * 0.82, 0.35, 0]],
    ]
    for (const [text, color, pos] of specs) {
      const sprite = this.label(text, color)
      sprite.position.set(pos[0], pos[1], pos[2])
      sprite.name = `Label_${text}`
      this.root.add(sprite)
    }
  }

  private buildCorners(): void {
    const corners: Array<[number, number]> = [[-1, -1], [1, -1], [1, 1], [-1, 1]]
    corners.forEach(([sx, sz], i) => {
      const sprite = this.label(String(i + 1), '#ffffff')
      sprite.scale.set(0.5, 0.5, 1)
      sprite.position.set(sx * EXTENT * 0.92, 0.12, sz * EXTENT * 0.92)
      sprite.name = `Corner${i + 1}`
      this.root.add(sprite)

      const geo = this.track(new PlaneGeometry(0.28, 0.28))
      const mat = this.track(new MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.35 }))
      const pad = new Mesh(geo, mat)
      pad.rotation.x = -Math.PI / 2
      pad.position.set(sx * EXTENT * 0.92, 0, sz * EXTENT * 0.92)
      this.root.add(pad)
    })
  }

  update(dt: number): void {
    this.spin += dt * 0.6
    if (this.marker) {
      this.marker.position.set(
        Math.cos(this.spin) * EXTENT * 0.55,
        0.5,
        Math.sin(this.spin) * EXTENT * 0.55,
      )
    }
  }

  dispose(): void {
    for (const d of this.disposables) d.dispose()
    this.disposables = []
    this.root.clear()
  }
}
