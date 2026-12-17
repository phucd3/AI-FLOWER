import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { chromium } from 'playwright'

const exec = promisify(execFile)
const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const out = path.resolve(process.argv[2])
const evidenceRoot = path.resolve(frontend, '../output/marketplace-upgrade')
assert(out.startsWith(evidenceRoot + path.sep))
await mkdir(out, { recursive: false })
await readFile(path.join(frontend, 'dist/index.html'))
const image = 'ghcr.io/phucd3/ai-flower-demo-frontend@sha256:c8f02d38244edac97a57a0e2e8ef6569de226bc404b572e630b45467d8fcebaf'
const containers = []
const observations = []
const deny = 'geolocation=(self), camera=(), microphone=()'
const allow = 'geolocation=(self), camera=(self), microphone=()'
let browser
let enabled
const server = createServer((_request, response) => response.writeHead(404).end())
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
const origin = `http://127.0.0.1:${server.address().port}`

async function start(allowCamera, commercial = true) {
  const label = randomUUID().replaceAll('-', '')
  const name = `aiflower-camera-caddy-test-${label}`
  await exec('docker', ['run', '-d', '--pull=never', '--network', 'none', '--name', name,
    '--label', `ai-flower.camera-test=${label}`,
    '--env', 'BACKEND_UPSTREAM=127.0.0.1:8188',
    '--env', `COMMERCIAL_BUILD=${commercial}`,
    '--env', `VISUAL_SEARCH_LOOPBACK_CAMERA_TEST=${allowCamera}`,
    '--mount', `type=bind,source=${path.join(frontend, 'Caddyfile')},target=/etc/caddy/Caddyfile,readonly`,
    '--mount', `type=bind,source=${path.join(frontend, 'dist')},target=/srv,readonly`,
    image, 'caddy', 'run', '--config', '/etc/caddy/Caddyfile', '--adapter', 'caddyfile'])
  containers.push({ name, label })
  for (let attempt = 0; attempt < 15; attempt++) {
    if ((await get(name, '/frontend-health')).status === 200) return name
    await new Promise(resolve => setTimeout(resolve, 150))
  }
  throw new Error('Caddy TEST did not become ready.')
}

async function get(name, resource, host = '127.0.0.1') {
  let output
  try {
    output = await exec('docker', ['exec', name, 'wget', '-T', '7', '-S', '-O', '-',
      '--header', `Host: ${host}`, 'http://127.0.0.1:8080' + resource], {
      encoding: 'buffer', maxBuffer: 20000000, timeout: 12000,
    })
  } catch (error) {
    if (!error.stderr) throw error
    output = error
  }
  const rawHeaders = output.stderr.toString()
  const status = Number(/HTTP\/1\.[01] (\d{3})/u.exec(rawHeaders)?.[1])
  const headers = Object.fromEntries([...rawHeaders.matchAll(/^\s+([a-z0-9-]+): ([^\r\n]+)\r?$/gimu)]
    .filter(([, key]) => !['content-length', 'connection', 'transfer-encoding'].includes(key.toLowerCase()))
    .map(([, key, value]) => [key.toLowerCase(), value]))
  return { status, headers, body: output.stdout }
}

async function attach(container) {
  const page = await browser.newPage({ reducedMotion: 'reduce' })
  await page.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin || route.request().method() !== 'GET') return route.abort()
    if (url.pathname === '/api/v1/auth/me') return route.fulfill({ status: 401, json: {} })
    if (url.pathname.startsWith('/api/')) return route.fulfill({ status: 200, json: [] })
    const response = await get(container, url.pathname + url.search)
    return route.fulfill(response)
  })
  return page
}

try {
  const defaultSite = await start(false)
  const testSite = await start(true)
  const academicSite = await start(true, false)
  for (const route of ['/', '/image-search', '/image-search/']) {
    const expected = await get(defaultSite, route)
    const enabled = await get(testSite, route)
    const unexpectedHost = await get(testSite, route, 'aiflower.id.vn')
    const academic = await get(academicSite, route)
    assert.deepEqual([expected.status, enabled.status, unexpectedHost.status, academic.status], [200, 200, 200, 200])
    assert.equal(expected.headers['permissions-policy'], deny)
    assert.equal(enabled.headers['permissions-policy'], allow)
    assert.equal(unexpectedHost.headers['permissions-policy'], deny)
    assert.equal(academic.headers['permissions-policy'], undefined)
    assert.equal(enabled.headers['x-frame-options'], 'DENY')
    assert.equal(enabled.headers['x-robots-tag'], 'noindex, nofollow')
    assert.equal(enabled.headers['cache-control'], 'no-store')
    observations.push({ route, default: deny, loopback: allow, public_host: deny, non_commercial: 'unchanged' })
  }
  assert.equal((await get(defaultSite, '/image-search/unregistered')).status, 404)

  browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] })
  const blocked = await attach(defaultSite)
  await blocked.goto(origin + '/image-search')
  await blocked.getByRole('heading', { name: 'Tìm hoa bằng ảnh', exact: true }).waitFor()
  assert.equal(await blocked.evaluate(() => document.featurePolicy.allowsFeature('camera')), false)
  await blocked.getByRole('button', { name: 'Mở camera', exact: true }).click()
  await blocked.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  const denial = blocked.getByText('Trình duyệt chưa cho phép dùng camera. Hãy chọn ảnh từ thiết bị.', { exact: true })
  await denial.waitFor()
  const picker = blocked.waitForEvent('filechooser')
  await blocked.getByRole('button', { name: 'Chọn ảnh', exact: true }).click()
  await (await picker).setFiles([])
  await denial.waitFor({ state: 'hidden' })
  await blocked.getByRole('button', { name: 'Cho phép camera', exact: true }).waitFor()
  await browser.close()

  const captureFixture = path.join(out, 'virtual-camera.y4m')
  const frame = Buffer.alloc(320 * 240 * 3 / 2, 128)
  frame.fill(96, 0, 320 * 240)
  await writeFile(captureFixture, Buffer.concat([
    Buffer.from('YUV4MPEG2 W320 H240 F15:1 Ip A1:1 C420jpeg\n'),
    ...Array.from({ length: 8 }, () => [Buffer.from('FRAME\n'), frame]).flat(),
  ]))
  browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
      `--use-file-for-fake-video-capture=${captureFixture}`] })
  enabled = await attach(testSite)
  await enabled.addInitScript(() => {
    const getUserMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    window.testCameraRequests = 0
    navigator.mediaDevices.getUserMedia = async options => {
      window.testCameraRequests++
      const stream = await getUserMedia(options)
      window.testCameraTrack = stream.getVideoTracks()[0]
      return stream
    }
  })
  await enabled.goto(origin)
  const cameraLink = enabled.locator('.homeCatalogSearch').getByRole('link', { name: 'Tìm bằng hình ảnh', exact: true })
  await cameraLink.click()
  await enabled.waitForURL('**/image-search')
  assert.deepEqual(await enabled.evaluate(() => [
    document.featurePolicy.allowsFeature('camera'),
    document.featurePolicy.allowsFeature('microphone'),
    window.testCameraRequests,
  ]), [true, false, 0])
  await enabled.getByRole('button', { name: 'Mở camera', exact: true }).click()
  await enabled.getByRole('button', { name: 'Cho phép camera', exact: true }).click()
  await enabled.waitForFunction(() => document.querySelector('video.vsVideo')?.videoWidth > 0)
  await enabled.goBack()
  await enabled.waitForURL(origin + '/')
  assert.equal(await enabled.evaluate(() => window.testCameraTrack.readyState), 'ended')
  observations.push({ browser: browser.version(), blocked_policy_fallback: true,
    cancel_file_picker_restores_camera_choice: true,
    same_document_home_to_visual_search: true, fake_webcam_preview: true, browser_back_stops_track: true })
  await writeFile(path.join(out, 'receipt.json'), JSON.stringify({
    status: 'PASS', image, observations, scope: 'Provided Caddy config, built UI, Chromium virtual device, HTTP bridge, stubbed read-only catalog/API. No real camera or Railway evidence.',
  }, null, 2))
} catch (error) {
  const camera = enabled && !enabled.isClosed() ? await enabled.evaluate(() => ({
    permission_allowed_by_document: document.featurePolicy.allowsFeature('camera'),
    calls: window.testCameraRequests, track_status: window.testCameraTrack?.readyState,
    frame_width: document.querySelector('video.vsVideo')?.videoWidth,
  })).catch(() => null) : null
  await writeFile(path.join(out, 'receipt.json'), JSON.stringify({ status: 'FAIL', image, observations, camera, error: error.message }, null, 2))
  throw error
} finally {
  await browser?.close()
  server.close()
  for (const { name, label } of containers.reverse()) {
    const { stdout } = await exec('docker', ['inspect', name, '--format', '{{index .Config.Labels "ai-flower.camera-test"}}'])
    assert.equal(stdout.trim(), label)
    await exec('docker', ['rm', '-f', name])
  }
}
