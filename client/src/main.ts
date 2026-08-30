/**
 * Entry point and mode router.
 *
 * Two modes share one bundle:
 *   dev       four-panel development UI (the PC)
 *   hologram  four-view output only (the iPhone)
 *
 * Mode is chosen by ?mode=hologram, by a saved preference, or from the
 * landing card. It is deliberately not chosen by user-agent sniffing --
 * the iPhone is a legitimate place to open the dev UI while setting up, and
 * the desktop is where the hologram output gets previewed.
 */

import './styles.css'
import { mountDevMode } from './ui/devMode'
import { mountHologramMode } from './ui/hologramMode'

const MODE_KEY = 'hologram.mode'

type Mode = 'dev' | 'hologram' | 'landing'

const app = document.getElementById('app')!
let unmount: (() => void) | null = null

function readMode(): Mode {
  const param = new URLSearchParams(location.search).get('mode')
  if (param === 'hologram' || param === 'dev') return param
  try {
    const saved = localStorage.getItem(MODE_KEY)
    if (saved === 'hologram' || saved === 'dev') return saved
  } catch {
    /* private browsing; fall through to the landing card */
  }
  return 'landing'
}

function remember(mode: Mode): void {
  try {
    localStorage.setItem(MODE_KEY, mode)
  } catch {
    /* not fatal -- the URL parameter still works */
  }
}

function show(mode: Mode): void {
  unmount?.()
  unmount = null

  if (mode === 'hologram') {
    remember('hologram')
    unmount = mountHologramMode(app, () => show('dev'))
  } else if (mode === 'dev') {
    remember('dev')
    unmount = mountDevMode(app, () => show('hologram'))
  } else {
    landing()
  }
}

function landing(): void {
  const isTouch = matchMedia('(pointer: coarse)').matches
  app.innerHTML = `
    <div class="landing">
      <div class="card">
        <h1>Hologram System</h1>
        <p>
          Pick a mode. The PC runs the development UI; the iPhone runs the
          hologram output and goes under the pyramid.
        </p>
        <button id="go-holo" class="primary">Enter hologram mode</button>
        <button id="go-dev">Open development UI</button>
        <p style="margin-top:18px;font-size:12px">
          ${isTouch
            ? 'Tip: use Share &gt; Add to Home Screen, then launch from the icon — that hides Safari’s bars completely, which the Fullscreen API cannot do reliably on iPhone.'
            : 'The hologram output is also previewed in panel 4 of the development UI.'}
        </p>
      </div>
    </div>`
  document.getElementById('go-holo')!.addEventListener('click', () => show('hologram'))
  document.getElementById('go-dev')!.addEventListener('click', () => show('dev'))
}

// Report anything that escapes, rather than failing to a black screen. A
// silent blank page on a phone under a pyramid is almost impossible to debug.
window.addEventListener('error', (e) => {
  console.error('[hologram] uncaught', e.error ?? e.message)
})
window.addEventListener('unhandledrejection', (e) => {
  console.error('[hologram] unhandled rejection', e.reason)
})

show(readMode())
