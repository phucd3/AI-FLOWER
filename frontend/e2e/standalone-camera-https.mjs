import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { request as httpsRequest } from 'node:https'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { chromium } from 'playwright'

const exec = promisify(execFile)
const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const output = path.resolve(process.argv[2])
const evidenceRoot = path.resolve(frontend, '../output/marketplace-upgrade')
assert(output.startsWith(evidenceRoot + path.sep), 'Use a new evidence directory under output/marketplace-upgrade')
const manual = process.argv[3] === '--serve'
assert(process.argv.length === (manual ? 4 : 3), 'Usage: node standalone-camera-https.mjs <evidence-dir> [--serve]')
await mkdir(output, { recursive: false })
const work = await mkdtemp(path.join(tmpdir(), 'aiflower-camera-https-'))
const id = randomUUID().replaceAll('-', '')
const name = `aiflower-https-camera-test-${id}`
const image = 'ghcr.io/phucd3/ai-flower-demo-frontend@sha256:c8f02d38244edac97a57a0e2e8ef6569de226bc404b572e630b45467d8fcebaf'
const receipt = {
  status: 'FAIL', image, scope: 'Isolated loopback HTTPS, Commercial TEST frontend build, synthetic camera, read-only API stubs.',
  source: {}, browser: null, checks: {},
}
const sha256 = (data) => createHash('sha256').update(data).digest('hex')
let containerStarted = false
let browser

function getFromTest(origin, pathname, ca, method = 'GET') {
  return new Promise((resolve, reject) => {
    const request = httpsRequest(origin + pathname, { ca, family: 4, agent: false, timeout: 4000, method }, (response) => {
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
  // Keep the app's camera matcher intact on the inner listener. Only the test
  // TLS proxy can connect to it. The outer socket independently binds host loopback.
  const config = source.replace('auto_https off', 'auto_https disable_redirects')
    .replace(baseline, 'http://:18080 {\n\tbind 127.0.0.1') + `

https://localhost:18443 {
  tls internal
  @notRead not method GET HEAD
  route {
    respond @notRead 405
    handle /api/v1/auth/me {
      header Content-Type application/json
      respond "{}" 401
    }
    handle /api/* {
      header Content-Type application/json
      respond "[]" 200
    }
    handle {
      reverse_proxy 127.0.0.1:18080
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
  await exec('docker', ['run', '-d', '--pull=never', '--network', 'bridge', '--name', name,
    '--label', `ai-flower.camera-https=${id}`, '--publish', '127.0.0.1::18443/tcp',
    '--env', 'BACKEND_UPSTREAM=127.0.0.1:18188',
    '--env', 'COMMERCIAL_BUILD=true', '--env', 'VISUAL_SEARCH_LOOPBACK_CAMERA_TEST=true',
    '--mount', `type=bind,source=${fixtureCaddyfile},target=/etc/caddy/Caddyfile,readonly`,
    '--mount', `type=bind,source=${dist},target=/srv,readonly`,
    image, 'caddy', 'run', '--config', '/etc/caddy/Caddyfile', '--adapter', 'caddyfile'])
  containerStarted = true
  const binding = (await exec('docker', ['port', name, '18443/tcp'])).stdout.trim()
  assert.match(binding, /^127\.0\.0\.1:\d+$/u)
  const origin = `https://localhost:${binding.split(':')[1]}`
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
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    args: [`--ignore-certificate-errors-spki-list=${keyPin}`, '--use-fake-device-for-media-stream',
      '--use-fake-ui-for-media-stream', `--use-file-for-fake-video-capture=${virtualCamera}`],
  })
  receipt.browser = browser.version()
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
  const response = await page.goto(origin + '/image-search')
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
  await page.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  await page.getByText('Trình duyệt chưa cho phép dùng camera. Hãy chọn ảnh từ thiết bị.', { exact: true }).waitFor()
  const chooser = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: 'Chọn ảnh', exact: true }).click()
  await (await chooser).setFiles([])
  await page.evaluate(() => { navigator.mediaDevices.getUserMedia = window.fixtureOpenCamera })
  await page.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('video.vsVideo')?.videoWidth === 320)
  await page.getByRole('button', { name: 'Chụp ảnh', exact: true }).click()
  const preview = page.getByRole('img', { name: 'Vùng ảnh sẽ dùng để tìm', exact: true })
  await preview.waitFor()
  assert.deepEqual(await preview.evaluate(canvas => [canvas.width, canvas.height]), [320, 240])
  assert.equal(await page.evaluate(() => window.cameraTestTrack.readyState), 'ended')
  await page.getByRole('button', { name: 'Chỉnh vùng ảnh', exact: true }).click()
  await page.getByRole('button', { name: 'Xoay 90°', exact: true }).click()
  assert.deepEqual(await preview.evaluate(canvas => [canvas.width, canvas.height]), [240, 320])
  await page.getByRole('slider', { name: 'Phóng to' }).fill('2')
  assert.deepEqual(await preview.evaluate(canvas => [canvas.width, canvas.height]), [120, 160])
  await page.getByRole('button', { name: 'Chụp lại', exact: true }).click()
  await page.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('video.vsVideo')?.videoWidth === 320)
  await page.getByRole('button', { name: 'Đóng camera', exact: true }).click()
  assert.equal(await page.evaluate(() => window.cameraTestTrack.readyState), 'ended')
  receipt.checks.virtualCamera = { secureContext: true, noRequestBeforeConsent: true, simulatedPermissionDenied: true,
    pickerFallback: true, previewPixels: [320, 240], captureEndedStream: true, rotationPixels: [240, 320],
    cropPixels: [120, 160], closeEndedStream: true, physicalHardware: false }
}

try {
  const test = await provision()
  await checkTLS(test)
  if (manual) {
    receipt.status = 'HTTPS_READY_HARDWARE_PENDING'
    await writeFile(path.join(output, 'test-ca-public.crt'), test.ca)
    console.log(JSON.stringify({ url: test.origin + '/image-search', chromeLeafSPKI: test.keyPin,
      sessionDurationMinutes: 30, scope: 'Loopback only, synthetic data and read-only stubs' }))
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, 30 * 60 * 1000)
      for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => { clearTimeout(timer); resolve() })
    })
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
  await browser?.close()
  if (containerStarted) {
    const { stdout } = await exec('docker', ['inspect', name, '--format', '{{index .Config.Labels "ai-flower.camera-https"}}'])
    assert.equal(stdout.trim(), id)
    await exec('docker', ['rm', '-f', name])
  }
  // Work was created by mkdtemp directly under tmpdir and never reassigned.
  assert.equal(path.dirname(work), tmpdir())
  await rm(work, { recursive: true, force: true })
  receipt.cleanedUp = true
  await writeFile(path.join(output, 'receipt.json'), JSON.stringify(receipt, null, 2) + '\n')
}
