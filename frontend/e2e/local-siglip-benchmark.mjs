// Actual CPU/WASM inference with real licensed photos, never a provider call.
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { chromium } from 'playwright'
import { LOCAL_IMAGE_MODEL, MODEL_URL } from '../src/utils/localImageModel.js'

const folder = 'C:/AI-FLOWER.tmp/live-ux-ai-upgrade'
const browser = await chromium.launch({ headless: true, executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' })
const results = []
try {
  const page = await browser.newPage()
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  // Same pinned, SHA-verified model bytes; local transport avoids repeatedly
  // downloading 63 MB during tests. Production uses the pinned public HF URL.
  await page.route(MODEL_URL, route => route.fulfill({ path: folder + '/siglip2-model/vision_model_q4.onnx', contentType: 'application/octet-stream', headers: { 'Access-Control-Allow-Origin': '*' } }))
  await page.route('**/api/v1/**', route => route.fulfill({ status: 401, json: {} }))
  await page.route('**/__siglip-benchmark', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Offline SigLIP benchmark</title>' }))
  await page.goto('http://127.0.0.1:18679/__siglip-benchmark')
  const catalog = process.env.SIGLIP_CATALOG === 'true'
  const cases = JSON.parse(await readFile(folder + (catalog ? '/catalog-image-manifest.json' : '/vision-holdout/cases-reviewed.json'), 'utf8'))
  for (const row of cases.slice(0, Number(process.env.SIGLIP_CASES || 2))) {
    const id = catalog ? row.file : row.id
    const bytes = await readFile(folder + (catalog ? '/catalog-images/' : '/vision-holdout/') + id)
    const result = await page.evaluate(async ({ base64, id, model }) => {
      const { embedLocalImage } = await import('/src/services/localImage.js')
      const raw = Uint8Array.from(atob(base64), c => c.charCodeAt(0))
      const file = new File([raw], id, { type: id.endsWith('.png') ? 'image/png' : 'image/jpeg' })
      const statuses = []
      const start = performance.now()
      const result = await embedLocalImage(file, { model, onStatus: text => statuses.push(text) })
      return { ...result, total_ms: performance.now() - start, statuses }
    }, { base64: bytes.toString('base64'), id, model: LOCAL_IMAGE_MODEL })
    assert.equal(result.vector.length, 768)
    assert(result.vector.every(Number.isFinite))
    assert(Math.abs(Math.sqrt(result.vector.reduce((n, x) => n + x * x, 0)) - 1) < 1e-6)
    results.push({ ...row, ...result })
    await writeFile(folder + (catalog ? '/catalog-image-vectors.json' : '/browser-siglip-benchmark.json'), JSON.stringify({ scope: 'Actual Chrome CPU/WASM on workstation; no hosted inference', model: LOCAL_IMAGE_MODEL, results, errors }, null, 2))
    console.log(JSON.stringify({ id: row.id, total_ms: result.total_ms, inference_ms: result.latency_ms }))
  }
  assert.deepEqual(errors, [])
} finally { await browser.close() }
