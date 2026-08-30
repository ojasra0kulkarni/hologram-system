# How to add a new holographic object

Adding an object touches **two files**: the object itself, and one line in the
registry. The renderer, the compositor, the calibration system, the networking
and the UI are all untouched — they discover the object through the registry.

This walks through building a second object, `planet`, from nothing.

---

## The contract

Every object implements `HologramObject`
(`client/src/objects/HologramObject.ts`):

```ts
interface HologramObject {
  readonly metadata: HologramObjectMetadata
  createScene(): Group | Object3D      // build once
  update(ctx: FrameContext): void      // called every frame
  handleInteraction(i: InteractionInput): void  // called when input arrives
  handleEnergy?(e: VisualEnergy): void // optional: Jarvis audio reaction
  dispose(): void                      // release GPU resources
}
```

The one hard rule: **an object may import from `three` and from
`../HologramObject`, and nothing else.** No networking, no UI, no MediaPipe.
Interaction arrives as a plain `InteractionInput`; the object never learns
that a webcam or a phone exists. That is what keeps objects portable when the
transport changes.

---

## Step 1 — create the folder

```
client/src/objects/planet/
    Planet.ts
```

## Step 2 — write the object

`client/src/objects/planet/Planet.ts`:

```ts
import {
  AdditiveBlending, BackSide, Group, Mesh, MeshBasicMaterial,
  SphereGeometry, TorusGeometry, Vector3,
} from 'three'

import type {
  FrameContext, HologramObject, HologramObjectFactory,
  HologramObjectMetadata, InteractionInput,
} from '../HologramObject'

const METADATA: HologramObjectMetadata = {
  id: 'planet',
  name: 'Planet',
  description: 'Ringed planet with a glowing atmosphere.',
  radius: 2.4,          // the stage frames the cameras using this
}

class Planet implements HologramObject {
  readonly metadata = METADATA

  private root = new Group()
  private body?: Mesh
  private ring?: Mesh
  private disposables: Array<{ dispose(): void }> = []
  private targetScale = 1
  private currentScale = 1
  private targetPos = new Vector3()
  private paused = false

  private track<T extends { dispose(): void }>(x: T): T {
    this.disposables.push(x)
    return x
  }

  private clamp(v: number, lo: number, hi: number): number {
    return v < lo ? lo : v > hi ? hi : v
  }

  createScene(): Group {
    this.root.name = 'Planet'

    // Bright, additive, on black. The pyramid reflects emitted light, so a
    // conventionally lit model would mostly vanish -- see docs/architecture.md.
    const bodyGeo = this.track(new SphereGeometry(1, 48, 32))
    const bodyMat = this.track(new MeshBasicMaterial({
      color: 0x4aa3ff, wireframe: true, transparent: true, opacity: 0.85,
      blending: AdditiveBlending, depthWrite: false,
    }))
    this.body = new Mesh(bodyGeo, bodyMat)
    this.body.name = 'Body'
    this.root.add(this.body)

    const haloGeo = this.track(new SphereGeometry(1.18, 32, 24))
    const haloMat = this.track(new MeshBasicMaterial({
      color: 0x8fd4ff, transparent: true, opacity: 0.18,
      blending: AdditiveBlending, side: BackSide, depthWrite: false,
    }))
    this.root.add(new Mesh(haloGeo, haloMat))

    const ringGeo = this.track(new TorusGeometry(1.8, 0.06, 2, 128))
    const ringMat = this.track(new MeshBasicMaterial({
      color: 0xffd08a, transparent: true, opacity: 0.7,
      blending: AdditiveBlending, depthWrite: false,
    }))
    this.ring = new Mesh(ringGeo, ringMat)
    this.ring.rotation.x = Math.PI / 2.3
    this.ring.name = 'Ring'
    this.root.add(this.ring)

    return this.root
  }

  update(ctx: FrameContext): void {
    const rate = this.paused ? 0 : 1
    // Objects animate themselves: the gesture engine emits no rotation.
    if (this.body) this.body.rotation.y += ctx.dt * 0.25 * rate
    if (this.ring) this.ring.rotation.z += ctx.dt * 0.06 * rate

    // Ease toward the targets so a dropped packet is invisible.
    this.currentScale += (this.targetScale - this.currentScale) *
      Math.min(1, ctx.dt * 12)
    this.root.scale.setScalar(this.currentScale)
    this.root.position.lerp(this.targetPos, Math.min(1, ctx.dt * 14))
  }

  handleInteraction(input: InteractionInput): void {
    this.paused = input.interaction === 'paused'
    if (this.paused) return

    // scaleDelta is in LOG space. exp() makes it exactly reversible.
    if (input.scaleDelta) {
      this.targetScale = Math.min(4, Math.max(0.35,
        this.targetScale * Math.exp(input.scaleDelta)))
    }

    // Grab-and-move. rotationDelta exists in the interface but the engine no
    // longer emits it -- objects spin on their own instead. See below.
    const [px, py, pz] = input.positionDelta
    if (px || py || pz) {
      this.targetPos.set(
        this.clamp(this.targetPos.x + px, -2.2, 2.2),
        this.clamp(this.targetPos.y + py, -2.2, 2.2),
        this.clamp(this.targetPos.z + pz, -2.2, 2.2),
      )
    }
  }

  dispose(): void {
    for (const d of this.disposables) d.dispose()
    this.disposables = []
    this.root.clear()
  }
}

export const planetFactory: HologramObjectFactory = {
  metadata: METADATA,
  create: () => new Planet(),
}
```

## Step 3 — register it

In `client/src/objects/registry.ts`, add the import and the registration:

```ts
import { planetFactory } from './planet/Planet'
// ...
registerObject(planetFactory)
```

## Step 4 — expose it to the PC

In `pc/hologram_pc/server/app.py`, add it to `OBJECT_CATALOG` so the server
will accept a switch request for it:

```python
OBJECT_CATALOG = [
    {"id": "atom", "name": "Atom"},
    {"id": "core", "name": "Holographic Core"},
    {"id": "planet", "name": "Planet"},
]
```

## Step 5 — rebuild and run

```powershell
cd client
npm run build
cd ..
python pc\scripts\serve.py
```

The object now appears in the dev UI dropdown, renders in all four pyramid
views, responds to grab-and-move and to both scale gestures, and is selectable
from the iPhone — with no change to any rendering or networking code.

---

## Things that are easy to get wrong

**Forgetting `dispose()`.** Three.js does not garbage-collect GPU resources.
Every geometry and material you create must be disposed or switching objects
repeatedly leaks VRAM — which matters on a 4 GB laptop GPU and matters more on
a phone. The `track()` helper pattern used by all the built-in objects makes
this hard to get wrong.

**Allocating in `update()`.** It runs 60 times a second, times four views.
Creating a `new Vector3()` per frame hands the GC steady work during
animation. Allocate in `createScene()`, mutate in `update()`.

**Treating `scaleDelta` as linear.** It is a natural log of a ratio. Use
`scale *= Math.exp(delta)`, not `scale += delta`.

**Waiting for `rotationDelta`.** The engine binds pinch-drag to *translation*,
not rotation, so `rotationDelta` is always zero. Animate rotation yourself in
`update()`. The field stays in the interface so an object can opt back in if a
future gesture emits it.

**Loading a model without normalising it.** Downloaded glTF arrives in
arbitrary units with an arbitrary pivot. Measure its bounding box, scale to
`metadata.radius`, and offset by the centre — see `objects/arc-reactor/`.
Rotate *before* measuring: a node's matrix is T·R·S, so setting rotation after
computing the centring offset points the offset the wrong way.

**Dark materials.** Anything that relies on shading, shadows, or subtle
low-luminance detail disappears in the pyramid. Design for emitted light on
black: bright lines, additive blending, high contrast.

**Ignoring `metadata.radius`.** The stage frames the four virtual cameras from
it. Get it wrong and your object is either clipped or a dot in the middle.

**Heavy post-processing.** Bloom or any `EffectComposer` pass costs four times
what it looks like, because the scene is rendered once per pyramid view. The
built-in objects fake glow with additive back-side shells, which is one extra
draw call instead of a full-screen pass.
