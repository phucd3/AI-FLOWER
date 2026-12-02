import assert from 'node:assert/strict'
import { request as httpRequest } from 'node:http'
import { request as httpsRequest } from 'node:https'

function declaredUpload(origin) {
  return new Promise((resolve, reject) => {
    const url = new URL('/api/v1/seller/product-video', origin)
    const request = url.protocol === 'https:' ? httpsRequest : httpRequest
    const connection = request(url, {
      method: 'POST',
      rejectUnauthorized: false,
      headers: { 'Content-Length': 32 * 1024 * 1024 + 1, Origin: origin },
    }, response => { response.resume(); resolve(response.statusCode) })
    connection.setTimeout(5000, () => connection.destroy(new Error('Ingress did not reject oversized length')))
    connection.on('error', reject)
    connection.flushHeaders()
  })
}

export async function verifyQa10(browser, origin) {
  const edge = await browser.newContext({ ignoreHTTPSErrors: true })
  try {
    const root = await edge.request.get(origin + '/')
    assert.equal(root.status(), 200)
    assert.match(root.headers()['x-robots-tag'], /noindex/)
    assert.equal(root.headers()['cache-control'], 'no-store')
    assert.equal(root.headers()['x-content-type-options'], 'nosniff')
    assert.match(root.headers()['content-security-policy'], /frame-ancestors 'none'/)
    assert.match(root.headers()['permissions-policy'], /geolocation=\(self\)/)
    assert.match(root.headers()['strict-transport-security'], /max-age=/)
    const asset = (await root.text()).match(/src="(\/assets\/[^"]+[.]js)"/)?.[1]
    assert(asset)
    assert.match((await edge.request.get(origin + asset)).headers()['cache-control'], /immutable/)
    assert.match(await (await edge.request.get(origin + '/robots.txt')).text(), /Disallow: \//)
    assert.equal((await edge.request.get(origin + '/qa10-unknown-route')).status(), 404)
    assert.equal((await edge.request.get(origin + '/seller')).status(), 200)
    assert.equal((await edge.request.get(origin + '/api/v1/products/2147483647')).status(), 404)
    assert.equal(await declaredUpload(origin), 413)
    console.log('PASS QA-10 Caddy noindex, HTTP 404, cache, headers and declared upload budget')
  } finally {
    await edge.close()
  }

  for (const width of [320, 390, 1440]) {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width, height: 900 }, reducedMotion: 'reduce' })
    try {
      const page = await context.newPage()
      let role
      await page.route('**/api/v1/**', route => {
        const path = new URL(route.request().url()).pathname.slice(7)
        if (path === '/auth/me') return route.fulfill({ json: { id: 7, role, full_name: 'Fixture' } })
        if (path === '/admin/summary') return route.fulfill({ json: { total_orders: 0, top_products: [] } })
        if (path === '/seller/shop') return route.fulfill({ json: { id: 1, name: 'Fixture', status: 'ACTIVE' } })
        if (path === '/cart') return route.fulfill({ json: { items: [] } })
        return route.fulfill({ json: [] })
      })
      for (const [principal, path] of [['CUSTOMER', '/'], ['SELLER', '/seller'], ['DRIVER', '/driver'], ['ADMIN', '/admin']]) {
        role = principal
        await page.goto(origin + path)
        if (principal !== 'CUSTOMER') await page.locator('.backOfficeContent').waitFor({ state: 'attached' })
        const link = page.getByRole('link', { name: 'Chuyển đến nội dung' })
        await link.waitFor({ state: 'attached' })
        await link.focus()
        await page.keyboard.press('Enter')
        assert.equal(await page.evaluate(() => document.activeElement?.id), 'main-content')
      }
    } finally {
      await context.close()
    }
  }
  console.log('PASS QA-10 keyboard bypass of nav on four workspaces at 320/390/1440; reduced motion requested')
}
