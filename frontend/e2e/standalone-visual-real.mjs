import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { chromium, devices } from 'playwright'
import { MODEL_URL } from '../src/utils/localImageModel.js'

const run = promisify(execFile)
const [container, out] = process.argv.slice(2)
assert(/^flower-marketplace-pg-[a-f0-9]+-tests$/u.test(container))
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const cached = 'C:/AI-FLOWER.tmp/live-ux-ai-upgrade'
const catalog = JSON.parse(await fs.readFile(path.join(out, 'browser-public-input.json'), 'utf8')).catalog
const sample = path.join(cached, 'catalog-images', catalog[0].file)
const dataset = JSON.parse(await fs.readFile(path.join(root, '../output/marketplace-upgrade/image-domain/manifest.json'), 'utf8')).rows
const vectors = []
const outOfDomain = dataset.find(row => row.split === 'holdout' && row.expected_domain === 'OUT_OF_DOMAIN' && row.category === 'Car')
assert(outOfDomain)
process.env.VITE_COMMERCIAL_LIVE = 'true'
process.env.VITE_ACADEMIC_DEMO = 'false'
const { createServer } = await import('vite')
const vite = await createServer({ root, server: { host: '127.0.0.1', port: 0 }, logLevel: 'error' })
await vite.listen()
const origin = `http://127.0.0.1:${vite.httpServer.address().port}`
const tokenScript = "import os,psycopg;from types import SimpleNamespace;from app.auth import create_token;c=psycopg.connect(os.environ['IMAGE_VECTOR_POSTGRES_URL']);i,r,v=c.execute('SELECT id,role,session_version FROM users WHERE id=3').fetchone();print(create_token(SimpleNamespace(id=i,role=r,session_version=v)))"
const token = (await run('docker', ['exec', container, 'python', '-c', tokenScript])).stdout.trim()
const bridge = "import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=30);c.request(r['method'],r['path'],body=base64.b64decode(r['body']),headers=r['headers']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const calls = [], cases = [], errors = [], navigations = []
const apiPath = '/api/v1/catalog/image-search'
let browser, page
let holdResponse, releaseResponse
let held = false
const last = () => calls.at(-1)

async function attach(context, customer) {
  if (customer) await context.addCookies([{ name: 'test_cookie_probe', value: 'browser_fixture',
    url: origin + '/', httpOnly: true, sameSite: 'Strict' }])
  page = await context.newPage()
  page.setDefaultTimeout(24000)
  page.on('pageerror', error => errors.push(error.message))
  page.on('framenavigated', frame => { if (frame === page.mainFrame()) navigations.push(new URL(frame.url()).pathname) })
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url())
    if (req.url() === MODEL_URL) return route.fulfill({ path: path.join(cached, 'siglip2-model/vision_model_q4.onnx'), contentType: 'application/octet-stream' })
    if (url.origin !== origin) return route.abort()
    if (url.pathname.startsWith('/media/')) {
      const hit = /^\/media\/([1-4])/u.exec(url.pathname)
      return hit ? route.fulfill({ path: path.join(cached, 'catalog-images', catalog[Number(hit[1])-1].file) }) : route.abort()
    }
    if (!url.pathname.startsWith('/api/')) return route.continue()
    assert(req.method() === 'GET' || url.pathname === apiPath)
    const headers = await req.allHeaders()
    if (customer && url.pathname === '/api/v1/auth/me') assert(headers.cookie?.includes('test_cookie_probe=browser_fixture'))
    if (customer && url.pathname !== apiPath) headers.cookie = `__Host-ai_flower_session=${token}`
    if (url.pathname === apiPath) {
      assert(!headers.cookie)
      assert(!headers.authorization)
      assert(!headers['x-ai-flower-session'])
    }
    const message = { method: req.method(), path: url.pathname + url.search, headers, body: Buffer.from(req.postDataBuffer() || []).toString('base64') }
    const response = JSON.parse((await run('docker', ['exec', container, 'python', '-c', bridge, JSON.stringify(message)], { maxBuffer: 12000000 })).stdout)
    const body = Buffer.from(response.body, 'base64')
    if (url.pathname === apiPath) {
      const request = req.postDataJSON()
      assert.equal(request.local_embedding.length, 768)
      vectors.push(request.local_embedding)
      assert.deepEqual(Object.keys(request).sort(), ['local_embedding','local_image_sha256','local_model'])
      const data = JSON.parse(body.toString('utf8'))
      calls.push({ status: response.status, sha: request.local_image_sha256,
        result: data.vision_status, ids: data.products?.map(p => p.id), shops: data.products?.map(p => p.shop_id) })
    }
    const replyHeaders = { ...response.headers }
    for (const key of Object.keys(replyHeaders)) {
      if (['content-length','transfer-encoding','connection'].includes(key.toLowerCase())) delete replyHeaders[key]
    }
    const delayed = url.pathname === apiPath && holdResponse
    if (delayed) {
      holdResponse = false
      held = true
      await new Promise(resolve => { releaseResponse = resolve })
    }
    try { await route.fulfill({ status: response.status, headers: replyHeaders, body }) }
    catch (error) { if (!delayed) throw error }
  })
  return page
}

const resultsHeading = () => page.getByRole('heading', { name: 'Kết quả tìm sản phẩm', exact: true })
const backToPhoto = () => page.getByRole('button', { name: 'Quay lại ảnh', exact: true }).click()
const loadFile = async file => {
  if (await resultsHeading().isVisible()) await backToPhoto()
  const trigger = page.getByRole('button', { name: /^(Chọn ảnh|Thay ảnh)$/u })
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), trigger.click()])
  await chooser.setFiles(file)
  await page.locator('.vsPhoto .vsImageSearch:enabled').waitFor()
}
const searchButton = () => page.getByRole('button', { name: 'Tìm sản phẩm', exact: true })
async function search(expectRequest = true, click = () => searchButton().click()) {
  if (expectRequest) {
    await Promise.all([
      page.waitForResponse(reply => new URL(reply.url()).pathname === apiPath && reply.request().method() === 'POST'),
      click(),
    ])
  } else {
    await click()
  }
  await resultsHeading().waitFor()
  assert.equal(await page.locator('.vsWork').isVisible(), false)
  await page.getByRole('button', { name: 'Dừng tìm', exact: true }).waitFor({ state: 'hidden' })
}
try {
  browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' })
  const mobile = await browser.newContext({ ...devices['Pixel 7'], viewport: { width: 390, height: 844 }, reducedMotion: 'reduce' })
  await attach(mobile, false)
  await page.addInitScript(() => {
    const media = navigator.mediaDevices
    window.cameraRequests = 0
    window.cameraTracks = []
    media.enumerateDevices = async () => [
      { kind: 'videoinput', deviceId: 'fixture-rear' },
      { kind: 'videoinput', deviceId: 'fixture-front' },
    ]
    media.getUserMedia = async options => {
      window.cameraRequests += 1
      if (window.cameraError) throw new DOMException('', window.cameraError)
      window.cameraConstraints = options
      const canvas = document.createElement('canvas')
      canvas.width = 640
      canvas.height = 480
      const context = canvas.getContext('2d')
      const stream = canvas.captureStream(10)
      const track = stream.getVideoTracks()[0]
      track.getSettings = () => ({ deviceId: options.video.deviceId?.exact ?? 'fixture-rear' })
      window.cameraTracks.push(track)
      const paint = setInterval(() => {
        if (track.readyState !== 'live') { clearInterval(paint); return }
        context.fillStyle = 'darkgreen'
        context.fillRect(0, 0, 640, 480)
        context.fillStyle = 'lightpink'
        context.fillRect(160, 120, 320, 240)
      }, 100)
      return stream
    }
  })
  await page.goto(origin)
  const cameraLink = page.locator('.homeCatalogSearch').getByRole('link', { name: 'Tìm bằng hình ảnh', exact: true })
  await page.evaluate(() => document.fonts.ready)
  await cameraLink.tap()
  await page.waitForURL(url => url.pathname === '/image-search', { waitUntil: 'commit' })
  assert.equal(await page.evaluate(() => window.cameraRequests), 0)
  cases.push('Guest camera entry uses standalone route without requesting permission')
  await page.getByRole('button', { name: 'Mở camera', exact: true }).click()
  await page.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('.vsVideo')?.videoWidth > 0)
  assert.equal(await page.evaluate(() => window.cameraConstraints.video.facingMode.ideal), 'environment')
  await page.getByRole('button', { name: 'Đổi camera', exact: true }).click()
  await page.waitForFunction(() => window.cameraTracks.length === 2 &&
    document.querySelector('.vsVideo')?.srcObject?.getVideoTracks()[0] === window.cameraTracks[1])
  assert.deepEqual(await page.evaluate(() => [
    window.cameraConstraints.video.deviceId.exact, window.cameraTracks[0].readyState,
  ]), ['fixture-front', 'ended'])
  await page.waitForFunction(() => document.querySelector('.vsVideo')?.videoWidth > 0)
  await page.getByRole('button', { name: 'Chụp ảnh', exact: true }).click()
  await page.locator('canvas.vsPreview').waitFor()
  const preview = page.locator('canvas.vsPreview')
  await page.waitForFunction(() => document.querySelector('canvas.vsPreview')?.width !== 300)
  const capturedPreview = await preview.evaluate(canvas => canvas.toDataURL())
  assert.equal(await page.evaluate(() => window.cameraTracks[1].readyState), 'ended')
  for (const errorName of ['NotAllowedError', 'NotFoundError']) {
    await page.evaluate(value => { window.cameraError = value }, errorName)
    await page.getByRole('button', { name: 'Chụp lại', exact: true }).click()
    await page.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
    await page.getByText(/Trình duyệt chưa cho phép|Không mở được camera/u).waitFor()
    await page.getByRole('button', { name: 'Chọn ảnh', exact: true }).waitFor()
    await page.getByRole('button', { name: 'Đóng camera', exact: true }).click()
    await page.waitForFunction(expected => document.querySelector('canvas.vsPreview')?.toDataURL() === expected, capturedPreview)
  }
  cases.push('Simulated camera capture stops its tracks, denied and missing camera expose file fallback')
  await page.evaluate(() => { window.cameraError = null })
  await page.getByRole('button', { name: 'Chụp lại', exact: true }).click()
  await page.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('.vsVideo')?.videoWidth > 0)
  await page.getByRole('link', { name: 'Khám phá hoa', exact: true }).click()
  await page.waitForURL(url => url.pathname === '/search')
  await page.waitForFunction(() => window.cameraTracks.at(-1)?.readyState === 'ended')
  await page.goBack()
  await page.waitForURL(url => url.pathname === '/image-search', { waitUntil: 'commit' })
  await page.getByRole('button', { name: 'Mở camera', exact: true }).waitFor()
  cases.push('Rear preference and selected camera switch release the prior track, route unmount stops remaining stream')
  await loadFile(sample)
  await search()
  assert.equal(last().result, 'EXACT_MATCH')
  assert.deepEqual(last().ids, [1,5])
  assert.deepEqual(last().shops, [1,2])
  const originalHash = last().sha
  await page.locator('.vsResults').screenshot({ path: path.join(out, 'image-search-results-mobile.png'), scale: 'css' })
  await backToPhoto()
  for (const width of [320,360,390,768,1024,1440]) {
    await page.setViewportSize({ width, height: 900 })
    await page.evaluate(() => window.scrollTo(0, 0))
    assert(await page.evaluate(() => {
      const title = document.querySelector('.vsHeader h1').getBoundingClientRect()
      const intro = document.querySelector('.vsHeader p').getBoundingClientRect()
      return title.bottom <= intro.top + 1 && document.documentElement.scrollWidth <= innerWidth + 1
    }), `Overflow at ${width}`)
    await page.screenshot({ path: path.join(out, `standalone-${width}.png`), fullPage: true })
  }
  assert.equal(await page.getByRole('heading', { name: 'Chi tiết bạn muốn tìm' }).count(), 0)
  await page.setViewportSize({ width: 390, height: 844 })
  const narrowPhoto = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 48
    canvas.height = 240
    canvas.getContext('2d').fillRect(0, 0, canvas.width, canvas.height)
    return canvas.toDataURL('image/png').split(',')[1]
  })
  await loadFile({ name: 'narrow.png', mimeType: 'image/png', buffer: Buffer.from(narrowPhoto, 'base64') })
  await page.getByRole('button', { name: 'Chỉnh vùng ảnh', exact: true }).tap()
  assert(await searchButton().evaluate(button => {
    const rect = button.getBoundingClientRect()
    const wrapper = button.parentElement.getBoundingClientRect()
    return rect.height >= 44 && rect.width >= button.scrollWidth && rect.left >= wrapper.left && rect.right <= wrapper.right
  }), 'Search action must fit on narrow photos')
  await page.getByRole('button', { name: 'Hủy chỉnh', exact: true }).tap()
  await loadFile(sample)
  await page.getByRole('button', { name: 'Chỉnh vùng ảnh', exact: true }).tap()
  await page.getByRole('button', { name: 'Xoay 90°', exact: true }).tap()
  const corner = page.getByRole('button', { name: 'Kéo góc dưới phải', exact: true })
  await corner.scrollIntoViewIfNeeded()
  const grip = await corner.boundingBox()
  const source = await page.getByRole('img', { name: 'Ảnh gốc để chỉnh vùng' }).boundingBox()
  const cdp = await mobile.newCDPSession(page)
  let touchId = 0
  async function touchDrag(x, y, nextX, nextY) {
    const id = ++touchId
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y, id }] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: nextX, y: nextY, id }] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  }
  await touchDrag(grip.x + grip.width / 2, grip.y + grip.height / 2, source.x + 15, source.y + 15)
  const move = page.getByRole('button', { name: 'Di chuyển vùng ảnh', exact: true })
  await page.waitForFunction(() => {
    const bounds = document.querySelector('.vsCropMove')?.getBoundingClientRect()
    return bounds?.width >= 63 && bounds.width < 69 && bounds.height >= 63 && bounds.height < 69
  })
  const beforeMove = await move.boundingBox()
  const middleX = beforeMove.x + beforeMove.width / 2
  const middleY = beforeMove.y + beforeMove.height / 2
  await touchDrag(middleX, middleY, middleX + 22, middleY + 25)
  await page.waitForFunction(({ x, y }) => {
    const bounds = document.querySelector('.vsCropMove')?.getBoundingClientRect()
    return bounds?.x > x + 15 && bounds.y > y + 15
  }, { x: beforeMove.x, y: beforeMove.y })
  const resizedCorner = await corner.boundingBox()
  const rx = resizedCorner.x + resizedCorner.width / 2
  const ry = resizedCorner.y + resizedCorner.height / 2
  await touchDrag(rx, ry, rx + source.width * .46, ry + source.height * .5)
  await page.waitForFunction(() => document.querySelector('.vsCropMove')?.getBoundingClientRect().width > 130)
  assert.equal(await page.locator('.vsCropPhoto').getByRole('button', { name: 'Tìm sản phẩm', exact: true }).isVisible(), true)
  await page.locator('.vsSource').screenshot({ path: path.join(out, 'direct-crop-mobile.png'), scale: 'css' })
  const apply = page.getByRole('button', { name: 'Dùng vùng ảnh này', exact: true })
  await apply.scrollIntoViewIfNeeded()
  const hit = await apply.boundingBox()
  const confirmX = hit.x + hit.width / 2
  const confirmY = hit.y + hit.height / 2
  const previousRequests = calls.length
  await touchDrag(confirmX, confirmY, confirmX, hit.y - 24)
  assert.equal(await apply.isVisible(), true)
  assert.equal(calls.length, previousRequests)
  // The outside swipe may have scrolled the page. Resolve the button again before tapping.
  await apply.scrollIntoViewIfNeeded()
  const inside = await apply.evaluate(button => {
    const { x, y, width, height } = button.getBoundingClientRect()
    const point = { x: x + width / 2, y: y + height / 2 }
    return { ...point, hit: button.contains(document.elementFromPoint(point.x, point.y)) }
  })
  assert(inside.hit)
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [
    { x: inside.x, y: inside.y, id: ++touchId },
  ] })
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await page.getByRole('button', { name: 'Chỉnh vùng ảnh', exact: true }).waitFor()
  await cdp.detach()
  assert.equal(calls.length, previousRequests)
  await page.getByRole('button', { name: 'Chỉnh vùng ảnh', exact: true }).tap()
  const searchOnCrop = page.locator('.vsCropPhoto').getByRole('button', { name: 'Tìm sản phẩm', exact: true })
  await search(true, () => searchOnCrop.tap())
  assert.equal(last().result, 'NO_MATCH')
  assert.deepEqual(last().ids, [])
  assert.notEqual(last().sha, originalHash)
  assert(vectors[0].some((value, index) => Math.abs(value - vectors[1][index]) > .0001))
  cases.push('Actual model/PG exact match returns two Shops from an image-only request. Touch crop can shrink and move, then start search on the photo and show a separate results view with the cropped digest.')
  await loadFile(outOfDomain.path)
  await search()
  assert.equal(last().result, 'OUT_OF_DOMAIN')
  assert.deepEqual(last().ids, [])
  const beforeBlank = calls.length
  const blank = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 150
    return canvas.toDataURL('image/png').split(',')[1]
  })
  await loadFile({ name: 'blur.png', mimeType: 'image/png', buffer: Buffer.from(blank,'base64') })
  await search(false)
  await page.getByText(/Ảnh chưa đủ rõ/u).waitFor()
  assert.equal(calls.length, beforeBlank)
  await loadFile(sample)
  holdResponse = true
  await searchButton().click()
  for (let attempts = 0; !held && attempts < 120; attempts++) await page.waitForTimeout(100)
  assert(held)
  await loadFile(outOfDomain.path)
  releaseResponse()
  await page.waitForFunction(() => !document.querySelector('.vsGrid .productCard'))
  await page.getByRole('link', { name: 'Khám phá hoa', exact: true }).click()
  const text = page.getByRole('combobox', { name: 'Từ khóa tìm kiếm', exact: true })
  await text.fill('mẫu hoa')
  await text.press('Enter')
  await page.waitForURL(url => url.pathname === '/search' && url.searchParams.get('q') === 'mẫu hoa')
  cases.push('Clear OOD, local low quality, stale response cancellation, and text search remain distinct')
  await mobile.close()
  await browser.close()

  const edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
  await fs.access(edge)
  browser = await chromium.launch({ executablePath: edge })
  const desktop = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  await attach(desktop, true)
  const auth = page.waitForResponse(response => response.url().endsWith('/auth/me') && response.status() === 200)
  await page.goto(origin + '/image-search')
  await auth
  await page.waitForFunction(() => Boolean(localStorage.getItem('flowerai_browser_session')))
  await loadFile(sample)
  await search()
  assert.deepEqual(last().ids, [1,5])
  await page.getByRole('button', { name: 'Nhờ AI tư vấn thêm', exact: true }).click()
  await page.waitForURL('**/ai')
  await page.getByText('Các mẫu đã chọn từ tìm kiếm ảnh', { exact: true }).waitFor()
  cases.push('Edge Customer opens Assistant only by explicit action with catalog references')
  assert.deepEqual(errors, [])
  await fs.writeFile(path.join(out, 'standalone-results.json'), JSON.stringify({ status: 'PASS', cases, calls, errors, device: 'Simulated camera via canvas MediaStream, Chrome mobile emulation, Edge desktop. No hardware qualification.' }, null, 2))
} catch (error) {
  releaseResponse?.()
  if (page && !page.isClosed()) await page.screenshot({ path: path.join(out, 'standalone-failure.png'), fullPage: true })
  await fs.writeFile(path.join(out, 'standalone-results.json'), JSON.stringify({ status: 'FAIL', message: error.message, cases, calls, errors, navigations }, null, 2))
  throw error
} finally {
  await browser?.close()
  await vite.close()
}
