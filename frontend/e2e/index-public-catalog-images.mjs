// Offline CPU indexing using the exact browser query worker. No provider calls.
// node e2e/index-public-catalog-images.mjs manifest.json images-dir weights.onnx out.json [http://127.0.0.1:5173]
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFile, realpath, writeFile } from 'node:fs/promises'
import { resolve, relative, isAbsolute } from 'node:path'
import { chromium } from 'playwright'
import { LOCAL_IMAGE_MODEL, MODEL_BYTES, MODEL_URL } from '../src/utils/localImageModel.js'

const [manifestPath, imageDirectory, weightsPath, outputPath, origin = 'http://127.0.0.1:5173'] = process.argv.slice(2)
assert(manifestPath && imageDirectory && weightsPath && outputPath, 'Four file arguments required')
const url = new URL(origin)
assert(url.origin === origin && url.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(url.hostname), 'Local workstation Vite origin required')
const hash = bytes => createHash('sha256').update(bytes).digest('hex')
const weights = await readFile(weightsPath)
assert(weights.length === MODEL_BYTES && hash(weights) === LOCAL_IMAGE_MODEL.weights_sha256, 'Pinned model bytes/SHA required')
const root = await realpath(imageDirectory)
const manifest = JSON.parse(await readFile(manifestPath, 'utf8'))
assert(Array.isArray(manifest) && manifest.length > 0 && manifest.length <= 5000, 'Bounded public catalog manifest required')
const cases = []
for (const row of manifest) {
  assert(Number.isSafeInteger(row.id) && row.id > 0 && /^[1-9][0-9]*\.(jpg|png|webp)$/.test(row.file), 'Public catalog image filename required')
  assert(/^\/media\/(?:[0-9a-f]{32}|product-[1-9][0-9]*-[0-9a-f]{64})\.(jpg|png|webp)$/.test(row.image_url), 'Managed public image URL required')
  assert(/^[0-9a-f]{64}$/.test(row.image_sha256) && /^[0-9a-f]{64}$/.test(row.catalog_fingerprint), 'Image and catalog snapshot SHA required')
  const filename = await realpath(resolve(root, row.file)), inside = relative(root, filename)
  assert(inside && !inside.startsWith('..') && !isAbsolute(inside), 'Image must remain inside the reviewed public directory')
  const bytes = await readFile(filename)
  assert(bytes.length > 0 && bytes.length <= 8 * 1024 * 1024 && hash(bytes) === row.image_sha256, 'Reviewed public image bytes changed')
  cases.push({ row, bytes })
}
const browser = await chromium.launch({ headless: true, ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}) })
try {
  const page = await browser.newPage(), results = []
  await page.route('**/*', route => {
    const target = route.request().url()
    if (target === MODEL_URL) return route.fulfill({ body: weights, contentType: 'application/octet-stream', headers: { 'Access-Control-Allow-Origin': '*' } })
    if (target === origin + '/__offline-image-index') return route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Public catalog offline index</title>' })
    if (target.startsWith(origin + '/') && !new URL(target).pathname.startsWith('/api/')) return route.continue()
    return route.abort('blockedbyclient')
  })
  await page.goto(origin + '/__offline-image-index')
  for (const { row, bytes } of cases) {
    const vector = await page.evaluate(async ({ encoded, filename, model }) => {
      const { embedLocalImage } = await import('/src/services/localImage.js')
      const raw = Uint8Array.from(atob(encoded), char => char.charCodeAt(0))
      const mime = filename.endsWith('.png') ? 'image/png' : filename.endsWith('.webp') ? 'image/webp' : 'image/jpeg'
      return (await embedLocalImage(new File([raw], filename, { type: mime }), { model })).vector
    }, { encoded: bytes.toString('base64'), filename: row.file, model: LOCAL_IMAGE_MODEL })
    results.push({ id: row.id, image_url: row.image_url, image_sha256: row.image_sha256, catalog_fingerprint: row.catalog_fingerprint, vector })
  }
  await writeFile(outputPath, JSON.stringify({ model: LOCAL_IMAGE_MODEL, results }, null, 2))
  console.log(JSON.stringify({ status: 'PASS', indexed_images: results.length, provider_calls: 0, database_writes: 0 }))
} finally { await browser.close() }
