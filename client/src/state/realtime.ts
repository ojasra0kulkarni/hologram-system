/**
 * Real-time state, deliberately outside any UI framework.
 *
 * The brief's rule: "Do not make the UI framework responsible for the 60 FPS
 * control loop" and "separate real-time state from UI state". This module is
 * how that separation is enforced.
 *
 * Two tiers:
 *
 *   hot   -- mutated on every incoming packet, read by the render loop.
 *            Plain mutable fields on one object, no events, no allocation.
 *   ui    -- sampled from `hot` at a low rate (default 6 Hz) and pushed to
 *            subscribers. Only this tier touches the DOM.
 *
 * A DOM write per landmark packet would be ~60 layout invalidations per
 * second for text nobody can read that fast. Sampling instead means the
 * control path never blocks on layout.
 */

import type { HandDebug, ObjectControl } from '../net/protocol'

export interface HotState {
  // Latest control input. Overwritten, never queued.
  interaction: string
  gesture: string
  hands: number
  pinch: number
  confidence: number
  frameId: number
  controlTs: number

  // Accumulated deltas awaiting the next render. The render loop drains
  // these, so several packets arriving inside one frame combine rather than
  // fighting each other.
  pendingRotation: [number, number, number]
  pendingScale: number
  pendingPosition: [number, number, number]
  hasPending: boolean

  // Latest landmark debug frame, dev UI only.
  handDebug: HandDebug | null

  // Audio-reactive envelope (Phase 19).
  energy: number
  amplitude: number
  speaking: boolean

  // Connection telemetry.
  connection: string
  rtt: number
  packets: number
  droppedStale: number
  sinceLastMessage: number

  // Render telemetry.
  fps: number
  frameMs: number
  objectId: string
}

export const hot: HotState = {
  interaction: 'idle',
  gesture: 'none',
  hands: 0,
  pinch: 1,
  confidence: 0,
  frameId: 0,
  controlTs: 0,
  pendingRotation: [0, 0, 0],
  pendingScale: 0,
  pendingPosition: [0, 0, 0],
  hasPending: false,
  handDebug: null,
  energy: 0,
  amplitude: 0,
  speaking: false,
  connection: 'closed',
  rtt: 0,
  packets: 0,
  droppedStale: 0,
  sinceLastMessage: Infinity,
  fps: 0,
  frameMs: 0,
  objectId: 'atom',
}

/** Fold an incoming control message into the hot state. */
export function applyControl(c: ObjectControl): void {
  hot.interaction = c.interaction
  hot.gesture = c.gesture
  hot.hands = c.hands
  hot.pinch = c.pinch
  hot.confidence = c.confidence
  hot.frameId = c.frameId
  hot.controlTs = c.timestamp

  // Accumulate rather than replace: two packets inside one animation frame
  // both represent real hand movement and both should count.
  hot.pendingRotation[0] += c.rotationDelta[0]
  hot.pendingRotation[1] += c.rotationDelta[1]
  hot.pendingRotation[2] += c.rotationDelta[2]
  hot.pendingScale += c.scaleDelta
  hot.pendingPosition[0] += c.positionDelta[0]
  hot.pendingPosition[1] += c.positionDelta[1]
  hot.pendingPosition[2] += c.positionDelta[2]
  hot.hasPending = true
}

/** Zero the accumulators. Called by the render loop after applying them. */
export function clearPending(): void {
  hot.pendingRotation[0] = 0
  hot.pendingRotation[1] = 0
  hot.pendingRotation[2] = 0
  hot.pendingScale = 0
  hot.pendingPosition[0] = 0
  hot.pendingPosition[1] = 0
  hot.pendingPosition[2] = 0
  hot.hasPending = false
}

// --- UI tier ----------------------------------------------------------------

type UiSubscriber = (state: Readonly<HotState>) => void

const subscribers = new Set<UiSubscriber>()
let uiTimer: number | null = null

export function subscribeUi(fn: UiSubscriber, hz = 6): () => void {
  subscribers.add(fn)
  if (uiTimer === null) {
    uiTimer = window.setInterval(() => {
      for (const s of subscribers) s(hot)
    }, 1000 / hz)
  }
  return () => {
    subscribers.delete(fn)
    if (subscribers.size === 0 && uiTimer !== null) {
      clearInterval(uiTimer)
      uiTimer = null
    }
  }
}

/** Rolling FPS, updated by the render loop. Cheap exponential average. */
export function noteFrame(frameMs: number): void {
  hot.frameMs = hot.frameMs === 0 ? frameMs : hot.frameMs * 0.9 + frameMs * 0.1
  hot.fps = hot.frameMs > 0 ? 1000 / hot.frameMs : 0
}
