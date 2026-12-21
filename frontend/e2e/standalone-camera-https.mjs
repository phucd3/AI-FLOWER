import assert from 'node:assert/strict'
import { execFile, spawnSync } from 'node:child_process'
import { createHash, randomBytes, randomUUID } from 'node:crypto'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { request as httpsRequest } from 'node:https'
import { isIPv4 } from 'node:net'
import { networkInterfaces, tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { chromium } from 'playwright'

const exec = promisify(execFile)
const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const output = path.resolve(process.argv[2])
const evidenceRoot = path.resolve(frontend, '../output/marketplace-upgrade')
assert(output.startsWith(evidenceRoot + path.sep), 'Use a new evidence directory under output/marketplace-upgrade')
const mode = process.argv[3]
const browserName = process.env.FLOWER_CAMERA_BROWSER || 'chrome'
const browsers = {
  chrome: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  edge: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
}
assert(Object.hasOwn(browsers, browserName))
const lan = ['--serve-lan', '--check-lan'].includes(mode)
const manual = ['--serve', '--serve-lan'].includes(mode)
const authOnly = ['--check-auth', '--check-lan'].includes(mode)
assert(process.argv.length === (lan ? 5 : mode ? 4 : 3) && (!mode || manual || authOnly),
'Usage: node standalone-camera-https.mjs <evidence-dir> [--serve | --check-auth | --serve-lan PRIVATE_IPV4 | --check-lan PRIVATE_IPV4]')
const bindAddress = lan ? process.argv[4] : '127.0.0.1'
if (lan) {
  assert(isIPv4(bindAddress) && /^(?:10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)/u.test(bindAddress),
    'Provide an explicit RFC 1918 address of this computer.')
  assert(Object.values(networkInterfaces()).flat().some(row => row.address === bindAddress && !row.internal),
    'This address is not assigned to a local network interface.')
}
const protectedOrigin = lan || authOnly
const siteHost = lan ? bindAddress : 'localhost'
await mkdir(output, { recursive: false })
const work = await mkdtemp(path.join(tmpdir(), 'aiflower-camera-https-'))
const id = randomUUID().replaceAll('-', '')
const name = `aiflower-https-camera-test-${id}`
const image = 'ghcr.io/phucd3/ai-flower-demo-frontend@sha256:c8f02d38244edac97a57a0e2e8ef6569de226bc404b572e630b45467d8fcebaf'
const receipt = {
  status: 'FAIL', image, scope: 'Isolated HTTPS camera fixture with a Commercial TEST frontend build and read-only API stubs.',
  listen: lan ? 'authenticated_private_interface' : 'loopback',
  source: {}, browser: null, checks: {},
}
const sha256 = (data) => createHash('sha256').update(data).digest('hex')
let containerStarted = false
let containerAttempted = false
let browser
let password
let authorization

function getFromTest(origin, pathname, ca, method = 'GET', credentials = authorization) {
  return new Promise((resolve, reject) => {
    const headers = credentials ? { Authorization: credentials } : undefined
    const request = httpsRequest(origin + pathname, { ca, family: 4, agent: false, timeout: 4000, method, headers }, (response) => {
      try {
        const cert = response.socket.getPeerX509Certificate()
        assert(cert, 'Fresh HTTPS connection must present a peer certificate')
        const result = {
          authorized: response.socket.authorized,
          tlsVersion: response.socket.getProtocol(),
          spki: createHash('sha256').update(cert.publicKey.export({ type: 'spki', format: 'der' })).digest('base64'),
          status: response.statusCode, headers: response.headers,
        }
        response.resume()
        response.once('end', () => resolve(result))
      } catch (error) {
        response.destroy()
        reject(error)
      }
    })
    request.once('timeout', () => request.destroy(new Error('HTTPS TEST request timed out')))
    request.once('error', reject)
    request.end()
  })
}

async function provision() {
  receipt.source.head = (await exec('git', ['rev-parse', 'HEAD'], { cwd: frontend })).stdout.trim()
  const source = await readFile(path.join(frontend, 'Caddyfile'), 'utf8')
  const baseline = 'http://:{$PORT:8080} {'
  assert(source.startsWith('{\n') || source.startsWith('{\r\n'))
  assert(source.includes(baseline) && source.includes('remote_ip 127.0.0.1 ::1'))
  let authentication = ''
  if (protectedOrigin) {
    password = randomBytes(24).toString('base64url')
    authorization = 'Basic ' + Buffer.from('camera-test:' + password).toString('base64')
    const hashed = spawnSync('docker', ['run', '--rm', '-i', '--network', 'none', '--pull=never',
      '--entrypoint', 'caddy', image, 'hash-password', '--algorithm', 'bcrypt'], {
      input: password + '\n', timeout: 20000, encoding: 'utf8',
    })
    assert.equal(hashed.status, 0, 'Could not prepare isolated TEST authentication.')
    const hash = hashed.stdout.trim()
    assert.match(hash, /^\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53}$/u)
    authentication = `basic_auth {
      camera-test ${hash}
    }`
  }
  // The inner listener and its camera policy remain available only to the
  // TEST proxy. The outer endpoint cannot reach any application Backend.
  const config = source.replace('auto_https off', 'auto_https disable_redirects')
    .replace(/^\{\r?\n/u, `{\n\tdefault_sni ${siteHost}\n`)
    .replace(baseline, 'http://:18080 {\n\tbind 127.0.0.1') + `

https://${siteHost}:18443 {
  tls internal
  @notRead not method GET HEAD
  route {
    respond @notRead 405
    ${authentication}
    header >Content-Security-Policy "connect-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'self'"
    handle /api/v1/auth/me {
      header Content-Type application/json
      respond "{}" 401
    }
    handle /api/* {
      header Content-Type application/json
      respond "[]" 200
    }
    handle {
      reverse_proxy 127.0.0.1:18080 {
        header_up Host localhost
        header_up -Authorization
        header_up -Cookie
      }
    }
  }
}
`
  receipt.source.caddyfileSha256 = sha256(source)
  receipt.source.fixtureCaddyfileSha256 = sha256(config)
  const fixtureCaddyfile = path.join(work, 'Caddyfile')
  const dist = path.join(work, 'dist')
  await writeFile(fixtureCaddyfile, config)
  const env = Object.fromEntries(['PATH', 'SYSTEMROOT', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP']
    .map(key => [key, process.env[key]]).filter(([, value]) => value))
  const build = await exec(process.execPath, [path.join(frontend, 'node_modules/vite/bin/vite.js'),
    'build', '--outDir', dist], {
    cwd: frontend, timeout: 120000, env: { ...env, VITE_API_BASE: '/api/v1', VITE_COMMERCIAL_LIVE: 'true', VITE_ACADEMIC_DEMO: 'false' },
    maxBuffer: 4000000,
  })
  await writeFile(path.join(output, 'build.log'), build.stdout + build.stderr)
  receipt.source.builtIndexSha256 = sha256(await readFile(path.join(dist, 'index.html')))
  containerAttempted = true
  await exec('docker', ['run', '-d', '--pull=never', '--network', 'bridge', '--name', name,
    '--label', `ai-flower.camera-https=${id}`, '--publish', `${bindAddress}::18443/tcp`,
    '--env', 'BACKEND_UPSTREAM=127.0.0.1:18188',
    '--env', 'COMMERCIAL_BUILD=true', '--env', 'VISUAL_SEARCH_LOOPBACK_CAMERA_TEST=true',
    '--mount', `type=bind,source=${fixtureCaddyfile},target=/etc/caddy/Caddyfile,readonly`,
    '--mount', `type=bind,source=${dist},target=/srv,readonly`,
    image, 'timeout', '-s', 'TERM', '1860', 'caddy', 'run', '--config', '/etc/caddy/Caddyfile', '--adapter', 'caddyfile'])
  containerStarted = true
  const binding = (await exec('docker', ['port', name, '18443/tcp'])).stdout.trim()
  const [host, port, ...rest] = binding.split(':')
  assert(host === bindAddress && /^\d+$/u.test(port) && !rest.length)
  const origin = `https://${siteHost}:${port}`
  receipt.target = origin
  for (let attempt = 0; attempt < 15; attempt++) {
    try {
      const { stdout: ca } = await exec('docker', ['exec', name, 'cat', '/data/caddy/pki/authorities/local/root.crt'])
      const response = await getFromTest(origin, '/frontend-health', ca)
      assert.equal(response.status, 200)
      assert.equal(response.authorized, true)
      return { origin, ca, keyPin: response.spki }
    } catch (error) {
      if (attempt === 14) throw error
      await new Promise(resolve => setTimeout(resolve, 250))
    }
  }
}

async function checkTLS({ origin, ca }) {
  if (protectedOrigin) {
    const denied = await getFromTest(origin, '/image-search', ca, 'GET', null)
    assert.equal(denied.status, 401)
    assert.match(denied.headers['www-authenticate'], /^Basic /u)
    const wrong = 'Basic ' + Buffer.from('camera-test:wrong-test-password').toString('base64')
    assert.equal((await getFromTest(origin, '/image-search', ca, 'GET', wrong)).status, 401)
    assert.equal((await getFromTest(origin, '/api/v1/ai/capabilities', ca, 'GET', null)).status, 401)
    receipt.checks.authentication = { missingCredentials: 401, incorrectCredentials: 401, guestApiMissingCredentials: 401 }
  }
  const results = await Promise.all(['/image-search', '/image-search/', '/image-search/unregistered'].map(async (route) => {
    const response = await getFromTest(origin, route, ca)
    assert.equal(response.authorized, true)
    assert.equal(response.status, route.endsWith('unregistered') ? 404 : 200)
    assert.equal(response.headers['permissions-policy'], 'geolocation=(self), camera=(self), microphone=()')
    assert.equal(response.headers['x-frame-options'], 'DENY')
    assert.equal(response.headers['x-robots-tag'], 'noindex, nofollow')
    assert.equal(response.headers['cache-control'], 'no-store')
    return { route, status: response.status, protocol: response.tlsVersion, verifiedTestCA: true }
  }))
  receipt.checks.network = results
  if (protectedOrigin) receipt.checks.authentication.acceptedCredentialsCameraPageStatus = results[0].status
  const posts = await Promise.all(['/api/v1/auth/me', '/api/v1/catalog/image-search', '/image-search'].map(async route => {
    const response = await getFromTest(origin, route, ca, 'POST')
    assert.equal(response.authorized, true)
    assert.equal(response.status, 405)
    return { route, status: response.status }
  }))
  receipt.checks.writeMethodDenials = posts
}

async function createCameraFixture() {
  const video = path.join(work, 'synthetic-camera.y4m')
  const frame = Buffer.alloc(320 * 240 * 3 / 2, 128)
  for (let y = 0; y < 240; y++) {
    const width = y < 70 ? 112 : 42
    frame.fill(165, y * 320, y * 320 + width)
  }
  await writeFile(video, Buffer.concat([
    Buffer.from('YUV4MPEG2 W320 H240 F15:1 Ip A1:1 C420jpeg\n'),
    ...Array.from({ length: 8 }, () => [Buffer.from('FRAME\n'), frame]).flat(),
  ]))
  return video
}

async function verifyBrowser({ origin, keyPin }) {
  const virtualCamera = await createCameraFixture()
  browser = await chromium.launch({
    executablePath: browsers[browserName],
    args: [`--ignore-certificate-errors-spki-list=${keyPin}`, '--use-fake-device-for-media-stream',
      '--use-fake-ui-for-media-stream', `--use-file-for-fake-video-capture=${virtualCamera}`],
  })
  receipt.browser = browser.version()
  receipt.browserName = browserName
  const page = await browser.newPage({ reducedMotion: 'reduce' })
  await page.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort())
  const login = await page.goto(origin + '/login')
  const loginFormVisible = await page.locator('input[type="password"]').first().waitFor({ timeout: 7000 })
    .then(() => true, () => false)
  receipt.checks.coldLogin = { status: login?.status(), loginFormVisible, credentialsSubmitted: false }
  if (!loginFormVisible) receipt.checks.coldLogin.dom = await page.evaluate(() => ({
    readyState: document.readyState, rootChildren: document.getElementById('root')?.childElementCount ?? null,
    passwordInputs: document.querySelectorAll('input[type="password"]').length,
  }))
  await page.addInitScript(() => {
    const getUserMedia = navigator.mediaDevices?.getUserMedia.bind(navigator.mediaDevices)
    if (!getUserMedia) return
    window.cameraTestCalls = 0
    navigator.mediaDevices.getUserMedia = async (options) => {
      window.cameraTestCalls++
      const stream = await getUserMedia(options)
      window.cameraTestTrack = stream.getVideoTracks()[0]
      return stream
    }
  })
  await page.goto(origin + '/')
  const [response] = await Promise.all([
    page.waitForResponse(reply => reply.url() === origin + '/image-search' && reply.request().isNavigationRequest()),
    page.getByRole('link', { name: 'Tìm bằng hình ảnh', exact: true }).click(),
  ])
  assert.equal(response.status(), 200)
  await page.getByRole('heading', { name: 'Tìm hoa bằng ảnh', exact: true }).waitFor()
  assert.deepEqual(await page.evaluate(() => [window.isSecureContext, window.cameraTestCalls,
    document.featurePolicy.allowsFeature('camera'), document.featurePolicy.allowsFeature('microphone')]), [true, 0, true, false])
  await page.evaluate(() => {
    const media = navigator.mediaDevices
    window.fixtureOpenCamera = media.getUserMedia
    media.getUserMedia = () => Promise.reject(new DOMException('Camera fixture refused permission', 'NotAllowedError'))
  })
  await page.getByRole('button', { name: 'Mở camera', exact: true }).click()
  await page.getByRole('button', { name: 'Chụp bằng camera điện thoại', exact: true }).waitFor({ state: 'hidden' })
  await page.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  await page.getByText('Trình duyệt chưa cho phép dùng camera. Hãy chọn ảnh từ thiết bị.', { exact: true }).waitFor()
  await page.getByText('Mở quyền Camera cho trang này trong cài đặt trình duyệt, rồi thử mở lại camera.', { exact: true }).waitFor()
  const chooser = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: 'Chọn ảnh', exact: true }).click()
  await (await chooser).setFiles([])
  await page.evaluate(() => { navigator.mediaDevices.getUserMedia = window.fixtureOpenCamera })
  await page.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('video.vsVideo')?.videoWidth === 320)
  await page.getByRole('button', { name: 'Chụp ảnh', exact: true }).click()
  const edit = page.getByRole('button', { name: 'Chỉnh vùng ảnh', exact: true })
  const preview = edit.locator('canvas')
  await preview.waitFor()
  assert.deepEqual(await preview.evaluate(canvas => [canvas.width, canvas.height]), [320, 240])
  assert.equal(await page.evaluate(() => window.cameraTestTrack.readyState), 'ended')
  assert.equal(await page.getByRole('heading', { name: 'Chi tiết bạn muốn tìm' }).count(), 0)
  for (const width of [320, 360, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 840 })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Preview overflow at ${width}`)
  }
  await edit.click()
  for (const width of [320, 360, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 840 })
    const apply = page.getByRole('button', { name: 'Dùng vùng ảnh này', exact: true })
    await apply.scrollIntoViewIfNeeded()
    assert(await apply.evaluate(button => {
      const bounds = button.getBoundingClientRect()
      return bounds.left >= 0 && bounds.right <= innerWidth + 1
        && button.contains(document.elementFromPoint(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2))
    }), `Confirm crop unreachable at ${width}`)
  }
  await page.getByRole('button', { name: 'Xoay 90°', exact: true }).click()
  const source = page.getByRole('img', { name: 'Ảnh gốc để chỉnh vùng', exact: true })
  assert.deepEqual(await source.evaluate(canvas => [canvas.width, canvas.height]), [240, 320])
  const stage = await source.boundingBox()
  const corner = page.getByRole('button', { name: 'Kéo góc dưới phải' })
  const originHandle = await corner.boundingBox()
  const cornerX = originHandle.x + originHandle.width / 2
  const cornerY = originHandle.y + originHandle.height / 2
  await page.mouse.move(cornerX, cornerY)
  await page.mouse.down()
  await page.mouse.move(cornerX - stage.width / 2, cornerY - stage.height / 2, { steps: 6 })
  await page.mouse.up()
  const move = page.getByRole('button', { name: 'Di chuyển vùng ảnh' })
  await move.press('ArrowRight')
  assert.equal(await page.getByRole('slider').count(), 0)
  await page.getByRole('button', { name: 'Dùng vùng ảnh này', exact: true }).click()
  assert.deepEqual(await preview.evaluate(canvas => [canvas.width, canvas.height]), [120, 160])
  const confirmed = await preview.evaluate(canvas => canvas.toDataURL())
  await edit.click()
  await page.getByRole('button', { name: 'Khôi phục ảnh gốc' }).click()
  await page.getByRole('button', { name: 'Hủy chỉnh' }).click()
  assert.equal(await preview.evaluate(canvas => canvas.toDataURL()), confirmed)
  await page.screenshot({ path: path.join(output, 'crop-desktop.png') })
  await page.getByRole('button', { name: 'Chụp lại', exact: true }).click()
  await page.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('video.vsVideo')?.videoWidth === 320)
  await page.getByRole('button', { name: 'Đóng camera', exact: true }).click()
  assert.equal(await page.evaluate(() => window.cameraTestTrack.readyState), 'ended')
  const exifJpeg = await page.evaluate(async () => {
    const canvas = document.createElement('canvas')
    canvas.width = 240
    canvas.height = 160
    const ctx = canvas.getContext('2d')
    for (const [color, x, y] of [['#ff0000', 0, 0], ['#00ff00', 120, 0], ['#0000ff', 0, 80], ['#ffff00', 120, 80]]) {
      ctx.fillStyle = color
      ctx.fillRect(x, y, 120, 80)
    }
    return Array.from(new Uint8Array(await (await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 1))).arrayBuffer()))
  })
  const orientation6 = Buffer.from('ffe1002245786966000049492a0008000000010012010300010000000600000000000000', 'hex')
  await page.locator('.vsSource input[type=file]').first().setInputFiles({
    name: 'orientation-6.jpg', mimeType: 'image/jpeg',
    buffer: Buffer.concat([Buffer.from(exifJpeg.slice(0, 2)), orientation6, Buffer.from(exifJpeg.slice(2))]),
  })
  await page.waitForFunction(() => document.querySelector('.vsPreviewButton canvas')?.width === 160)
  const pixels = canvas => {
    const ctx = canvas.getContext('2d')
    return [Array.from(ctx.getImageData(30, 40, 1, 1).data.slice(0, 3)),
      Array.from(ctx.getImageData(canvas.width - 30, 40, 1, 1).data.slice(0, 3))]
  }
  const [blue, red] = await preview.evaluate(pixels)
  assert(blue[2] > 220 && blue[0] < 25 && red[0] > 220 && red[2] < 25)
  await edit.click()
  const exifSource = page.getByRole('img', { name: 'Ảnh gốc để chỉnh vùng', exact: true })
  const exifCorner = await page.getByRole('button', { name: 'Kéo góc dưới phải' }).boundingBox()
  const exifBounds = await exifSource.boundingBox()
  await page.mouse.move(exifCorner.x + exifCorner.width / 2, exifCorner.y + exifCorner.height / 2)
  await page.mouse.down()
  await page.mouse.move(exifCorner.x + exifCorner.width / 2 - exifBounds.width / 2,
    exifCorner.y + exifCorner.height / 2 - exifBounds.height / 2, { steps: 5 })
  await page.mouse.up()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: 'Xoay 90°', exact: true }).click()
  await page.getByRole('button', { name: 'Dùng vùng ảnh này', exact: true }).click()
  assert.deepEqual(await preview.evaluate(canvas => [canvas.width, canvas.height]), [120, 80])
  const rotated = await preview.evaluate(canvas => Array.from(canvas.getContext('2d').getImageData(60, 40, 1, 1).data.slice(0, 3)))
  assert(rotated[2] > 220 && rotated[0] < 25)
  receipt.checks.exif = { orientation: 6, clockWiseRotationAfterCrop: true, resizePreservedCrop: true, pixelVerified: true }
  receipt.checks.viewports = [320, 360, 390, 768, 1024, 1440]
  receipt.checks.virtualCamera = { secureContext: true, noRequestBeforeConsent: true, simulatedPermissionDenied: true,
    desktopNativeCaptureHidden: true, fullDocumentNavigation: true, pickerFallback: true,
    previewPixels: [320, 240], captureEndedStream: true, rotationPixels: [240, 320],
    cropPixels: [120, 160], directDrag: true, keyboardMove: true, cancelPreservesCrop: true, imageOnlyForm: true, closeEndedStream: true, physicalHardware: false }
}

try {
  const test = await provision()
  await checkTLS(test)
  if (manual) {
    receipt.status = 'HTTPS_READY_HARDWARE_PENDING'
    await writeFile(path.join(output, 'test-ca-public.crt'), test.ca)
    console.log(JSON.stringify({ url: test.origin + '/image-search', chromeLeafSPKI: test.keyPin,
      sessionDurationMinutes: 30, scope: lan ? 'Private interface, authenticated, read-only' : 'Loopback, read-only',
      ...(lan ? { user: 'camera-test', password } : {}) }))
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, 30 * 60 * 1000)
      for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => { clearTimeout(timer); resolve() })
    })
  } else if (authOnly) {
    receipt.status = 'PASS'
  } else {
    await verifyBrowser(test)
    receipt.status = 'PASS'
  }
} catch (error) {
  receipt.error = error.message.split('\n')[0]
  if (containerStarted) {
    const logs = await exec('docker', ['logs', '--tail', '28', name]).catch(() => null)
    if (logs) await writeFile(path.join(output, 'caddy.log'), logs.stdout + logs.stderr)
  }
  throw error
} finally {
  const failures = []
  async function clean(resource, operation) {
    try { await operation() } catch { failures.push(resource) }
  }
  await clean('browser', async () => browser?.close())
  if (containerAttempted) await clean('container', async () => {
    const { stdout } = await exec('docker', ['ps', '-aq', '--filter', `name=^/${name}$`,
      '--filter', `label=ai-flower.camera-https=${id}`], { timeout: 10000 })
    const container = stdout.trim()
    if (container) {
      assert.match(container, /^[a-f0-9]{12,64}$/u)
      await exec('docker', ['rm', '-f', container], { timeout: 10000 })
    }
  })
  await clean('temporary_workspace', async () => {
    assert.equal(path.dirname(work), tmpdir())
    await rm(work, { recursive: true, force: true })
  })
  receipt.cleanedUp = failures.length === 0
  if (!receipt.cleanedUp) {
    receipt.cleanupFailures = failures
    receipt.status = 'FAIL'
    process.exitCode = 1
  }
  await writeFile(path.join(output, 'receipt.json'), JSON.stringify(receipt, null, 2) + '\n')
}
