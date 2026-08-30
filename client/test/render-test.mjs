/**
 * Headless render test.
 *
 * Loads the real client against a running server, in a real browser with a
 * real WebGL context, and asserts the pipeline actually produced pixels.
 * Screenshots are written to docs/ so a human can look at them.
 *
 *   node client/test/render-test.mjs --port 8137
 *
 * WebGL in headless Chromium runs on SwiftShader (software). That is fine for
 * correctness -- it proves the scene graph, compositor and calibration maths
 * are right. It says nothing about frame rate, which must be measured on the
 * real device.
 */

import { chromium } from 'playwright'
import { mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const DOCS = resolve(__dirname, '../../docs')

const portArg = process.argv.indexOf('--port')
const PORT = portArg > -1 ? process.argv[portArg + 1] : '8137'
const BASE = `http://127.0.0.1:${PORT}`

let passed = 0
let failed = 0

function check(label, ok, detail = '') {
  if (ok) {
    passed++
    console.log(`  [ OK ] ${label}`)
  } else {
    failed++
    console.log(`  [FAIL] ${label}${detail ? `\n         ${detail}` : ''}`)
  }
  return ok
}

/**
 * Measure lit pixels by screenshotting the canvas element and analysing the
 * PNG back inside the page.
 *
 * gl.readPixels cannot be used here: the renderer runs with
 * preserveDrawingBuffer:false (correct for production -- preserving the buffer
 * costs memory bandwidth on mobile GPUs), so the backbuffer is undefined
 * outside the rAF callback and readPixels returns all zeros even though the
 * page is visibly rendering. An element screenshot goes through the browser's
 * compositor, which always has the presented frame.
 */
async function analyse(page, selector) {
  const buf = await page.locator(selector).screenshot()
  const dataUrl = `data:image/png;base64,${buf.toString('base64')}`
  return page.evaluate(async (url) => {
    const img = new Image()
    await new Promise((res, rej) => {
      img.onload = res
      img.onerror = rej
      img.src = url
    })
    const c = document.createElement('canvas')
    c.width = img.naturalWidth
    c.height = img.naturalHeight
    const ctx = c.getContext('2d')
    ctx.drawImage(img, 0, 0)
    const { data, width: w, height: h } = ctx.getImageData(0, 0, c.width, c.height)
    const quad = { bottomLeft: 0, bottomRight: 0, topLeft: 0, topRight: 0 }
    let lit = 0
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const i = (y * w + x) * 4
        if (data[i] > 14 || data[i + 1] > 14 || data[i + 2] > 14) {
          lit++
          const key = (y < h / 2 ? 'top' : 'bottom') + (x < w / 2 ? 'Left' : 'Right')
          quad[key]++
        }
      }
    }
    return { fraction: lit / (w * h), quad, width: w, height: h }
  }, dataUrl)
}

const run = async () => {
  mkdirSync(DOCS, { recursive: true })
  const browser = await chromium.launch({
    args: ['--enable-unsafe-swiftshader', '--use-gl=swiftshader', '--ignore-gpu-blocklist'],
  })

  const errors = []
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })

  console.log('='.repeat(62))
  console.log(' Headless render test')
  console.log('='.repeat(62))

  // ---------------------------------------------------------------- WebGL
  console.log('\n[1] WebGL availability')
  await page.goto(`${BASE}/?mode=dev`, { waitUntil: 'networkidle' })
  const glInfo = await page.evaluate(() => {
    const c = document.createElement('canvas')
    const gl = c.getContext('webgl2')
    return gl ? { version: gl.getParameter(gl.VERSION), webgl2: true } : { webgl2: false }
  })
  check('WebGL2 context is available', glInfo.webgl2, JSON.stringify(glInfo))
  console.log(`         ${glInfo.version ?? ''}`)

  // ------------------------------------------------------------- dev mode
  console.log('\n[2] Development UI (four panels)')
  await page.waitForTimeout(3500)

  check('four panels are present',
    (await page.locator('.panel').count()) === 4)
  check('object canvas exists', await page.locator('#object-canvas').count() === 1)
  check('hologram canvas exists', await page.locator('#holo-canvas').count() === 1)

  const obj = await analyse(page, '#object-canvas')
  check('clean object panel rendered visible geometry',
    obj.fraction > 0.002, `lit fraction ${obj.fraction.toFixed(4)}`)
  console.log(`         object panel lit: ${(obj.fraction * 100).toFixed(2)}%`)

  const holo = await analyse(page, '#holo-canvas')
  check('hologram panel rendered visible geometry',
    holo.fraction > 0.002, `lit fraction ${holo.fraction.toFixed(4)}`)
  console.log(`         hologram panel lit: ${(holo.fraction * 100).toFixed(2)}%`)

  const litQuads = Object.values(holo.quad).filter((c) => c > 50).length
  check('all four pyramid views rendered content', litQuads === 4,
    `quadrants with content: ${JSON.stringify(holo.quad)}`)
  console.log(`         quadrant pixel counts: ${JSON.stringify(holo.quad)}`)

  const camFeed = await page.evaluate(() => {
    const img = document.querySelector('#cam-img')
    return { w: img.naturalWidth, h: img.naturalHeight, complete: img.complete }
  })
  check('MJPEG camera feed is decoding in the dev UI',
    camFeed.w > 0 && camFeed.h > 0, JSON.stringify(camFeed))
  console.log(`         camera feed ${camFeed.w}x${camFeed.h}`)

  const connected = await page.locator('#st-conn').textContent()
  check('WebSocket reached the PC', connected?.trim() === 'open', `state: ${connected}`)

  const camFps = await page.locator('#st-cam').textContent()
  check('camera stats arrived from the server',
    /\d/.test(camFps ?? '') && !camFps.includes('—'), `got "${camFps}"`)
  console.log(`         camera ${camFps}, render ${await page.locator('#st-fps').textContent()}`)

  await page.screenshot({ path: resolve(DOCS, 'ui-dev.png') })
  console.log(`         wrote docs/ui-dev.png`)

  // ------------------------------------------------------- test pattern
  console.log('\n[3] Calibration test pattern')
  await page.locator('#chk-testpattern').check()
  await page.waitForTimeout(1200)
  const pattern = await analyse(page, '#holo-canvas')
  check('test pattern renders through the four-view pipeline',
    pattern.fraction > 0.002, `lit ${pattern.fraction.toFixed(4)}`)
  const patternQuads = Object.values(pattern.quad).filter((c) => c > 50).length
  check('test pattern appears in all four views', patternQuads === 4,
    JSON.stringify(pattern.quad))
  await page.screenshot({ path: resolve(DOCS, 'ui-testpattern.png') })
  console.log('         wrote docs/ui-testpattern.png')
  await page.locator('#chk-testpattern').uncheck()
  await page.waitForTimeout(500)

  // ------------------------------------------------------------ objects
  console.log('\n[4] Object registry')
  const options = await page.locator('#object-select option').allTextContents()
  check('registry exposes both built-in objects', options.length >= 2,
    options.join(', '))
  await page.selectOption('#object-select', 'core')
  await page.waitForTimeout(2000)
  const core = await analyse(page, '#object-canvas')
  check('HolographicCore renders after switching', core.fraction > 0.002,
    `lit ${core.fraction.toFixed(4)}`)
  await page.screenshot({ path: resolve(DOCS, 'ui-core.png') })
  console.log('         wrote docs/ui-core.png')
  await page.selectOption('#object-select', 'atom')
  await page.waitForTimeout(1200)

  // ---------------------------------------------------------- calibration
  console.log('\n[5] Calibration persists')
  await page.locator('#btn-calib').click()
  await page.waitForTimeout(300)
  check('calibration panel opens',
    await page.locator('.calib.open').count() === 1)
  await page.locator('#c-front-my').check()      // mirror Y on the front view
  await page.waitForTimeout(300)
  const stored = await page.evaluate(() =>
    JSON.parse(localStorage.getItem('hologram.calibration.v1') ?? '{}'))
  check('calibration change is saved to localStorage',
    stored?.views?.front?.mirrorY === true, JSON.stringify(stored?.views?.front))
  await page.locator('#c-reset').click()
  await page.waitForTimeout(300)
  await page.locator('#c-close').click()

  // ------------------------------------------------------- hologram mode
  console.log('\n[6] iPhone hologram mode')
  const phone = await browser.newContext({
    viewport: { width: 402, height: 874 },       // iPhone 17 logical size
    deviceScaleFactor: 3,
    isMobile: true,
    hasTouch: true,
  })
  const phonePage = await phone.newPage()
  const phoneErrors = []
  phonePage.on('pageerror', (e) => phoneErrors.push(String(e)))
  await phonePage.goto(`${BASE}/?mode=hologram`, { waitUntil: 'networkidle' })
  await phonePage.waitForTimeout(3500)

  check('hologram mode shows no dev chrome',
    await phonePage.locator('.panel').count() === 0)
  check('hologram canvas present',
    await phonePage.locator('#holo-canvas').count() === 1)

  const phoneShot = await analyse(phonePage, '#holo-canvas')
  check('hologram output rendered on phone viewport', phoneShot.fraction > 0.002,
    `lit ${phoneShot.fraction.toFixed(4)}`)
  const phoneLitQuads = Object.values(phoneShot.quad).filter((c) => c > 50).length
  check('four views present on the phone viewport', phoneLitQuads === 4,
    JSON.stringify(phoneShot.quad))
  console.log(`         phone quadrants: ${JSON.stringify(phoneShot.quad)}`)

  const hudText = await phonePage.locator('#holo-hud').textContent()
  check('phone reports a live connection', /connected/.test(hudText ?? ''),
    `hud: "${hudText}"`)

  await phonePage.screenshot({ path: resolve(DOCS, 'ui-hologram.png') })
  console.log('         wrote docs/ui-hologram.png')
  check('no uncaught errors in hologram mode', phoneErrors.length === 0,
    phoneErrors.join('\n         '))

  // ------------------------------------------------------------- errors
  console.log('\n[7] Console hygiene')
  const realErrors = errors.filter((e) => !/favicon|ERR_/i.test(e))
  check('no uncaught errors in the dev UI', realErrors.length === 0,
    realErrors.join('\n         '))

  await browser.close()

  console.log('\n' + '='.repeat(62))
  console.log(` ${passed} passed, ${failed} failed`)
  console.log('='.repeat(62))
  process.exit(failed ? 1 : 0)
}

run().catch((err) => {
  console.error('\n[FATAL]', err)
  process.exit(2)
})
