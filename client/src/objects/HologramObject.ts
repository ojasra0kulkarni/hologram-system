/**
 * The object plugin contract.
 *
 * A hologram object knows about Three.js and nothing else. It must not import
 * anything from ../net, ../ui, or ../hologram, and it never learns that
 * MediaPipe, a webcam, a WebSocket or an iPhone exist. Interaction reaches it
 * only as a neutral `InteractionInput`.
 *
 * That constraint is what makes new objects cheap to add: an object is a
 * self-contained folder that exports a factory and some metadata, and the
 * renderer never changes. See docs/adding-objects.md.
 */

import type { Group, Object3D } from 'three'

/** Neutral description of what the user is doing, with no transport in it. */
export interface InteractionInput {
  /** radians this frame */
  rotationDelta: [number, number, number]
  /** log-space scale delta; apply as scale *= Math.exp(scaleDelta) */
  scaleDelta: number
  /** normalised units this frame */
  positionDelta: [number, number, number]
  /** 'idle' | 'rotate' | 'scale' | 'translate' | 'select' | 'paused' */
  interaction: string
  /** 'none' | 'open_palm' | 'pinch' | 'fist' | 'point' | 'unknown' */
  gesture: string
  /** 0 = fully pinched, 1 = open. Useful for continuous affordances. */
  pinch: number
  /** number of hands currently tracked */
  hands: number
  confidence: number
  /** id of a sub-part the user is selecting, if any */
  target?: string
}

/** Per-frame timing handed to update(). */
export interface FrameContext {
  /** seconds since the previous frame, already clamped against tab-switch spikes */
  dt: number
  /** seconds since the object was created */
  elapsed: number
}

/**
 * Audio-reactive envelope from the Jarvis integration (Phase 19).
 *
 * Objects may ignore this entirely. It is delivered as a compact envelope
 * rather than audio, so no audio ever crosses the network.
 */
export interface VisualEnergy {
  amplitude: number
  energy: number
  speaking: boolean
  bands: number[]
}

export interface HologramObjectMetadata {
  id: string
  name: string
  description: string
  /** Suggested camera distance; the stage frames the object using this. */
  radius: number
  /** Optional named sub-parts a 'point' gesture could select. */
  selectable?: string[]
}

export interface HologramObject {
  readonly metadata: HologramObjectMetadata

  /** Build and return the root node. Called once, before the first update. */
  createScene(): Group | Object3D

  /** Advance animation. Called every rendered frame. */
  update(ctx: FrameContext): void

  /** Apply user interaction. Called when new input arrives, not every frame. */
  handleInteraction(input: InteractionInput): void

  /** Optional: react to the Jarvis audio envelope. */
  handleEnergy?(energy: VisualEnergy): void

  /** Release GPU resources. Geometries and materials are not GC'd for you. */
  dispose(): void
}

/** A registered object type: metadata plus a way to construct one. */
export interface HologramObjectFactory {
  metadata: HologramObjectMetadata
  create(): HologramObject
}
