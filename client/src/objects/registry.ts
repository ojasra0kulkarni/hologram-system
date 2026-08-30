/**
 * Object registry.
 *
 * The application loads objects by id and never imports a concrete object
 * class. Adding a new hologram object is therefore a two-line change here
 * plus a new folder -- the rendering engine, the compositor, the networking
 * and the UI are all untouched.
 */

import type { HologramObject, HologramObjectFactory } from './HologramObject'
import { atomFactory } from './atom/Atom'
import { holographicCoreFactory } from './holographic-core/HolographicCore'
import { arcReactorFactory } from './arc-reactor/ArcReactor'

const registry = new Map<string, HologramObjectFactory>()

export function registerObject(factory: HologramObjectFactory): void {
  if (registry.has(factory.metadata.id)) {
    console.warn(`[registry] overwriting object id "${factory.metadata.id}"`)
  }
  registry.set(factory.metadata.id, factory)
}

export function createObject(id: string): HologramObject {
  const factory = registry.get(id)
  if (!factory) {
    const known = [...registry.keys()].join(', ') || '(none registered)'
    throw new Error(`Unknown hologram object "${id}". Registered: ${known}`)
  }
  return factory.create()
}

export function hasObject(id: string): boolean {
  return registry.has(id)
}

export function listObjects(): HologramObjectFactory[] {
  return [...registry.values()]
}

// --- built-in objects -------------------------------------------------------
registerObject(atomFactory)
registerObject(holographicCoreFactory)
registerObject(arcReactorFactory)
