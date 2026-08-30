/**
 * PC development UI -- the four panels from the brief.
 *
 *   1 LIVE CAMERA      webcam + landmarks + confidence + latency
 *   2 CLEAN OBJECT     the object alone, no camera, no hands
 *   3 INTERACTION      camera + landmarks + object + gesture state
 *   4 HOLOGRAM OUTPUT  exactly what the iPhone shows, four views
 *
 * Panels 2 and 4 are two independent Stage instances, i.e. two WebGL
 * contexts. That is deliberate: one context cannot be presented to two
 * canvases without either copying pixels every frame or resizing the
 * drawing buffer between draws, both of which cost more than a second
 * context on a desktop GPU. On the phone only one Stage ever exists.
 *
 * Every DOM update here is driven by subscribeUi at 6 Hz, never by the
 * packet stream. The 60 Hz path touches no DOM at all.
 */

import { Stage } from '../core/Stage'
import {
  clearCalibration,
  defaultCalibration,
  exportCalibration,
  importCalibration,
  loadCalibration,
  saveCalibration,
  VIEW_NAMES,
  type PyramidCalibration,
  type ViewName,
} from '../hologram/calibration'
import { HologramClient } from '../net/client'
import { listObjects } from '../objects/registry'
import { HAND_CONNECTIONS, type HandDebug } from '../net/protocol'
import { applyControl, hot, subscribeUi } from '../state/realtime'

export function mountDevMode(root: HTMLElement, onEnterHologram: () => void): () => void {
  const objects = listObjects()
  root.innerHTML = `
  <div class="dev">
    <header>
      <h1>Hologram System</h1>
      <label class="check">Object
        <select id="object-select">
          ${objects.map((o) => `<option value="${o.metadata.id}">${o.metadata.name}</option>`).join('')}
        </select>
      </label>
      <label class="check"><input type="checkbox" id="chk-landmarks" checked> landmarks</label>
      <label class="check"><input type="checkbox" id="chk-testpattern"> test pattern</label>
      <label class="check"><input type="checkbox" id="chk-perf"> performance mode</label>
      <button id="btn-calib">Calibration</button>
      <button id="btn-holo" class="primary">Enter hologram mode</button>
    </header>

    <div class="grid4">
      <div class="panel">
        <div class="title">1 · Live camera</div>
        <div class="stage">
          <img id="cam-img" alt="camera feed">
          <canvas class="overlay-canvas" id="cam-overlay"></canvas>
        </div>
        <div class="readout" id="cam-readout">—</div>
      </div>

      <div class="panel">
        <div class="title">2 · Clean object</div>
        <div class="stage"><canvas id="object-canvas"></canvas></div>
        <div class="readout" id="object-readout">—</div>
      </div>

      <div class="panel">
        <div class="title">3 · Interaction</div>
        <div class="stage">
          <img id="int-img" alt="camera feed">
          <canvas class="overlay-canvas" id="int-overlay"></canvas>
        </div>
        <div class="readout" id="int-readout">—</div>
      </div>

      <div class="panel">
        <div class="title">4 · Hologram output</div>
        <div class="stage"><canvas id="holo-canvas"></canvas></div>
        <div class="readout" id="holo-readout">—</div>
      </div>
    </div>

    <footer>
      <span class="stat"><span class="status-dot" id="dot"></span><b id="st-conn">—</b></span>
      <span class="stat">rtt <b id="st-rtt">—</b></span>
      <span class="stat">cam <b id="st-cam">—</b></span>
      <span class="stat">cv <b id="st-cv">—</b></span>
      <span class="stat">cam→hands <b id="st-e2e">—</b></span>
      <span class="stat">render <b id="st-fps">—</b></span>
      <span class="stat">pkts <b id="st-pkts">—</b></span>
      <span class="stat">stale <b id="st-stale">—</b></span>
      <span class="stat">gesture <b id="st-gesture">—</b></span>
      <span class="stat" id="st-warn"></span>
    </footer>
  </div>
  <div class="calib" id="calib"></div>`

  const $ = <T extends HTMLElement>(id: string) => root.querySelector<T>(`#${id}`)!

  // --- stages ---------------------------------------------------------------
  let objectStage: Stage
  let holoStage: Stage
  try {
    objectStage = new Stage($<HTMLCanvasElement>('object-canvas'))
    holoStage = new Stage($<HTMLCanvasElement>('holo-canvas'), { resolution: 384 })
  } catch (err) {
    root.innerHTML = `<div class="landing"><div class="card">
      <h1>WebGL unavailable</h1>
      <div class="error-box">${String(err)}</div></div></div>`
    return () => {}
  }

  objectStage.mode = 'single'
  holoStage.mode = 'four-view'

  let calibration = loadCalibration()
  holoStage.setCalibration(calibration)
  objectStage.setCalibration(calibration)
  objectStage.setObject('atom')
  holoStage.setObject('atom')
  objectStage.start()
  holoStage.start()

  // --- camera feeds ---------------------------------------------------------
  // Two <img> elements share one MJPEG endpoint. The browser dedupes the
  // request, so this is one stream, not two.
  const camImg = $<HTMLImageElement>('cam-img')
  const intImg = $<HTMLImageElement>('int-img')
  camImg.src = './api/camera.mjpg'
  intImg.src = './api/camera.mjpg'
  camImg.onerror = () => { camImg.alt = 'camera feed unavailable' }

  const camOverlay = $<HTMLCanvasElement>('cam-overlay')
  const intOverlay = $<HTMLCanvasElement>('int-overlay')

  let showLandmarks = true
  let latestDebug: HandDebug | null = null

  // --- networking -----------------------------------------------------------
  let serverStats: Record<string, unknown> = {}
  const client = new HologramClient({
    onControl: (c) => applyControl(c),
    onHandDebug: (d) => { latestDebug = d },
    onStats: (s) => { serverStats = s },
    onObjectSwitch: (id) => {
      objectStage.setObject(id)
      holoStage.setObject(id)
      $<HTMLSelectElement>('object-select').value = id
    },
    onState: (state) => { hot.connection = state },
  }, { debug: true })
  client.connect()

  // --- landmark overlay -----------------------------------------------------
  // Drawn on its own rAF, separate from the WebGL stages, and skipped
  // entirely when landmarks are off or in performance mode.
  let overlayRaf = 0
  const drawOverlays = () => {
    overlayRaf = requestAnimationFrame(drawOverlays)
    if (!showLandmarks || !latestDebug) {
      clearCanvas(camOverlay)
      clearCanvas(intOverlay)
      return
    }
    drawLandmarks(camOverlay, latestDebug, camImg)
    drawLandmarks(intOverlay, latestDebug, intImg, true)
  }
  overlayRaf = requestAnimationFrame(drawOverlays)

  // --- controls -------------------------------------------------------------
  $<HTMLSelectElement>('object-select').addEventListener('change', (e) => {
    const id = (e.target as HTMLSelectElement).value
    objectStage.setObject(id)
    holoStage.setObject(id)
    client.setObject(id)
  })
  $<HTMLInputElement>('chk-landmarks').addEventListener('change', (e) => {
    showLandmarks = (e.target as HTMLInputElement).checked
    client.setDebug(showLandmarks)
  })
  $<HTMLInputElement>('chk-testpattern').addEventListener('change', (e) => {
    const on = (e.target as HTMLInputElement).checked
    holoStage.setTestPattern(on)
    objectStage.setTestPattern(on)
  })
  $<HTMLInputElement>('chk-perf').addEventListener('change', (e) => {
    const on = (e.target as HTMLInputElement).checked
    objectStage.setPerformanceMode(on)
    holoStage.setPerformanceMode(on)
    showLandmarks = !on && $<HTMLInputElement>('chk-landmarks').checked
  })
  $<HTMLButtonElement>('btn-holo').addEventListener('click', onEnterHologram)

  // --- calibration panel ----------------------------------------------------
  const calibEl = $<HTMLDivElement>('calib')
  const applyCal = (cal: PyramidCalibration) => {
    calibration = cal
    holoStage.setCalibration(cal)
    objectStage.setCalibration(cal)
    saveCalibration(cal)
  }
  buildCalibrationPanel(calibEl, () => calibration, applyCal)
  $<HTMLButtonElement>('btn-calib').addEventListener('click', () => {
    calibEl.classList.add('open')
  })

  // --- resize ---------------------------------------------------------------
  const resize = () => {
    fit(objectStage, $<HTMLCanvasElement>('object-canvas'))
    fit(holoStage, $<HTMLCanvasElement>('holo-canvas'))
    sizeOverlay(camOverlay)
    sizeOverlay(intOverlay)
  }
  const ro = new ResizeObserver(resize)
  ro.observe(root)
  resize()

  // --- stats (6 Hz, the only DOM writer) ------------------------------------
  const unsubscribe = subscribeUi(() => {
    hot.rtt = client.rtt
    hot.packets = client.packets
    hot.droppedStale = client.dropped

    const dot = $<HTMLSpanElement>('dot')
    dot.className = `status-dot ${hot.connection}`
    text('st-conn', hot.connection)
    text('st-rtt', hot.connection === 'open' ? `${hot.rtt.toFixed(1)} ms` : '—')
    text('st-cam', `${num(serverStats.camera_fps)} fps`)
    text('st-cv', `${num(serverStats.cv_latency_ms)} ms`)
    text('st-e2e', `${num(serverStats.capture_to_hands_ms)} ms`)
    text('st-fps', `${hot.fps.toFixed(0)} fps`)
    text('st-pkts', String(hot.packets))
    text('st-stale', String(hot.droppedStale))
    text('st-gesture', `${hot.gesture} / ${hot.interaction}`)

    const warn = $<HTMLSpanElement>('st-warn')
    const messages: string[] = []
    if (serverStats.camera_starved) {
      messages.push('CAMERA STARVED — another app or a second server has the webcam open')
    }
    if (serverStats.low_light) messages.push('LOW LIGHT — tracking will suffer')
    if (serverStats.error) messages.push(String(serverStats.error))
    if (hot.connection !== 'open') messages.push('PC link down — retrying')
    warn.innerHTML = messages.length ? `<b style="color:var(--warn)">${messages[0]}</b>` : ''

    $<HTMLDivElement>('cam-readout').textContent =
      `${num(serverStats.width, 0)}x${num(serverStats.height, 0)}  ${num(serverStats.camera_fps)} fps\n` +
      `cv ${num(serverStats.cv_latency_ms)} ms   hands ${num(serverStats.hands, 0)}\n` +
      `bright ${num(serverStats.brightness)}  drop ${num(serverStats.dropped, 0)}`

    $<HTMLDivElement>('object-readout').textContent =
      `object ${hot.objectId}\nrender ${hot.fps.toFixed(0)} fps\nscale/rot from gestures`

    $<HTMLDivElement>('int-readout').textContent =
      `gesture  ${hot.gesture.toUpperCase()}\n` +
      `action   ${hot.interaction.toUpperCase()}\n` +
      `conf     ${(hot.confidence * 100).toFixed(0)}%\n` +
      `pinch    ${hot.pinch.toFixed(2)}   hands ${hot.hands}`

    const enabled = VIEW_NAMES.filter((v) => calibration.views[v].enabled).length
    $<HTMLDivElement>('holo-readout').textContent =
      `views ${enabled}/4\ngap ${calibration.pyramid.gap}px  scale ${calibration.pyramid.scale.toFixed(2)}\n` +
      `render ${hot.fps.toFixed(0)} fps`
  }, 6)

  return () => {
    unsubscribe()
    cancelAnimationFrame(overlayRaf)
    ro.disconnect()
    client.close()
    objectStage.dispose()
    holoStage.dispose()
    camImg.src = ''
    intImg.src = ''
  }

  function text(id: string, value: string): void {
    const el = root.querySelector(`#${id}`)
    if (el && el.textContent !== value) el.textContent = value
  }
}

// ------------------------------------------------------------------ helpers

function num(v: unknown, digits = 1): string {
  return typeof v === 'number' ? v.toFixed(digits) : '—'
}

function fit(stage: Stage, canvas: HTMLCanvasElement): void {
  const parent = canvas.parentElement
  if (!parent) return
  const w = parent.clientWidth
  const h = parent.clientHeight
  if (w > 0 && h > 0) stage.setSize(w, h)
}

function sizeOverlay(canvas: HTMLCanvasElement): void {
  const parent = canvas.parentElement
  if (!parent) return
  canvas.width = parent.clientWidth
  canvas.height = parent.clientHeight
}

function clearCanvas(canvas: HTMLCanvasElement): void {
  const ctx = canvas.getContext('2d')
  ctx?.clearRect(0, 0, canvas.width, canvas.height)
}

const FINGER_COLORS = ['#ffb450', '#8cff8c', '#50d2ff', '#ff82c8', '#aa82ff']

function colorFor(b: number): string {
  if (b <= 4) return FINGER_COLORS[0]
  if (b <= 8) return FINGER_COLORS[1]
  if (b <= 12) return FINGER_COLORS[2]
  if (b <= 16) return FINGER_COLORS[3]
  return FINGER_COLORS[4]
}

/**
 * Draw the hand skeleton over the camera image.
 *
 * The MJPEG <img> is letterboxed by object-fit:contain, so landmark
 * coordinates (normalised to the source frame) must be mapped through the
 * same letterbox or the skeleton drifts away from the hand near the edges.
 */
function drawLandmarks(
  canvas: HTMLCanvasElement,
  debug: HandDebug,
  img: HTMLImageElement,
  annotate = false,
): void {
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.clearRect(0, 0, canvas.width, canvas.height)
  if (!debug.hands.length) return

  const srcW = debug.width || img.naturalWidth || 640
  const srcH = debug.height || img.naturalHeight || 480
  const scale = Math.min(canvas.width / srcW, canvas.height / srcH)
  const dw = srcW * scale
  const dh = srcH * scale
  const ox = (canvas.width - dw) / 2
  const oy = (canvas.height - dh) / 2
  const px = (nx: number) => ox + nx * dw
  const py = (ny: number) => oy + ny * dh

  for (const hand of debug.hands) {
    const lm = hand.landmarks
    ctx.lineWidth = 2
    for (const [a, b] of HAND_CONNECTIONS) {
      ctx.strokeStyle = colorFor(b)
      ctx.beginPath()
      ctx.moveTo(px(lm[a * 3]), py(lm[a * 3 + 1]))
      ctx.lineTo(px(lm[b * 3]), py(lm[b * 3 + 1]))
      ctx.stroke()
    }
    ctx.fillStyle = '#ffffff'
    for (let i = 0; i < 21; i++) {
      const isTip = i === 4 || i === 8 || i === 12 || i === 16 || i === 20
      ctx.beginPath()
      ctx.arc(px(lm[i * 3]), py(lm[i * 3 + 1]), isTip ? 4 : 2.5, 0, Math.PI * 2)
      ctx.fill()
    }
    ctx.fillStyle = '#9fe8ff'
    ctx.font = '12px ui-monospace, monospace'
    ctx.fillText(
      `${hand.handedness} ${hand.score.toFixed(2)}`,
      px(lm[0]) - 24, py(lm[1]) + 20,
    )

    if (annotate) {
      // Panel 3 shows the pinch span, i.e. the measurement the gesture engine
      // is actually thresholding on.
      const tx = px(lm[4 * 3]), ty = py(lm[4 * 3 + 1])
      const ix = px(lm[8 * 3]), iy = py(lm[8 * 3 + 1])
      ctx.strokeStyle = '#ffd166'
      ctx.setLineDash([4, 4])
      ctx.beginPath(); ctx.moveTo(tx, ty); ctx.lineTo(ix, iy); ctx.stroke()
      ctx.setLineDash([])
      ctx.fillStyle = '#ffd166'
      ctx.beginPath()
      ctx.arc((tx + ix) / 2, (ty + iy) / 2, 5, 0, Math.PI * 2)
      ctx.fill()
    }
  }
}

// ------------------------------------------------------- calibration panel

function buildCalibrationPanel(
  host: HTMLDivElement,
  get: () => PyramidCalibration,
  apply: (cal: PyramidCalibration) => void,
): void {
  const cal = get()
  host.innerHTML = `
  <div class="sheet">
    <h2>Pyramid calibration</h2>
    <p class="hint">
      Enable the <b>test pattern</b> checkbox, put the phone under the pyramid, and adjust until
      FRONT / RIGHT / BACK / LEFT read correctly on the four faces and the centre dots meet at the apex.
      If a face reads mirrored, toggle that view's mirror — reflection parity through acrylic is not
      predictable in advance. Saved automatically to this browser.
    </p>

    <div class="row"><label>Global scale</label>
      <input type="range" id="c-scale" min="0.3" max="1.6" step="0.01" value="${cal.pyramid.scale}">
      <output id="o-scale">${cal.pyramid.scale.toFixed(2)}</output></div>
    <div class="row"><label>Centre gap (px)</label>
      <input type="range" id="c-gap" min="-200" max="240" step="1" value="${cal.pyramid.gap}">
      <output id="o-gap">${cal.pyramid.gap}</output></div>
    <div class="row"><label>Global rotation</label>
      <input type="range" id="c-rot" min="-180" max="180" step="1" value="${cal.pyramid.rotation}">
      <output id="o-rot">${cal.pyramid.rotation}°</output></div>
    <div class="row"><label>Offset X</label>
      <input type="range" id="c-ox" min="-200" max="200" step="1" value="${cal.pyramid.offsetX}">
      <output id="o-ox">${cal.pyramid.offsetX}</output></div>
    <div class="row"><label>Offset Y</label>
      <input type="range" id="c-oy" min="-200" max="200" step="1" value="${cal.pyramid.offsetY}">
      <output id="o-oy">${cal.pyramid.offsetY}</output></div>
    <div class="row"><label>Camera elevation</label>
      <input type="range" id="c-elev" min="-10" max="60" step="1" value="${cal.pyramid.cameraElevationDeg}">
      <output id="o-elev">${cal.pyramid.cameraElevationDeg}°</output></div>
    <div class="row"><label>Pyramid angle</label>
      <input type="range" id="c-ang" min="30" max="60" step="0.5" value="${cal.pyramid.angleDegrees}">
      <output id="o-ang">${cal.pyramid.angleDegrees}°</output></div>

    <div class="views-grid">
      ${VIEW_NAMES.map((v) => viewCard(v, cal)).join('')}
    </div>

    <div class="btn-row" style="margin-top:18px">
      <button id="c-reset">Reset to defaults</button>
      <button id="c-copy">Copy JSON</button>
      <button id="c-paste">Paste JSON</button>
      <button id="c-close" class="primary" style="margin-left:auto">Done</button>
    </div>
    <textarea id="c-json" style="display:none;width:100%;height:140px;margin-top:10px;
      background:var(--panel-2);color:var(--text);border:1px solid var(--line);
      border-radius:6px;font-family:var(--mono);font-size:11px;padding:8px"></textarea>
  </div>`

  const q = <T extends HTMLElement>(id: string) => host.querySelector<T>(`#${id}`)!

  const bindRange = (id: string, out: string, key: keyof PyramidCalibration['pyramid'],
                     fmt: (v: number) => string) => {
    const input = q<HTMLInputElement>(id)
    input.addEventListener('input', () => {
      const cur = get()
      const v = parseFloat(input.value)
      ;(cur.pyramid[key] as number) = v
      q<HTMLOutputElement>(out).textContent = fmt(v)
      apply(cur)
    })
  }
  bindRange('c-scale', 'o-scale', 'scale', (v) => v.toFixed(2))
  bindRange('c-gap', 'o-gap', 'gap', (v) => String(Math.round(v)))
  bindRange('c-rot', 'o-rot', 'rotation', (v) => `${Math.round(v)}°`)
  bindRange('c-ox', 'o-ox', 'offsetX', (v) => String(Math.round(v)))
  bindRange('c-oy', 'o-oy', 'offsetY', (v) => String(Math.round(v)))
  bindRange('c-ang', 'o-ang', 'angleDegrees', (v) => `${v}°`)
  bindRange('c-elev', 'o-elev', 'cameraElevationDeg', (v) => `${Math.round(v)}°`)

  for (const v of VIEW_NAMES) {
    host.querySelectorAll<HTMLButtonElement>(`[data-view="${v}"][data-rot]`).forEach((btn) => {
      btn.addEventListener('click', () => {
        const cur = get()
        cur.views[v].rotation = parseInt(btn.dataset.rot!, 10)
        host.querySelectorAll(`[data-view="${v}"][data-rot]`)
          .forEach((b) => b.classList.toggle('active',
            (b as HTMLButtonElement).dataset.rot === btn.dataset.rot))
        apply(cur)
      })
    })
    const bindToggle = (suffix: string, field: 'enabled' | 'mirrorX' | 'mirrorY') => {
      const el = host.querySelector<HTMLInputElement>(`#c-${v}-${suffix}`)
      el?.addEventListener('change', () => {
        const cur = get()
        cur.views[v][field] = el.checked
        apply(cur)
      })
    }
    bindToggle('on', 'enabled')
    bindToggle('mx', 'mirrorX')
    bindToggle('my', 'mirrorY')

    const scaleEl = host.querySelector<HTMLInputElement>(`#c-${v}-scale`)
    scaleEl?.addEventListener('input', () => {
      const cur = get()
      cur.views[v].scale = parseFloat(scaleEl.value)
      apply(cur)
    })
  }

  q<HTMLButtonElement>('c-close').addEventListener('click', () => host.classList.remove('open'))
  q<HTMLButtonElement>('c-reset').addEventListener('click', () => {
    clearCalibration()
    apply(defaultCalibration())
    buildCalibrationPanel(host, get, apply)
    host.classList.add('open')
  })
  q<HTMLButtonElement>('c-copy').addEventListener('click', () => {
    const ta = q<HTMLTextAreaElement>('c-json')
    ta.style.display = 'block'
    ta.value = exportCalibration(get())
    ta.select()
  })
  q<HTMLButtonElement>('c-paste').addEventListener('click', () => {
    const ta = q<HTMLTextAreaElement>('c-json')
    if (ta.style.display === 'none') { ta.style.display = 'block'; ta.value = ''; ta.focus(); return }
    try {
      apply(importCalibration(ta.value))
      buildCalibrationPanel(host, get, apply)
      host.classList.add('open')
    } catch (err) {
      alert(`Could not parse calibration JSON: ${String(err)}`)
    }
  })
}

function viewCard(v: ViewName, cal: PyramidCalibration): string {
  const c = cal.views[v]
  return `
  <div class="view-card">
    <h3>${v}</h3>
    <div class="btn-row">
      ${[0, 90, 180, 270].map((r) =>
        `<button data-view="${v}" data-rot="${r}" class="${c.rotation === r ? 'active' : ''}">${r}°</button>`,
      ).join('')}
    </div>
    <label class="check"><input type="checkbox" id="c-${v}-on" ${c.enabled ? 'checked' : ''}> enabled</label><br>
    <label class="check"><input type="checkbox" id="c-${v}-mx" ${c.mirrorX ? 'checked' : ''}> mirror X</label><br>
    <label class="check"><input type="checkbox" id="c-${v}-my" ${c.mirrorY ? 'checked' : ''}> mirror Y</label><br>
    <label class="check" style="margin-top:8px;display:block">scale
      <input type="range" id="c-${v}-scale" min="0.4" max="1.6" step="0.01" value="${c.scale}" style="width:100%">
    </label>
  </div>`
}
