import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { randomUUID } from 'node:crypto'
import { request as httpsRequest } from 'node:https'
import { verifyCatalogImages } from './catalog-images.mjs'

const origin = 'https://www.academic.test'
const [, , tlsPort, browserPath] = process.argv
const fixture = JSON.parse(await new Promise(resolve => {
  let data = ''
  process.stdin.setEncoding('utf8').on('data', chunk => { data += chunk }).on('end', () => resolve(data))
}))
const browser = await chromium.launch({
  executablePath: browserPath || undefined,
  args: ['--no-proxy-server', `--host-resolver-rules=MAP www.academic.test 127.0.0.1:${tlsPort}`],
})

async function signedIn(role) {
  const context = await browser.newContext({ ignoreHTTPSErrors: true })
  const page = await context.newPage()
  await page.goto(origin + '/login')
  await page.locator('input[type=email]').fill(`academic-${role}@example.com`)
  await page.locator('input[type=password]').fill(fixture[role])
  const [loggedIn] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/auth/login') && response.request().method() === 'POST'),
    page.locator('form button.authSubmit').click(),
  ])
  assert.equal(loggedIn.status(), 204, loggedIn.status() === 204 ? undefined :
    (await loggedIn.json().catch(() => ({}))).detail?.toString())
  return { context, page, loggedIn }
}

async function request(page, path, method = 'GET', data = null, headers = {}) {
  return page.evaluate(async ({ path, method, data, headers }) => {
    const result = await fetch('/api/v1' + path, {
      method, headers: { 'Content-Type': 'application/json', ...headers },
      body: data === null ? undefined : JSON.stringify(data),
    })
    return { code: result.status, body: await result.json().catch(() => null), retry: result.headers.get('retry-after') }
  }, { path, method, data, headers })
}

function checked(result, expected = 200) {
  assert.equal(result.code, expected, JSON.stringify(result.body))
  return result.body
}

function raw(path, method = 'GET', headers = {}, data = null) {
  return new Promise((resolve, reject) => {
    const req = httpsRequest({
      host: '127.0.0.1', port: tlsPort, servername: 'www.academic.test',
      path: '/api/v1' + path, method, rejectUnauthorized: false,
      headers: { Host: 'www.academic.test', 'Content-Type': 'application/json', ...headers },
    }, response => {
      response.resume()
      response.on('end', () => resolve(response))
    })
    req.on('error', reject)
    req.end(data === null ? undefined : JSON.stringify(data))
  })
}

try {
  await verifyCatalogImages(browser, origin, true)
  const customer = await signedIn('customer')
  const { page, context, loggedIn } = customer
  const cookie = (await context.cookies()).find(item => item.name === '__Host-ai_flower_session')
  assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === 'Lax')
  assert.equal(cookie.domain, 'www.academic.test')
  assert.equal(cookie.path, '/')
  const sessionHeader = (await loggedIn.headerValues('set-cookie'))
    .find(header => header.startsWith('__Host-ai_flower_session='))
  assert.ok(sessionHeader?.split(';').some(attribute => attribute.trim().toLowerCase() === 'max-age=1800'),
    'Backend must set the session cookie lifetime to exactly 1800 seconds')
  const browserTime = await page.evaluate(() => Date.now() / 1000)
  assert.ok(cookie.expires > browserTime, 'Chrome must retain an unexpired session cookie')
  assert.ok(!(await page.evaluate(() => document.cookie)).includes(cookie.name))
  assert.equal(await page.evaluate(() => localStorage.getItem('flowerai_token')), null)
  await page.reload()
  checked(await request(page, '/auth/me'))
  checked(await request(page, '/customer/crm/profile'), 404)
  const cookieHeader = { Cookie: `${cookie.name}=${cookie.value}` }
  assert.equal((await raw('/auth/logout', 'POST', { ...cookieHeader, Origin: 'https://other.example' })).statusCode, 403)
  assert.equal((await raw('/auth/logout', 'POST', cookieHeader)).statusCode, 403)
  assert.equal((await raw('/auth/login', 'OPTIONS', {
    Origin: 'https://other.example', 'Access-Control-Request-Method': 'POST',
  })).statusCode, 400)
  checked(await request(page, '/admin/summary'), 403)
  assert.equal((await raw('/auth/me', 'GET', cookieHeader)).headers['cache-control'], 'no-store')
  console.log('PASS HTTPS cookie, reload, CSRF, CORS, private cache and Customer Admin denial')

  const address = checked(await request(page, '/customer/addresses'))[0]
  const product = checked(await request(page, '/products'))[0]
  const date = new Date(Date.now() + 172800000).toISOString().slice(0, 10)

  async function checkout(outcome, isoDate = date) {
    let data = {
      address_id: address.id, recipient_name: address.recipient_name, recipient_phone: address.recipient_phone,
      shipping_address: address.address, shipping_city: address.city, shipping_district: address.district,
      requested_delivery_date: isoDate, requested_time_slot: '17:00-18:00', delivery_type: 'STANDARD',
      payment_method: 'DEMO',
    }
    let headers = { 'Idempotency-Key': randomUUID() }
    let order
    if (outcome === 'SUCCESS') {
      await page.goto(`${origin}/product/${product.id}`)
      const [added] = await Promise.all([
        page.waitForResponse(response => response.url().endsWith('/cart/items') && response.request().method() === 'POST'),
        page.getByRole('button', { name: /Thêm vào giỏ/ }).click(),
      ])
      assert.ok(added.ok())
      await page.goto(origin + '/checkout')
      await page.getByRole('radio', { name: 'Giao tiêu chuẩn', exact: true }).check()
      await page.locator('#checkout-date').fill(isoDate)
      await page.locator('#checkout-slot').selectOption('17:00-18:00')
      assert.ok(await page.getByRole('radio', { name: /Thanh toán mô phỏng/ }).isChecked())
      const [posted] = await Promise.all([
        page.waitForResponse(response => response.url().endsWith('/orders/checkout') && response.request().method() === 'POST'),
        page.getByRole('button', { name: /Xác nhận đặt hàng/ }).click(),
      ])
      assert.equal(posted.status(), 201)
      order = await posted.json()
      await page.waitForURL(`**/orders/${order.id}/payment`)
      data = posted.request().postDataJSON()
      headers = { 'Idempotency-Key': posted.request().headers()['idempotency-key'] }
    } else {
      checked(await request(page, '/cart/items', 'POST', { product_id: product.id, variant_id: product.variants[0].id, quantity: 1 }))
      order = checked(await request(page, '/orders/checkout', 'POST', data, headers), 201)
    }
    assert.equal(order.payment.transaction_type, 'DEMO')
    assert.equal(checked(await request(page, `/orders/${order.id}/payments/demo`)).status, 'PENDING')
    if (outcome === 'SUCCESS') {
      assert.equal(checked(await request(page, '/orders/checkout', 'POST', data, headers)).id, order.id)
      assert.equal((await raw(`/orders/${order.id}/payments/demo`, 'POST', { Origin: origin },
        { outcome: 'SUCCESS' })).statusCode, 401)
      await page.goto(`${origin}/orders/${order.id}/payment?status=SUCCESS`)
      await page.getByRole('heading', { name: 'Đang chờ kết quả mô phỏng' }).waitFor()
      await page.getByRole('button', { name: 'Mô phỏng thành công' }).click()
      await page.getByRole('heading', { name: 'Thanh toán mô phỏng thành công' }).waitFor()
      await page.reload()
      await page.getByRole('heading', { name: 'Thanh toán mô phỏng thành công' }).waitFor()
      const replay = checked(await request(page, `/orders/${order.id}/payments/demo`, 'POST', { outcome }))
      assert.equal(replay.reference, `DEMO-${order.id}`)
      checked(await request(page, `/orders/${order.id}/payments/demo`, 'POST', { outcome: 'FAILED' }), 409)
    } else {
      assert.equal(checked(await request(page, `/orders/${order.id}/payments/demo`, 'POST', { outcome })).status, outcome)
      assert.equal(checked(await request(page, `/orders/${order.id}`)).status, 'CANCELLED')
    }
    return order.id
  }

  const orderId = await checkout('SUCCESS')
  await checkout('FAILED')
  await checkout('CANCELED')

  // Verify COD checkout in Academic profile
  checked(await request(page, '/cart/items', 'POST', { product_id: product.id, variant_id: product.variants[0].id, quantity: 1 }))
  const codOrder = checked(await request(page, '/orders/checkout', 'POST', {
    address_id: address.id, recipient_name: address.recipient_name, recipient_phone: address.recipient_phone,
    shipping_address: address.address, shipping_city: address.city, shipping_district: address.district,
    requested_delivery_date: date, requested_time_slot: '17:00-18:00', delivery_type: 'STANDARD',
    payment_method: 'COD',
  }), 201)
  assert.equal(codOrder.status, 'CONFIRMED')
  assert.equal(codOrder.payment_status, 'UNPAID')

  // Verify Wallet Top-up & Wallet Checkout in Academic profile
  const walletBefore = checked(await request(page, '/wallet/me'))
  assert.equal(walletBefore.demo_topup_enabled, true)
  checked(await request(page, '/wallet/topup', 'POST', { amount: 500000, description: 'Academic Demo Topup', idempotency_key: randomUUID() }))
  const walletAfter = checked(await request(page, '/wallet/me'))
  assert.equal(Number(walletAfter.balance), Number(walletBefore.balance) + 500000)
  checked(await request(page, '/cart/items', 'POST', { product_id: product.id, variant_id: product.variants[0].id, quantity: 1 }))
  const walletOrder = checked(await request(page, '/orders/checkout', 'POST', {
    address_id: address.id, recipient_name: address.recipient_name, recipient_phone: address.recipient_phone,
    shipping_address: address.address, shipping_city: address.city, shipping_district: address.district,
    requested_delivery_date: date, requested_time_slot: '17:00-18:00', delivery_type: 'STANDARD',
    payment_method: 'WALLET',
  }), 201)
  assert.equal(walletOrder.status, 'CONFIRMED')
  assert.equal(walletOrder.payment_status, 'PAID')

  const seller = await signedIn('seller')
  const sellerFinance = checked(await request(seller.page, '/seller/finance'))
  assert.equal(sellerFinance.currency, 'VND')
  const sellerOrders = checked(await request(seller.page, '/seller/orders'))
  const parcel = sellerOrders.find(row => row.order_id === orderId)
  assert.ok(parcel, 'Seller should see the paid order')
  checked(await request(seller.page, `/seller/orders/${parcel.id}/status?status=PREPARING`, 'PATCH'))
  assert.equal(checked(await request(page, `/orders/${orderId}`)).status, 'PREPARING')
  const admin = await signedIn('admin')
  checked(await request(admin.page, '/admin/summary'))
  checked(await request(page, '/payments/payos/webhook', 'POST', {}), 503)
  console.log('PASS PostgreSQL-backed checkout, all four demo states, no redirect side effect, retry, Seller processing and Admin access')

  let result
  for (let i = 0; i < 6; i += 1) {
    result = await request(page, '/auth/login', 'POST', { username: 'missing@example.com', password: 'unknown' }, {
      'X-Forwarded-For': `198.51.100.${i + 1}`, 'X-Real-IP': `203.0.113.${i + 1}`,
    })
    assert.equal(result.code, i < 5 ? 401 : 429)
  }
  assert.ok(Number(result.retry) > 0)
  assert.equal((await request(page, '/auth/login', 'POST', {
    username: 'another-missing@example.com', password: 'unknown',
  })).code, 401)
  for (let i = 0; i < 21; i += 1) {
    result = await request(page, '/auth/login', 'POST', {
      username: `unlisted-${i}@example.com`, password: 'unknown',
    }, { 'X-Forwarded-For': `198.51.100.${i + 1}`, 'X-Real-IP': `203.0.113.${i + 1}` })
    if (result.code === 429) break
    assert.equal(result.code, 401)
  }
  assert.equal(result.code, 429)
  assert.equal((await request(page, '/auth/logout', 'POST')).code, 204)
  assert.ok(!(await context.cookies()).some(item => item.name === cookie.name))
  assert.equal((await request(page, '/auth/me')).code, 401)
  assert.equal((await raw('/auth/me', 'GET', cookieHeader)).statusCode, 401)
  console.log('PASS account rate limit, Retry-After, identity separation and server-side logout revocation')
} finally {
  await browser.close()
}
