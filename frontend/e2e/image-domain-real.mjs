import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { chromium } from 'playwright'
import { MODEL_URL } from '../src/utils/localImageModel.js'

const run = promisify(execFile), [container, out] = process.argv.slice(2)
assert(/^flower-marketplace-pg-[a-f0-9]+-tests$/u.test(container))
const source = 'C:/AI-FLOWER.tmp/live-ux-ai-upgrade'
const input = JSON.parse(await fs.readFile(path.join(out, 'browser-public-input.json'), 'utf8'))
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
process.env.VITE_COMMERCIAL_LIVE = 'true'
process.env.VITE_ACADEMIC_DEMO = 'false'
const { createServer } = await import('vite')
// Prebundle the lazy worker dependency before opening the widget. A late Vite
// optimizer reload would reset the conversation during the first image search.
const vite = await createServer({
  root,
  cacheDir: path.join(out, 'vite-cache'),
  optimizeDeps: { include: ['onnxruntime-web/wasm'] },
  server: { host: '127.0.0.1', port: 0, hmr: false },
  logLevel: 'error',
})
await vite.listen()
const origin = `http://127.0.0.1:${vite.httpServer.address().port}`
const tokenScript = "import os,psycopg;from types import SimpleNamespace;from app.auth import create_token;c=psycopg.connect(os.environ['IMAGE_VECTOR_POSTGRES_URL']);uid,role,sv=c.execute('SELECT id,role,session_version FROM users WHERE id=3').fetchone();print(create_token(SimpleNamespace(id=uid,role=role,session_version=sv)))"
const token = (await run('docker', ['exec', container, 'python', '-c', tokenScript])).stdout.trim()
const bridge = "import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=30);c.request(r['method'],r['path'],body=base64.b64decode(r['body']),headers=r['headers']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' })
const cases = [], calls = [], errors = [], external = []
let holdNextImage = false, heldImage = false
let page
try {
  const manifest = JSON.parse(await fs.readFile(path.join(root, '../output/marketplace-upgrade/image-domain/manifest.json'), 'utf8'))
  const rows = Array.isArray(manifest) ? manifest : manifest.images || manifest.rows || manifest.cases
  assert(Array.isArray(rows), 'Frozen licensed dataset manifest required')
  // The exact paths/labels come from the separately frozen dataset, never a
  // product name or ID in the application classifier.
  const negatives = rows.filter(row => row.expected_domain === 'OUT_OF_DOMAIN' && row.split === 'holdout' && !row.derived).slice(0, 3)
  assert(negatives.length >= 1, 'Actual licensed OOD photos are required')
  for (const mode of ['widget', 'full']) {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } })
    page = await context.newPage()
    page.setDefaultTimeout(120000)
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url())
      if (req.url() === MODEL_URL) return route.fulfill({ path: path.join(source, 'siglip2-model/vision_model_q4.onnx'), contentType: 'application/octet-stream' })
      if (url.origin !== origin) { if (!['fonts.googleapis.com', 'fonts.gstatic.com'].includes(url.hostname)) external.push(url.origin); return route.abort() }
      if (url.pathname.startsWith('/media/')) {
        const match = /\/media\/([1-4])/u.exec(url.pathname)
        return match ? route.fulfill({ path: path.join(source, 'catalog-images', input.catalog[Number(match[1]) - 1].file) }) : route.abort()
      }
      if (!url.pathname.startsWith('/api/')) return route.continue()
      assert(req.method() === 'GET' || url.pathname === '/api/v1/ai/image-search', 'No business writes allowed')
      const payload = { method: req.method(), path: url.pathname + url.search,
        headers: { ...req.headers(), cookie: `__Host-ai_flower_session=${token}` }, body: Buffer.from(req.postDataBuffer() || []).toString('base64') }
      const actual = JSON.parse((await run('docker', ['exec', container, 'python', '-c', bridge, JSON.stringify(payload)], { maxBuffer: 12000000 })).stdout)
      const body = Buffer.from(actual.body, 'base64')
      calls.push({ mode, method: req.method(), path: payload.path, status: actual.status,
        ...(url.pathname.endsWith('/ai/image-search') ? { response: JSON.parse(body.toString('utf8')) } : {}) })
      const headers = { ...actual.headers }; delete headers['content-length']; delete headers['transfer-encoding']; delete headers['connection']
      const delayed = holdNextImage && url.pathname.endsWith('/ai/image-search')
      if (delayed) { holdNextImage = false; heldImage = true; await new Promise(resolve => setTimeout(resolve, 1800)) }
      try { await route.fulfill({ status: actual.status, headers, body }) }
      catch (error) { if (!delayed) throw error /* Explicitly cancelled actual read-only image response. */ }
    })
    const authReady = page.waitForResponse(response => response.url().endsWith('/api/v1/auth/me') && response.status() === 200)
    await page.goto(origin + '/e2e/assistant-layout-harness.html?mode=' + mode)
    await authReady
    await page.waitForFunction(() => Boolean(localStorage.getItem('flowerai_browser_session')))
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    if (mode === 'widget') await page.getByRole('button', { name: 'Mở trợ lý AI', exact: true }).click()
    await page.getByRole('button', { name: 'Chọn ảnh hoa mẫu' }).waitFor()
    async function submit(file, expected) {
      await page.locator('input[type=file]').setInputFiles(file)
      const consent = page.getByRole('checkbox')
      await consent.waitFor()
      if (!await consent.isChecked()) await consent.check()
      await page.getByRole('button', { name: 'Tìm ảnh tương đồng', exact: true }).click()
      await page.getByRole('button', { name: 'Dừng xử lý ảnh' }).waitFor({ state: 'hidden', timeout: 120000 })
      if (expected === 'match') {
        assert.equal(await page.locator('.chatProducts .chatProduct').count(), 2, 'Both independent same-model Shop offers must remain visible')
        const links = await page.locator('.chatProducts .chatProductMain').evaluateAll(nodes => nodes.map(node => node.getAttribute('href')))
        assert.deepEqual(links.sort(), ['/product/1', '/product/5'])
        const actual = calls.filter(row => row.path.endsWith('/ai/image-search')).at(-1).response
        assert.deepEqual(actual.products.map(p => p.shop_id), [1, 2])
        assert.deepEqual(actual.products.map(p => Number(p.min_price)), [100000, 120000])
        assert.deepEqual(actual.products.map(p => p.stock_quantity), [2, 7])
      }
      else {
        assert.equal(await page.locator('.chatProducts .chatProduct').count(), 0, 'Rejected new image cannot retain old product cards')
        await page.locator('.msgText[role=status]').last().waitFor()
      }
      if (expected === 'metadata-ambiguous') {
        assert.equal(calls.filter(row => row.path.endsWith('/ai/image-search')).at(-1).response.vision_status, 'AMBIGUOUS')
        assert.match(await page.locator('.msgText[role=status]').last().innerText(), /chưa đủ để đối chiếu/u)
      }
      if (expected === 'no-eligible-match') {
        assert.equal(calls.filter(row => row.path.endsWith('/ai/image-search')).at(-1).response.vision_status, 'NO_MATCH')
        assert.match(await page.locator('.msgText[role=status]').last().innerText(), /Chưa tìm thấy sản phẩm đủ tương đồng/u)
      }
      cases.push({ mode, file: path.basename(file), expected, image_calls: calls.filter(x => x.path.endsWith('/ai/image-search')).length })
    }
    await submit(path.join(source, 'catalog-images', input.catalog[0].file), 'match')
    // Direct fixture writes are confined to the already admitted disposable PG.
    // Responses still come from the real API/model; no response interception.
    const fixtureWrite = async command => {
      const script = "import os,psycopg;from sqlalchemy.engine import make_url;u=make_url(os.environ['IMAGE_VECTOR_POSTGRES_URL']);assert (u.database,u.username,u.host)==('image_vector_test','image_vector_fixture','127.0.0.1');c=psycopg.connect(u.render_as_string(hide_password=False));assert c.execute('select current_database(),current_user').fetchone()==('image_vector_test','image_vector_fixture');c.execute(" + JSON.stringify(command) + ");c.commit()"
      await run('docker', ['exec', container, 'python', '-c', script])
    }
    await fixtureWrite('UPDATE products SET color=NULL WHERE id=5')
    await submit(path.join(source, 'catalog-images', input.catalog[0].file), 'metadata-ambiguous')
    await fixtureWrite('UPDATE products SET color=(SELECT color FROM products WHERE id=1) WHERE id=5')
    await fixtureWrite("UPDATE products SET status='HIDDEN'")
    await submit(path.join(source, 'catalog-images', input.catalog[0].file), 'no-eligible-match')
    await fixtureWrite("UPDATE products SET status='ACTIVE'")

    for (const row of negatives) {
      const file = row.path || row.file
      assert(file, 'Dataset path required')
      await submit(path.isAbsolute(file) ? file : path.resolve(root, '..', file), 'reject')
    }
    // Delay an actual successful API response, cancel it, then send a different
    // image. Neither cancellation nor a late response may resurrect its cards.
    holdNextImage = true; heldImage = false
    await page.locator('input[type=file]').setInputFiles(path.join(source, 'catalog-images', input.catalog[0].file))
    await page.getByRole('button', { name: 'Tìm ảnh tương đồng', exact: true }).click()
    const deadline = Date.now() + 120000
    while (!heldImage) { assert(Date.now() < deadline); await new Promise(resolve => setTimeout(resolve, 50)) }
    await page.getByRole('button', { name: 'Dừng xử lý ảnh', exact: true }).click()
    await submit(negatives[0].path, 'reject')
    await page.waitForTimeout(2000)
    assert.equal(await page.locator('.chatProducts .chatProduct').count(), 0, 'Late cancelled response cannot overwrite newer rejection')
    const cdp = await context.newCDPSession(page)
    await cdp.send('Performance.enable')
    const browserMetrics = await cdp.send('Performance.getMetrics')
    cases.push({ mode, kind: 'cancelled-response-versus-new-image', browserMetrics: browserMetrics.metrics.filter(x => ['JSHeapUsedSize', 'JSHeapTotalSize', 'TaskDuration'].includes(x.name)),
      memory_scope: 'Chromium main-target JS heap only; worker WASM/process memory is not inferred' })
    for (const width of [360, 390, 768, 1024, 1366, 1920]) {
      await page.setViewportSize({ width, height: 900 })
      const geometry = await page.locator('.assistant-ui').evaluate(node => {
        const body = node.querySelector('.chatBody').getBoundingClientRect(), composer = node.querySelector('.assistantComposer').getBoundingClientRect()
        return { bodyBottom: body.bottom, composerTop: composer.top, overflow: document.documentElement.scrollWidth > innerWidth + 1 }
      })
      assert(geometry.bodyBottom <= geometry.composerTop + 1 && !geometry.overflow)
      await page.screenshot({ path: path.join(out, `image-rejection-${mode}-${width}.png`), fullPage: true })
    }
    await context.close()
  }
  assert.deepEqual(errors, []); assert.deepEqual(external, [])
  await fs.writeFile(path.join(out, 'browser-real-results.json'), JSON.stringify({ status: 'PASS',
    scope: 'Shared UI, real local WASM model, actual FastAPI HTTP and disposable PostgreSQL; synthetic auth/catalogue; cached public weights served unchanged; no provider/LIVE', cases, calls, errors }, null, 2))
} catch (error) {
  if (page && !page.isClosed()) await page.screenshot({ path: path.join(out, 'image-domain-failure.png'), fullPage: true })
  await fs.writeFile(path.join(out, 'browser-real-results.json'), JSON.stringify({ status: 'FAIL', error: error.message, cases, calls, errors }, null, 2))
  throw error
} finally { await browser.close(); await vite.close() }
