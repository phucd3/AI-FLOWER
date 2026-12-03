import assert from 'node:assert/strict'
import { request as httpsRequest } from 'node:https'

function declaredUpload(origin, port) {
  const { hostname, host } = new URL(origin)
  return new Promise((resolve, reject) => {
    // Chromium maps the synthetic host to a disposable local HTTPS port.
    // Node must use that port explicitly while preserving TLS SNI and Host.
    const connection = httpsRequest({
      hostname: '127.0.0.1',
      port,
      servername: hostname,
      path: '/api/v1/seller/product-video',
      method: 'POST',
      rejectUnauthorized: false,
      headers: { Host: host, 'Content-Length': 32 * 1024 * 1024 + 1, Expect: '100-continue', Origin: origin },
    }, response => { response.resume(); resolve(response.statusCode) })
    connection.setTimeout(5000, () => connection.destroy(new Error('Ingress did not reject oversized length')))
    connection.on('error', reject)
    connection.end()
  })
}

export async function verifyQa10(browser, origin, port) {
  const edge = await browser.newContext({ ignoreHTTPSErrors: true })
  try {
    const page = await edge.newPage()
    const root = await page.goto(origin + '/')
    const probe = path => page.evaluate(async url => {
      const response = await fetch(url)
      return { status: response.status, headers: Object.fromEntries(response.headers), body: await response.text() }
    }, path)
    assert.equal(root.status(), 200)
    assert.match(root.headers()['x-robots-tag'], /noindex/)
    assert.equal(root.headers()['cache-control'], 'no-store')
    assert.equal(root.headers()['x-content-type-options'], 'nosniff')
    assert.match(root.headers()['content-security-policy'], /frame-ancestors 'none'/)
    assert.match(root.headers()['permissions-policy'], /geolocation=\(self\)/)
    assert.match(root.headers()['strict-transport-security'], /max-age=/)
    const asset = (await root.text()).match(/src="(\/assets\/[^"]+[.]js)"/)?.[1]
    assert(asset)
    assert.match((await probe(asset)).headers['cache-control'], /immutable/)
    for (const [path, type] of [
      ['/favicon.svg', /^image\/svg/],
      ['/brand/google/g-logo.png', /^image\/png/],
      ['/brand/google/google-sans-vietnamese-500.woff2', /woff2/],
    ]) {
      const resource = await probe(path)
      assert.equal(resource.status, 200)
      assert.match(resource.headers['content-type'], type)
    }
    assert.match((await probe('/robots.txt')).body, /Disallow: \//)
    assert.equal((await probe('/qa10-unknown-route')).status, 404)
    assert.equal((await probe('/seller')).status, 200)
    assert.equal((await probe('/api/v1/products/2147483647')).status, 404)
    assert.equal(await declaredUpload(origin, port), 413)
    console.log('PASS QA-10 Caddy noindex, HTTP 404, cache, branding files, headers and declared upload budget')
  } finally {
    await edge.close()
  }

  await verifyQa10Keyboard(browser, origin)
}

export async function verifyQa10Keyboard(browser, origin) {
  for (const width of [320, 390, 1440]) {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width, height: 900 }, reducedMotion: 'reduce' })
    try {
      const page = await context.newPage()
      let role
      await page.route('**/api/v1/**', route => {
        const path = new URL(route.request().url()).pathname.slice(7)
        if (path === '/auth/me') return route.fulfill({ json: { id: 7, role, full_name: 'Fixture' } })
        if (path === '/admin/summary') return route.fulfill({ json: { total_orders: 0, top_products: [] } })
        if (path === '/admin/mis/finance') return route.fulfill({ json: {
          data_mode: 'TEST', summary: { sla_counts: {} }, balances: {}, rows: [], trends: [], alerts: [],
          shops: [], cod_evidence: [], top_shops: [], top_products: [], payment_methods: [],
        } })
        if (path === '/seller/shop') return route.fulfill({ json: { id: 1, name: 'Fixture', status: 'ACTIVE' } })
        if (path === '/drivers/me') return route.fulfill({ json: { id: 1, full_name: 'Fixture', status: 'APPROVED' } })
        if (path === '/cart') return route.fulfill({ json: { items: [] } })
        return route.fulfill({ json: [] })
      })
      for (const [principal, path, content] of [
        ['CUSTOMER', '/', '.routeView main'],
        ['SELLER', '/seller', '.sellerCenter h1'],
        ['DRIVER', '/driver', '.driverDashboard h1'],
        ['ADMIN', '/admin', '.financeMISAlerts h3'],
      ]) {
        role = principal
        await page.goto(origin + path)
        await page.locator(content).first().waitFor()
        if (role === 'CUSTOMER') {
          assert.equal(await page.locator('.featureGrid').getByRole('heading', { level: 2 }).count(), 3)
        } else {
          assert.equal(await page.getByRole('banner').count(), 1)
        }
        if (role === 'DRIVER') assert.equal(await page.getByRole('navigation', { name: 'Điều hướng tài khoản tài xế' }).count(), 1)
        const link = page.getByRole('link', { name: 'Chuyển đến nội dung' })
        await page.keyboard.press('Tab')
        assert.equal(await link.evaluate(node => document.activeElement === node), true, `Skip link is the first tab stop for ${role} at ${width}px`)
        await page.keyboard.press('Enter')
        assert.equal(await page.evaluate(() => document.activeElement?.id), 'main-content', `Focus the content for ${role} at ${width}px`)
      }
    } finally {
      await context.close()
    }
  }
  console.log('PASS QA-10 keyboard bypass of nav on four workspaces at 320/390/1440; reduced motion requested')
}
