/**
 * Wire protocol types. Must stay in step with
 * pc/hologram_pc/networking/protocol.py -- that file is the source of truth.
 *
 * Keys are short because this runs at 60 Hz. Every field is optional on the
 * wire except the type tag: the PC omits zero-valued fields entirely and the
 * decoder below fills the defaults back in.
 */

export const PROTOCOL_VERSION = 1

export interface WireObjectControl {
  t: 'oc'
  ts: number
  id: number
  ia: string
  g: string
  n: number
  r?: [number, number, number]
  s?: number
  p?: [number, number, number]
  c?: number
  pn?: number
  tg?: string
}

export interface WireHandDebug {
  t: 'hd'
  ts: number
  id: number
  w: number
  h: number
  hands: Array<{ h: string; sc: number; lm: number[]; wl?: number[] }>
}

export interface WireJarvisVisual {
  t: 'jv'
  ts: number
  a: number
  e: number
  sp: boolean
  b: number[]
}

export interface WireHello {
  t: 'hello'
  v: number
  ts: number
  object: string
  objects: Array<{ id: string; name: string }>
  staleMs: number
  sendHz: number
}

export interface WirePong {
  t: 'pong'
  ts: number
  cts: number
}

export interface WireStats {
  t: 'stats'
  ts: number
  [key: string]: unknown
}

export interface WireObjectSwitch {
  t: 'object'
  ts: number
  object: string
}

export type WireMessage =
  | WireObjectControl
  | WireHandDebug
  | WireJarvisVisual
  | WireHello
  | WirePong
  | WireStats
  | WireObjectSwitch

/** Decoded control message with defaults restored. */
export interface ObjectControl {
  timestamp: number
  frameId: number
  interaction: string
  gesture: string
  hands: number
  rotationDelta: [number, number, number]
  scaleDelta: number
  positionDelta: [number, number, number]
  confidence: number
  pinch: number
  target?: string
}

const ZERO3: [number, number, number] = [0, 0, 0]

export function decodeObjectControl(m: WireObjectControl): ObjectControl {
  return {
    timestamp: m.ts,
    frameId: m.id,
    interaction: m.ia,
    gesture: m.g,
    hands: m.n,
    rotationDelta: m.r ?? ZERO3,
    scaleDelta: m.s ?? 0,
    positionDelta: m.p ?? ZERO3,
    confidence: m.c ?? 0,
    pinch: m.pn ?? 1,
    target: m.tg,
  }
}

/** One decoded hand: 21 landmarks as flat [x,y,z, x,y,z, ...]. */
export interface DebugHand {
  handedness: string
  score: number
  landmarks: number[]
}

export interface HandDebug {
  timestamp: number
  frameId: number
  width: number
  height: number
  hands: DebugHand[]
}

export function decodeHandDebug(m: WireHandDebug): HandDebug {
  return {
    timestamp: m.ts,
    frameId: m.id,
    width: m.w,
    height: m.h,
    hands: m.hands.map((h) => ({
      handedness: h.h,
      score: h.sc,
      landmarks: h.lm,
    })),
  }
}

/** MediaPipe 21-point topology, duplicated here so the client can draw the
 *  skeleton without the PC sending edge lists every frame. */
export const HAND_CONNECTIONS: ReadonlyArray<readonly [number, number]> = [
  [0, 1], [1, 2], [2, 3], [3, 4],
  [0, 5], [5, 6], [6, 7], [7, 8],
  [5, 9], [9, 10], [10, 11], [11, 12],
  [9, 13], [13, 14], [14, 15], [15, 16],
  [13, 17], [17, 18], [18, 19], [19, 20],
  [0, 17],
]
