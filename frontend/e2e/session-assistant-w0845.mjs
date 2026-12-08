import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import test from 'node:test'
import { chromium } from 'playwright'
import { preview } from 'vite'

const evidence = process.env.W0845_BROWSER_EVIDENCE
const tokenKey = 'flowerai_w04_test_session'
const mePath = '/api/v1/auth/me'
const resetViewport = { width: 390, height: 844 }

async function useFixture(run, { cookie = false } = {}) {
  const server = await preview({
    build: { outDir: cookie ? 'dist/w0845-cookie-test' : 'dist/w0845-test' },
    preview: { host: '127.0.0.1', port: 0, proxy: {} },
  })
  const origin = 'http://127.0.0.1:' + server.httpServer.address().port
  let browser
  try {
    browser = await chromium.launch({ args: ['--disable-background-networking', '--no-proxy-server'] })
    const context = await browser.newContext({ viewport: resetViewport, serviceWorkers: 'block' })
    const page = await context.newPage()
    const errors = []
    let probe = route => route.fulfill({ json: { id: 12, role: 'CUSTOMER', full_name: 'Fixture', approval_required: false } })
    page.on('pageerror', error => errors.push(error.name))
    await page.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) return route.abort()
      if (url.pathname === mePath) return probe(route)
      if (!url.pathname.startsWith('/api/v1/')) return route.continue()
      if (url.pathname.endsWith('/storefront-mode')) return route.fulfill({ json: { demo_read_only: true } })
      if (url.pathname.endsWith('/cart')) return route.fulfill({ json: { items: [] } })
      return route.fulfill({ json: [] })
    })
    await page.goto(origin)
    if (!cookie) await page.evaluate(key => sessionStorage.setItem(key, 'test-fixture-session'), tokenKey)
    const screenshot = async name => {
      if (!evidence) return
      await mkdir(evidence, { recursive: true })
      await page.screenshot({ path: join(evidence, name + '.png') })
    }
    await run({ page, origin, screenshot, setProbe: handler => { probe = handler } })
    assert.deepEqual(errors, [])
  } finally {
    await browser?.close()
    await server.close()
  }
}

test('BL-114 keeps the session on an interrupted probe and still rejects 401', async () => {
  await useFixture(async ({ page, origin, screenshot, setProbe }) => {
    setProbe(route => route.abort('connectionreset'))
    const aborted = page.waitForEvent('requestfailed', request =>
      new URL(request.url()).pathname === mePath && /CONNECTION_RESET/.test(request.failure()?.errorText ?? ''))
    await page.goto(origin + '/ai')
    await aborted
    await page.waitForFunction(({ key }) => location.pathname === '/login' ||
      Boolean(document.querySelector('#main-content .empty button')) || !sessionStorage.getItem(key), { key: tokenKey })
    await screenshot('bl114-interrupted-probe')
    assert.equal(await page.evaluate(key => sessionStorage.getItem(key), tokenKey), 'test-fixture-session')
    assert.equal(new URL(page.url()).pathname, '/ai')
    const retry = page.getByRole('button', { name: 'Thử lại', exact: true })
    await retry.waitFor()

    setProbe(route => route.fulfill({ json: { id: 12, role: 'CUSTOMER', full_name: 'Fixture', approval_required: false } }))
    await retry.click()
    await page.getByRole('heading', { name: 'Trợ lý chọn hoa' }).waitFor()
    await screenshot('bl114-after-retry')

    setProbe(route => route.fulfill({ status: 401, json: { detail: 'Not authenticated' } }))
    await page.reload()
    await page.waitForURL(url => url.pathname === '/login')
    assert.equal(await page.evaluate(key => sessionStorage.getItem(key), tokenKey), null)
  })
})

test('BL-115 keeps the AI guidance inside the panel in a short viewport', async () => {
  await useFixture(async ({ page, origin, screenshot }) => {
    await page.goto(origin + '/ai')
    await page.getByRole('heading', { name: 'Trợ lý chọn hoa' }).waitFor()
    const input = page.getByRole('textbox', { name: 'Mô tả hoa muốn tìm' })
    await input.focus()
    for (const viewport of [{ width: 390, height: 320 }, { width: 320, height: 320 }, { width: 844, height: 390 }]) {
      await page.setViewportSize(viewport)
      const hint = page.locator('.aiPage .hint')
      await hint.evaluate(element => element.scrollIntoView({ block: 'end', behavior: 'instant' }))
      await screenshot('bl115-' + viewport.width + 'x' + viewport.height)
      assert(await hint.evaluate(element => {
        const rect = element.getBoundingClientRect()
        const panel = element.closest('.chatPanel').getBoundingClientRect()
        return rect.bottom <= panel.bottom + 1 && rect.top >= panel.top && rect.bottom <= innerHeight + 1 &&
          document.documentElement.scrollWidth <= innerWidth + 1
      }), JSON.stringify(viewport) + ': guidance clipped by the chat panel')
      assert((await page.locator('.aiPage .chatBody').boundingBox()).height >= 80, 'Message history collapsed below a readable height')
      assert(await input.evaluate(element => document.activeElement === element))
    }
  })
})

test('a malformed successful session response cannot open a protected page', async () => {
  await useFixture(async ({ page, origin, setProbe }) => {
    await page.evaluate(() => localStorage.setItem('flowerai_browser_session', 'known-fixture'))
    setProbe(route => route.fulfill({
      contentType: 'text/html',
      body: '<html><title>Proxy error page</title></html>',
      headers: { 'X-AI-Flower-Session': 'unexpected-marker' },
    }))
    await page.goto(origin + '/ai')
    await page.getByRole('button', { name: 'Thử lại', exact: true }).waitFor({ timeout: 3500 })
    assert.equal(await page.getByRole('heading', { name: 'Trợ lý chọn hoa' }).count(), 0)
    assert.equal(await page.evaluate(() => localStorage.getItem('flowerai_browser_session')), 'known-fixture')
  }, { cookie: true })
})

test('the assistant image picker can be opened by keyboard', async () => {
  await useFixture(async ({ page, origin }) => {
    await page.goto(origin + '/ai')
    const input = page.getByRole('textbox', { name: 'Mô tả hoa muốn tìm' })
    await input.focus()
    await page.keyboard.press('Shift+Tab')
    const picker = page.getByRole('button', { name: 'Chọn ảnh hoa mẫu' })
    assert(await picker.evaluate(element => document.activeElement === element, null, { timeout: 3500 }))
    const opened = page.waitForEvent('filechooser', { timeout: 3500 })
    await page.keyboard.press('Enter')
    const chooser = await opened
    await chooser.setFiles([])
  })
})

test('a cookie session changed in another tab invalidates a pending startup probe', async () => {
  await useFixture(async ({ page, origin, setProbe }) => {
    const peer = await page.context().newPage()
    await peer.route('**/*', route => route.fulfill({ body: 'Second TEST tab' }))
    await peer.goto(origin)
    let firstProbe
    const started = new Promise(resolve => { firstProbe = resolve })
    let count = 0
    let finish
    const held = new Promise(resolve => { finish = resolve })
    setProbe(async route => {
      if (++count === 1) {
        firstProbe()
        await held
        await route.fulfill({ json: { id: 5, role: 'ADMIN' },
          headers: { 'X-AI-Flower-Session': 'old-fixture' } }).catch(() => {})
        return
      }
      await route.fulfill({ json: { id: 12, role: 'CUSTOMER' },
        headers: { 'X-AI-Flower-Session': 'new-fixture' } })
    })
    try {
      await page.goto(origin + '/ai')
      await started
      const reprobe = page.waitForRequest(request => new URL(request.url()).pathname === mePath)
      await peer.evaluate(() => localStorage.setItem('flowerai_browser_session', 'new-fixture'))
      await reprobe
      finish()
      await page.getByRole('heading', { name: 'Trợ lý chọn hoa' }).waitFor()
      assert(count >= 2)
      assert.equal(await page.evaluate(() => localStorage.getItem('flowerai_browser_session')), 'new-fixture')
    } finally {
      finish()
      await peer.close()
    }
  }, { cookie: true })
})
