import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { extname, join, resolve, sep } from 'node:path'
import { chromium } from 'playwright'

const [build, output, channel] = process.argv.slice(2)
assert(build && output && ['chrome', 'msedge'].includes(channel))
const dist = resolve(build)
const index = await readFile(join(dist, 'index.html'))
const types = { '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml' }
const server = createServer(async (request, response) => {
  const pathname = new URL(request.url, 'http://127.0.0.1').pathname
  if (request.method !== 'GET') return response.writeHead(405).end()
  if (pathname === '/search') return response.writeHead(200, { 'content-type': 'text/html' }).end(index)
  if (pathname.startsWith('/api/v1/')) {
    const body = pathname.endsWith('/auth/me') ? { id: 1, full_name: 'Khách TEST', role: 'CUSTOMER' }
      : pathname.endsWith('/storefront-mode') ? { demo_read_only: false } : []
    return response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(body))
  }
  const file = resolve(dist, '.' + pathname)
  if (!file.startsWith(dist + sep)) return response.writeHead(404).end()
  try {
    const content = await readFile(file)
    return response.writeHead(200, { 'content-type': types[extname(file)] ?? 'application/octet-stream' }).end(content)
  } catch { return response.writeHead(404).end() }
})
await new Promise((resolve, reject) => server.listen(0, '127.0.0.1', resolve).once('error', reject))
const origin = `http://127.0.0.1:${server.address().port}`
const semantic = `${origin}/api/v1/ai/search`
const browser = await chromium.launch({ channel })
const results = []

async function scenario(name, run) {
  const context = await browser.newContext({ viewport: { width: 320, height: 800 }, serviceWorkers: 'block' })
  const events = { name, aiCalls: 0 }
  try {
    await context.routeWebSocket('**/*', socket => socket.close())
    await context.route('**/*', route => {
      const request = route.request()
      if (request.url() === semantic && request.method() === 'POST') {
        events.aiCalls++
        return route.fulfill({ json: { semantic_enabled: true, products: [{ id: 7 }] } })
      }
      return request.method() === 'GET' && new URL(request.url()).origin === origin ? route.continue() : route.abort()
    })
    const page = await context.newPage()
    await page.goto(`${origin}/search?q=hong&page=2`)
    const button = page.getByRole('button', { name: 'Tìm theo ngữ nghĩa' })
    await button.waitFor()
    await run({ page, context, button, events })
    results.push({ ...events, status: 'PASS' })
  } catch (error) {
    results.push({ ...events, status: 'FAIL', error: error.message })
  } finally {
    await context.close()
  }
}

try {
  await scenario('semantic-timeout-keeps-keyword-results-and-enables-retry', async ({ page, context, button, events }) => {
    await page.clock.install()
    let release
    const held = new Promise(resolve => { release = resolve })
    const stall = async route => { events.aiCalls++; await held; await route.abort().catch(() => {}) }
    await context.route(semantic, stall, { times: 1 })
    try {
      const started = page.waitForRequest(r => r.url() === semantic)
      await Promise.all([started, button.click()])
      await page.clock.fastForward(25000)
      await page.getByText(/Tìm theo ngữ nghĩa tạm gián đoạn/).waitFor({ timeout: 3500 })
      assert(await button.isEnabled())
      release()
      const retry = page.waitForResponse(r => r.url() === semantic)
      await Promise.all([retry, button.click()])
      await page.getByText('Tìm kiếm ngữ nghĩa AI', { exact: true }).waitFor()
      assert.equal(events.aiCalls, 2)
    } finally { release() }
  })

  await scenario('late-semantic-response-cannot-restore-previous-query-or-page', async ({ page, context, button, events }) => {
    let release
    const held = new Promise(resolve => { release = resolve })
    const stall = async route => {
      events.aiCalls++
      await held
      await route.fulfill({ json: { semantic_enabled: true, products: [{ id: 7 }] } }).catch(() => {})
    }
    await context.route(semantic, stall, { times: 1 })
    try {
      const started = page.waitForRequest(r => r.url() === semantic)
      await Promise.all([started, button.click()])
      const search = page.getByRole('combobox', { name: 'Từ khóa tìm kiếm' })
      await search.fill('lan')
      await search.press('Enter')
      await page.waitForURL(url => url.searchParams.get('q') === 'lan' && !url.searchParams.has('page'))
      release()
      await page.waitForFunction(() =>
        [...document.querySelectorAll('button')].some(b => b.textContent === 'Tìm theo ngữ nghĩa' && !b.disabled))
      assert.equal(new URL(page.url()).searchParams.get('q'), 'lan')
      assert(!new URL(page.url()).searchParams.has('page'))
      assert.equal(await search.inputValue(), 'lan')
    } finally { release() }
  })
} finally {
  await browser.close()
  await new Promise(resolve => server.close(resolve))
  await writeFile(output, JSON.stringify({ channel, results }, null, 2) + '\n', { flag: 'wx' })
}
assert(results.every(result => result.status === 'PASS'), 'See the loopback receipt')
