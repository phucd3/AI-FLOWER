import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { extname, join, resolve, sep } from 'node:path'
import { chromium } from 'playwright'

const [distPath, output, channel = 'chrome', width = '320'] = process.argv.slice(2)
assert(distPath && output && ['chrome', 'msedge'].includes(channel))
const viewport = Number(width)
assert([320, 360, 390, 768, 1024, 1440].includes(viewport))
const dist = resolve(distPath)
const html = await readFile(join(dist, 'index.html'))
const entry = /<script[^>]+src="(\/assets\/[^"\s]+\.js)"/.exec(html.toString())?.[1]
assert(entry, 'Use the generated Commercial frontend build')

const media = { '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml' }
const server = createServer(async (request, response) => {
  if (request.method !== 'GET') return response.writeHead(405).end()
  const path = new URL(request.url, 'http://127.0.0.1').pathname
  if (['/login', '/profile', '/search'].includes(path)) return response.writeHead(200, { 'Content-Type': 'text/html' }).end(html)
  if (path.startsWith('/api/v1/')) {
    const route = path.slice('/api/v1'.length)
    const status = route === '/auth/me' ? 401 : 200
    const body = route === '/storefront-mode' ? { demo_read_only: true } : route === '/auth/social/providers' ? { providers: [] } : []
    return response.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(body))
  }
  const file = resolve(dist, '.' + path)
  if (!file.startsWith(dist + sep)) return response.writeHead(404).end()
  try {
    const content = await readFile(file)
    return response.writeHead(200, { 'Content-Type': media[extname(file)] || 'application/octet-stream' }).end(content)
  } catch {
    return response.writeHead(404).end()
  }
})
await new Promise((accept, reject) => server.listen(0, '127.0.0.1', accept).once('error', reject))
const origin = `http://127.0.0.1:${server.address().port}`
const browser = await chromium.launch({ channel })
const results = []
const login = page => page.getByRole('heading', { name: 'Đăng nhập', exact: true }).waitFor({ timeout: 4500 })

async function scenario(name, verify) {
  const context = await browser.newContext({ viewport: { width: viewport, height: 720 }, serviceWorkers: 'block' })
  const observed = { name, documents: 0, writeAttempts: 0 }
  try {
    await context.route('**/*', route => {
      const request = route.request()
      if (request.method() !== 'GET') observed.writeAttempts++
      if (request.isNavigationRequest()) observed.documents++
      return request.method() === 'GET' && new URL(request.url()).origin === origin
        ? route.continue() : route.abort()
    })
    await context.routeWebSocket('**/*', socket => socket.close())
    const page = await context.newPage()
    await verify(page, context, observed)
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    assert.equal(observed.writeAttempts, 0)
    results.push({ ...observed, status: 'PASS' })
  } catch (error) {
    results.push({ ...observed, status: 'FAIL', error: error.message })
  } finally {
    await context.close()
  }
}

try {
  for (const fault of ['entry-hang', 'entry-execution-error', 'entry-404', 'entry-wrong-mime']) {
    await scenario(fault, async (page, context, result) => {
      await page.clock.install()
      const stalled = fault === 'entry-hang'
      let release
      const pending = new Promise(done => { release = done })
      const routeEntry = async route => {
        if (stalled) { await pending; await route.abort().catch(() => {}); return }
        if (fault === 'entry-execution-error') return route.fulfill({ contentType: 'text/javascript', body: 'throw new Error("TEST initialization error")' })
        if (fault === 'entry-wrong-mime') return route.fulfill({ contentType: 'text/html', body: '<p>TEST wrong asset</p>' })
        return route.fulfill({ status: 404, contentType: 'text/plain', body: 'TEST missing asset' })
      }
      await context.route(origin + entry, routeEntry)
      try {
        await page.goto(origin + '/login', { waitUntil: 'commit' })
        await page.locator('#aiflower-bootstrap').waitFor()
        await page.clock.fastForward(15000)
        const alert = page.locator('#aiflower-bootstrap[role=alert]')
        await alert.waitFor({ timeout: 3000 })
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
        assert.equal(result.documents, 1)
        await context.unroute(origin + entry, routeEntry)
        release()
        await alert.getByRole('link', { name: 'Tải lại trang' }).click()
        await login(page)
        assert.equal(result.documents, 2)
      } finally {
        release()
      }
    })
  }

  await scenario('session-probe-times-out-and-retries', async (page, context, result) => {
    await page.clock.install()
    let signalRequest
    const firstRequest = new Promise(done => { signalRequest = done })
    let release
    const pending = new Promise(done => { release = done })
    const stalledProbe = async route => { signalRequest(); await pending; await route.abort().catch(() => {}) }
    const endpoint = origin + '/api/v1/auth/me'
    await context.route(endpoint, stalledProbe)
    try {
      await page.goto(origin + '/profile')
      await firstRequest
      await page.clock.fastForward(15000)
      await page.getByRole('heading', { name: 'Chưa kiểm tra được phiên đăng nhập' }).waitFor({ timeout: 3000 })
      await context.unroute(endpoint, stalledProbe)
      release()
      await page.getByRole('button', { name: 'Thử lại', exact: true }).click()
      await page.waitForURL('**/login')
      await login(page)
      assert.equal(result.documents, 1)
    } finally { release() }
  })

  await scenario('session-probe-network-error-recovers', async (page, context) => {
    await context.route(origin + '/api/v1/auth/me', route => route.abort('internetdisconnected'), { times: 1 })
    await page.goto(origin + '/profile')
    await page.getByRole('heading', { name: 'Chưa kiểm tra được phiên đăng nhập' }).waitFor()
    await page.getByRole('button', { name: 'Thử lại', exact: true }).click()
    await login(page)
  })

  await scenario('session-probe-without-abort-signal-any', async (page, context) => {
    await context.addInitScript(() => {
      Object.defineProperty(AbortSignal, 'any', { configurable: true, value: undefined })
    })
    const session = page.waitForResponse(response => response.url() === origin + '/api/v1/auth/me', { timeout: 4500 })
    await Promise.all([page.goto(origin + '/profile'), session])
    await page.waitForURL('**/login')
    await login(page)
  })

  await scenario('catalog-page-times-out-and-retries', async (page, context, result) => {
    await page.clock.install()
    const isSearch = url => url.origin === origin && url.pathname === '/api/v1/products' && url.searchParams.get('q') === 'hoa'
    let release
    const pending = new Promise(done => { release = done })
    const stall = async route => { await pending; await route.abort().catch(() => {}) }
    await context.route(isSearch, stall)
    try {
      const requested = page.waitForRequest(request => isSearch(new URL(request.url())))
      await Promise.all([page.goto(origin + '/search?q=hoa'), requested])
      await page.getByText('Đang tải sản phẩm...', { exact: true }).waitFor()
      await page.clock.fastForward(20000)
      const retry = page.getByRole('button', { name: 'Thử lại', exact: true })
      await retry.waitFor({ timeout: 3500 })
      await context.unroute(isSearch, stall)
      release()
      await retry.click()
      await page.getByRole('heading', { name: 'Chưa tìm thấy bó hoa phù hợp' }).waitFor()
      assert.equal(result.documents, 1)
    } finally { release() }
  })
} finally {
  await browser.close()
  await new Promise(done => server.close(done))
  await writeFile(output, JSON.stringify({ channel, viewport, entry, results }, null, 2) + '\n', { flag: 'wx' })
}
assert(results.every(result => result.status === 'PASS'), 'See failed cases in the loopback receipt')
