/**
 * Pyramid calibration.
 *
 * No physical dimension is hard-coded in the renderer. Everything the acrylic
 * imposes -- how far each view sits from centre, which way it is rotated,
 * whether the reflection needs a mirror -- lives in this object, is editable
 * at runtime, and persists to localStorage.
 *
 * Why per-view mirroring is not optional: a pepper's-ghost pyramid shows the
 * viewer a *reflection*. Depending on which face is being viewed and how the
 * sheet is cut, that reflection may be parity-flipped. Getting it wrong looks
 * almost right, which is worse than looking obviously wrong -- text reads
 * backwards and rotation appears to run the wrong way. So each view carries
 * its own mirror flags rather than a single global setting.
 */

export type ViewName = 'front' | 'right' | 'back' | 'left'

export const VIEW_NAMES: ViewName[] = ['front', 'right', 'back', 'left']

export interface ViewCalibration {
  enabled: boolean
  /** degrees, applied to the composited quad: 0 | 90 | 180 | 270 */
  rotation: number
  mirrorX: boolean
  mirrorY: boolean
  /** multiplier on the view's edge length */
  scale: number
  /** pixel nudge from the computed position */
  offsetX: number
  offsetY: number
}

export interface PyramidCalibration {
  version: number
  pyramid: {
    /** Physical face angle of the acrylic. Recorded for the operator's notes. */
    angleDegrees: number
    /** Elevation of the four virtual cameras above the object, in degrees.
     *  This is the one that actually changes what you see: it decides how far
     *  "down onto" the object each pyramid face looks. Tune it to match how
     *  high above the pyramid you actually view from. */
    cameraElevationDeg: number
    /** Distance from screen centre to the inner edge of each view, in pixels. */
    gap: number
    /** Global multiplier on view size. */
    scale: number
    /** Global rotation of the whole arrangement, degrees. */
    rotation: number
    offsetX: number
    offsetY: number
    /** Background is pure black: any non-black pixel becomes visible light. */
    background: string
  }
  views: Record<ViewName, ViewCalibration>
}

const STORAGE_KEY = 'hologram.calibration.v1'

export function defaultCalibration(): PyramidCalibration {
  return {
    version: 1,
    pyramid: {
      angleDegrees: 45,
      cameraElevationDeg: 12,
      gap: 0,
      scale: 1,
      rotation: 0,
      offsetX: 0,
      offsetY: 0,
      background: '#000000',
    },
    views: {
      // Each view is rotated so its "down" points outward from the screen
      // centre, which is what puts the object upright on each pyramid face
      // when the phone lies flat with the pyramid apex at the centre.
      front: { enabled: true, rotation: 0, mirrorX: false, mirrorY: false, scale: 1, offsetX: 0, offsetY: 0 },
      right: { enabled: true, rotation: 90, mirrorX: false, mirrorY: false, scale: 1, offsetX: 0, offsetY: 0 },
      back: { enabled: true, rotation: 180, mirrorX: false, mirrorY: false, scale: 1, offsetX: 0, offsetY: 0 },
      left: { enabled: true, rotation: 270, mirrorX: false, mirrorY: false, scale: 1, offsetX: 0, offsetY: 0 },
    },
  }
}

/** Deep-merge a stored blob over the defaults so a partial or older save
 *  never leaves the renderer with an undefined field. */
export function normaliseCalibration(raw: unknown): PyramidCalibration {
  const base = defaultCalibration()
  if (!raw || typeof raw !== 'object') return base
  const input = raw as Partial<PyramidCalibration>
  const out: PyramidCalibration = {
    version: base.version,
    pyramid: { ...base.pyramid, ...(input.pyramid ?? {}) },
    views: { ...base.views },
  }
  for (const name of VIEW_NAMES) {
    out.views[name] = { ...base.views[name], ...((input.views ?? {})[name] ?? {}) }
    // Snap rotation to the four legal quarter turns.
    const r = ((Math.round(out.views[name].rotation / 90) * 90) % 360 + 360) % 360
    out.views[name].rotation = r
  }
  return out
}

export function loadCalibration(): PyramidCalibration {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return defaultCalibration()
    return normaliseCalibration(JSON.parse(raw))
  } catch {
    // Private browsing and blocked site data both throw here. A calibration
    // we cannot read is not a reason to fail to render.
    return defaultCalibration()
  }
}

export function saveCalibration(cal: PyramidCalibration): boolean {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(cal))
    return true
  } catch {
    return false
  }
}

export function clearCalibration(): void {
  try {
    localStorage.removeItem(STORAGE_KEY)
  } catch {
    /* ignore */
  }
}

export function exportCalibration(cal: PyramidCalibration): string {
  return JSON.stringify(cal, null, 2)
}

export function importCalibration(json: string): PyramidCalibration {
  return normaliseCalibration(JSON.parse(json))
}
