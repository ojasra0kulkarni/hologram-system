/** Load the arc reactor and screenshot it. node client/test/arc-test.mjs --port 8137 */
import { chromium } from 'playwright'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const DOCS = resolve(dirname(fileURLToPath(import.meta.url)), '../../docs')
const pi = process.argv.indexOf('--port')
const BASE = `http://127.0.0.1:${pi > -1 ? process.argv[pi + 1] : '8137'}`

const browser = await chromium.launch({
  args: ['--enable-unsafe-swiftshader', '--use-gl=swiftshader', '--ignore-gpu-blocklist'],
})
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
const errors = []
page.on('pageerror', (e) => errors.push(String(e)))
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })

await page.goto(`${BASE}/?mode=dev`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)

// GLB reachable?
const head = await page.evaluate(async (b) => {
  const r = await fetch(`${b}/models/arc_reactor.glb`, { method: 'HEAD' })
  return { status: r.status, len: r.headers.get('content-length') }
}, BASE)
console.log(`model fetch: HTTP ${head.status}, ${(head.len / 1e6).toFixed(1)} MB`)

await page.selectOption('#object-select', 'arcreactor')
console.log('switched to arcreactor, waiting for load...')
await page.waitForTimeout(20000)

async function analyse(sel) {
  const buf = await page.locator(sel).screenshot()
  const url = `data:image/png;base64,${buf.toString('base64')}`
  return page.evaluate(async (u) => {
    const img = new Image()
    await new Promise((res, rej) => { img.onload = res; img.onerror = rej; img.src = u })
    const c = document.createElement('canvas')
    c.width = img.naturalWidth; c.height = img.naturalHeight
    const ctx = c.getContext('2d'); ctx.drawImage(img, 0, 0)
    const { data, width: w, height: h } = ctx.getImageData(0, 0, c.width, c.height)
    let lit = 0, rsum = 0, gsum = 0, bsum = 0
    for (let i = 0; i < data.length; i += 4) {
      if (data[i] > 14 || data[i + 1] > 14 || data[i + 2] > 14) {
        lit++; rsum += data[i]; gsum += data[i + 1]; bsum += data[i + 2]
      }
    }
    return {
      fraction: lit / (w * h),
      avg: lit ? [Math.round(rsum / lit), Math.round(gsum / lit), Math.round(bsum / lit)] : [0, 0, 0],
    }
  }, url)
}

const obj = await analyse('#object-canvas')
const holo = await analyse('#holo-canvas')
console.log(`clean object  lit ${(obj.fraction * 100).toFixed(2)}%  avg colour rgb(${obj.avg})`)
console.log(`hologram      lit ${(holo.fraction * 100).toFixed(2)}%  avg colour rgb(${holo.avg})`)
console.log(`render fps: ${await page.locator('#st-fps').textContent()}`)

await page.screenshot({ path: resolve(DOCS, 'ui-arcreactor.png') })
console.log('wrote docs/ui-arcreactor.png')

const real = errors.filter((e) => !/favicon/i.test(e))
console.log(real.length ? `ERRORS:\n  ${real.join('\n  ')}` : 'no console errors')

await browser.close()
process.exit(obj.fraction > 0.002 ? 0 : 1)
