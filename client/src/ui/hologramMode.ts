/**
 * iPhone hologram mode: four-view output and nothing else.
 *
 * Fullscreen strategy, and why it is not simply `requestFullscreen()`:
 * iPhone Safari's Fullscreen API on non-video elements is flag-gated and
 * buggy (WebKit bug 212934). Relying on it would mean the primary display
 * mode of this project fails on the exact device it targets. So:
 *
 *   1. CSS fullscreen -- fixed inset:0, safe-area aware. Always works.
 *   2. requestFullscreen() if the browser genuinely has it (desktop, iPad).
 *   3. "Add to Home Screen" for a genuinely chrome-free standalone display on iPhone.
 *
 * Wake lock is requested but never required: it needs iOS 16.4+ and throws
 * in several situations. A hologram that stops rendering because the lock
 * failed would be a self-inflicted wound.
 */

import { Stage } from '../core/Stage'
import { loadCalibration } from '../hologram/calibration'
import { HologramClient } from '../net/client'
import { applyControl, hot, subscribeUi } from '../state/realtime'

export function mountHologramMode(root: HTMLElement, onExit: () => void): () => void {
  root.innerHTML = `
    <div class="holo">
      <canvas id="holo-canvas"></canvas>
      <div class="hud" id="holo-hud"><span class="status-dot"></span>connecting…</div>
      <button class="exit" id="holo-exit">exit</button>
    </div>`

  const canvas = root.querySelector<HTMLCanvasElement>('#holo-canvas')!
  const hud = root.querySelector<HTMLDivElement>('#holo-hud')!
  const exitBtn = root.querySelector<HTMLButtonElement>('#holo-exit')!

  let stage: Stage
  try {
    stage = new Stage(canvas)
  } catch (err) {
    root.innerHTML = `
      <div class="landing"><div class="card">
        <h1>WebGL unavailable</h1>
        <div class="error-box">${escapeHtml(String(err))}</div>
        <p>Safari needs WebGL for this. Check Settings &gt; Apps &gt; Safari &gt;
        Advanced and make sure WebGL is not disabled.</p>
      </div></div>`
    return () => {}
  }

  stage.mode = 'four-view'
  stage.setCalibration(loadCalibration())
  stage.setObject('atom')

  const resize = () => {
    // Square-ish output is what the pyramid wants, but we fill the screen and
    // let calibration place the views.
    stage.setSize(root.clientWidth, root.clientHeight)
  }
  resize()
  stage.start()

  const client = new HologramClient({
    onControl: (c) => applyControl(c),
    onObjectSwitch: (id) => stage.setObject(id),
    onEnergy: (e) => {
      hot.energy = e.energy
      hot.amplitude = e.amplitude
      hot.speaking = e.speaking
    },
    onState: (state, detail) => {
      hot.connection = state
      hud.innerHTML =
        `<span class="status-dot ${state}"></span>` +
        (state === 'open' ? 'connected' : `${state}${detail ? ` — ${detail}` : ''}`)
      hud.classList.remove('hidden')
      if (state === 'open') {
        // Fade the HUD away once connected; the pyramid should show only the
        // hologram, and any lit pixel is visible in the acrylic.
        window.setTimeout(() => hud.classList.add('hidden'), 2500)
      }
    },
  }, { debug: false })
  client.connect()

  const unsubscribe = subscribeUi(() => {
    hot.rtt = client.rtt
    hot.packets = client.packets
    hot.droppedStale = client.dropped
  }, 4)

  window.addEventListener('resize', resize)
  const orientationHandler = () => window.setTimeout(resize, 250)
  window.addEventListener('orientationchange', orientationHandler)

  // --- wake lock ------------------------------------------------------------
  let wakeLock: WakeLockSentinel | null = null
  const requestWakeLock = async () => {
    try {
      if ('wakeLock' in navigator) {
        wakeLock = await navigator.wakeLock.request('screen')
      }
    } catch {
      // iOS throws here when the battery is low or the page is not visible.
      // The hologram works fine without it; the screen just dims eventually.
    }
  }
  void requestWakeLock()
  const visibilityHandler = () => {
    // The lock is released automatically when the page hides, so reacquire.
    if (document.visibilityState === 'visible') void requestWakeLock()
  }
  document.addEventListener('visibilitychange', visibilityHandler)

  // --- exit -----------------------------------------------------------------
  // A triple tap anywhere also exits, because the corner button is nearly
  // invisible by design and the phone is under a pyramid.
  let taps = 0
  let tapTimer = 0
  const tapHandler = () => {
    taps++
    window.clearTimeout(tapTimer)
    tapTimer = window.setTimeout(() => { taps = 0 }, 600)
    if (taps >= 3) { taps = 0; cleanup(); onExit() }
  }
  canvas.addEventListener('pointerdown', tapHandler)
  exitBtn.addEventListener('click', () => { cleanup(); onExit() })

  function cleanup(): void {
    unsubscribe()
    window.removeEventListener('resize', resize)
    window.removeEventListener('orientationchange', orientationHandler)
    document.removeEventListener('visibilitychange', visibilityHandler)
    canvas.removeEventListener('pointerdown', tapHandler)
    void wakeLock?.release().catch(() => {})
    client.close()
    stage.dispose()
  }

  return cleanup
}

function escapeHtml(s: string): string {
  const d = document.createElement('div')
  d.textContent = s
  return d.innerHTML
}
