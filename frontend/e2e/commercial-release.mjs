import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { chromium } from 'playwright'

const [port, apiContainer, executablePath] = process.argv.slice(2)
const passwords = JSON.parse(await new Promise(resolve => {
  let data = ''
  process.stdin.setEncoding('utf8').on('data', chunk => { data += chunk }).on('end', () => resolve(data))
}))
const origin = 'https://pilot.flower.test'
const browser = await chromium.launch({ executablePath,
  args: ['--no-proxy-server', `--host-resolver-rules=MAP pilot.flower.test 127.0.0.1:${port}`] })

function request(page, path, method = 'GET', data, headers = {}) {
  return page.evaluate(async ({ path, method, data, headers }) => {
    const res = await fetch(`/api/v1${path}`, { method, headers: { 'Content-Type': 'application/json', ...headers },
      body: data === undefined ? undefined : JSON.stringify(data) })
    return { status: res.status, data: await res.json().catch(() => null) }
  }, { path, method, data, headers })
}

function evidence(page, path, field, data) {
  return page.evaluate(async ({ path, field, data }) => {
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('2d')
    context.fillStyle = data.phase === 'PICKUP' ? '#ca7590' : '#f17b44'
    context.fillRect(0, 0, 100, 100)
    const form = new FormData()
    const image = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
    form.append(field, image, 'test-evidence.png')
    for (const [key, value] of Object.entries(data)) form.append(key, value)
    const res = await fetch(`/api/v1${path}`, { method: 'POST', body: form })
    return { status: res.status, data: await res.json() }
  }, { path, field, data })
}

async function browserLogin(page, email, password, role) {
  await page.goto(origin + '/login')
  await page.locator('input[type=email]').fill(email)
  await page.locator('input[type=password]').fill(password)
  const [login] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/v1/auth/login')),
    page.locator('form button.authSubmit').click(),
  ])
  assert.equal(login.status(), 204)
  assert.equal((await request(page, '/auth/me')).data.role, role)
  const cookies = await page.context().cookies(origin)
  assert(cookies.some(cookie => cookie.name.startsWith('__Host-') && cookie.httpOnly && cookie.secure))
  assert.equal(await page.evaluate(() => localStorage.getItem('flowerai_token')), null)
}

function checked(result, status = 200) {
  assert.equal(result.status, status, JSON.stringify(result.data))
  return result.data
}

const viewports = [360, 390, 768, 1024, 1440, 1920]

async function assertFits(page, label) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
  assert(overflow <= 1, `${label} overflows by ${overflow}px at ${page.viewportSize().width}px`)
}

async function openScreen(page, path, selector, width) {
  await page.setViewportSize({ width, height: 900 })
  await page.goto(origin + path)
  await page.locator(selector).waitFor()
  await assertFits(page, path)
}

async function checkWidths(page, label, interact) {
  for (const width of viewports) {
    await page.setViewportSize({ width, height: 900 })
    await assertFits(page, label)
    if (interact) await interact()
  }
}

async function checkResponsiveScreens(customer, accounts, productId) {
  for (const [path, selector] of [
    [`/product/${productId}`, '.productDetailPage .productDetailOverview h1'], ['/cart', '.cartLine'],
    ['/checkout', '.checkoutPage .customerSummary'], ['/wallet', '.walletPage h1'],
  ]) {
    await openScreen(customer, path, selector, viewports[0])
    await checkWidths(customer, path, path === '/wallet' ? async () => {
      await customer.getByRole('button', { name: 'Xem trước nạp tiền' }).click()
      const dialog = customer.getByRole('dialog')
      const bounds = await dialog.boundingBox()
      assert(bounds && bounds.x >= 0 && bounds.x + bounds.width <= customer.viewportSize().width)
      const submit = dialog.getByRole('button', { name: 'Tiếp tục thanh toán' })
      assert(await submit.isDisabled())
      await dialog.getByRole('button', { name: 'Hủy' }).click()
      await dialog.waitFor({ state: 'hidden' })
    } : undefined)
  }
  const seller = accounts.SELLER
  await openScreen(seller, '/seller', '.sellerCenter h1', viewports[0])
  await checkWidths(seller, 'Seller overview')
  for (const name of ['Sản phẩm', 'Tồn kho', 'Ví doanh thu']) {
    await seller.getByRole('tab', { name, exact: true }).click()
    await checkWidths(seller, `Seller ${name}`)
  }
  const driver = accounts.DRIVER
  await openScreen(driver, '/driver', '.driverDashboard .driverTabs', viewports[0])
  await checkWidths(driver, 'Driver jobs')
  const admin = accounts.ADMIN
  await openScreen(admin, '/admin', '#commercial-mis-title', viewports[0])
  for (const name of [/Đội ngũ Tài xế/, /Ví & Dòng tiền/, /Đối soát Seller/]) {
    await admin.locator('.admin-tabs').getByRole('button', { name }).click()
    await checkWidths(admin, `Admin ${name}`)
  }
  console.log(`PASS commercial screens fit viewports ${viewports.join(', ')}px`)
}

try {
  const page = await browser.newPage({ ignoreHTTPSErrors: true })
  await page.goto(origin + '/terms')
  await page.getByRole('heading', { name: 'Điều khoản thương mại và quyền riêng tư' }).waitFor()
  await page.getByText('Bản dự thảo chờ Owner duyệt.').waitFor()
  for (const demo of ['/mis-demo.html', '/ecommerce-demo.html', '/academic/catalog/rose.webp']) {
    assert.equal(await page.evaluate(async path => (await fetch(path)).status, demo), 404)
  }
  await page.goto(origin + '/register')
  await page.getByRole('radio', { name: /Tài xế/ }).waitFor()
  await page.getByRole('button', { name: 'Tiếp tục với Google' }).waitFor()
  const options = await request(page, '/auth/social/registration')
  assert.equal(options.data.terms_version, 'pilot-fixture-v1')
  assert.equal(options.data.google_public, true)
  const forSignup = { full_name: 'Fixture Browser', email: 'browser-pilot@example.org', password: passwords.CUSTOMER,
    confirm_password: passwords.CUSTOMER, role: 'CUSTOMER', accept_terms: true, terms_version: options.data.terms_version }
  assert.equal((await request(page, '/auth/register', 'POST', forSignup)).status, 202)
  const otp = execFileSync('docker', ['exec', apiContainer, 'cat', '/tmp/fixture-commercial-otp'], { encoding: 'utf8' }).trim()
  assert.match(otp, /^\d{6}$/)
  assert.equal((await request(page, '/auth/verify-email', 'POST', { email: forSignup.email, code: otp, password: forSignup.password })).status, 200)
  await browserLogin(page, forSignup.email, forSignup.password, 'CUSTOMER')
  assert.equal((await request(page, '/admin/mis/overview?start=2026-11-01&end=2026-12-01')).status, 403)
  const accounts = {}
  for (const role of ['SELLER', 'DRIVER', 'ADMIN']) {
    const account = await browser.newPage({ ignoreHTTPSErrors: true })
    await browserLogin(account, `${role.toLowerCase()}@example.org`, passwords[role], role)
    accounts[role] = account
  }
  console.log('PASS Browser/Caddy commercial registration with mock email, four roles, secure cookies and admin MIS marked TEST')
  const product = checked(await request(page, '/products'))[0]
  const address = checked(await request(page, '/customer/addresses', 'POST', {
    recipient_name: 'Fixture Customer', recipient_phone: '0900000000', address: 'Fixture delivery address',
    city: 'Hồ Chí Minh', district: 'Quận 1', latitude: 10.787, longitude: 106.70,
  }), 201)
  for (const location of [`shop/${product.shop_id}`, `customer-address/${address.id}`]) {
    const path = `/admin/routing-locations/${location}`
    const { fingerprint } = checked(await request(accounts.ADMIN, path))
    assert.equal(checked(await request(accounts.ADMIN, path, 'PUT', { fingerprint, evidence_reference: 'fixture only' })).verified, true)
  }
  checked(await request(page, '/cart/items', 'POST', { product_id: product.id, variant_id: product.variants[0].id, quantity: 1 }))
  await checkResponsiveScreens(page, accounts, product.id)
  const date = new Date(Date.now() + 172800000).toISOString().slice(0, 10)
  const quote = checked(await request(page, `/delivery-quote?address_id=${address.id}&delivery_date=${date}&delivery_type=STANDARD`))
  assert(quote.eligible, JSON.stringify(quote))
  const body = { address_id: address.id, recipient_name: address.recipient_name, recipient_phone: address.recipient_phone,
    shipping_address: address.address, shipping_city: address.city, shipping_district: address.district,
    requested_delivery_date: date, requested_time_slot: '17:00-18:00', delivery_type: 'STANDARD', payment_method: 'COD',
    delivery_quote_token: quote.delivery_quote_token, expected_total: quote.total_amount }
  assert.equal((await request(page, '/orders/checkout', 'POST', body)).status, 400)
  const headers = { 'Idempotency-Key': randomUUID() }
  const order = checked(await request(page, '/orders/checkout', 'POST', body, headers), 201)
  assert.equal(order.payment.method, 'COD')
  const replay = checked(await request(page, '/orders/checkout', 'POST', body, headers))
  assert.equal(replay.id, order.id)
  const sellerOrders = checked(await request(accounts.SELLER, '/seller/orders'))
  const parcel = sellerOrders.find(row => row.order_id === order.id)
  assert(parcel)
  checked(await request(accounts.SELLER, `/seller/orders/${parcel.id}/status?status=PREPARING`, 'PATCH'))
  checked(await request(accounts.SELLER, `/seller/orders/${parcel.id}/status?status=READY`, 'PATCH'))
  const job = checked(await request(accounts.ADMIN, '/admin/delivery-jobs'))[0]
  assert(job)
  if (job.status === 'SEARCHING_DRIVER' || job.status === 'CREATED') {
    checked(await request(accounts.ADMIN, `/admin/delivery-jobs/${job.id}/assign`, 'POST', { driver_id: 1 }))
  }
  const driver = accounts.DRIVER
  const jobPath = `/drivers/jobs/${job.id}`
  checked(await request(driver, `${jobPath}/accept`, 'POST'))
  const atShop = checked(await request(driver, `${jobPath}/arrived-shop`, 'POST'))
  const coords = { latitude: 10.787, longitude: 106.70 }
  for (let i = 0; i < 2; i++) checked(await evidence(driver, `${jobPath}/photos`, 'file', { phase: 'PICKUP' }), 201)
  checked(await evidence(driver, `${jobPath}/cod-advance`, 'evidence_file', { amount: atShop.cod.goods_amount }), 201)
  checked(await request(driver, `${jobPath}/picked-up`, 'POST'))
  checked(await request(driver, `${jobPath}/arrived-customer`, 'POST'))
  const codes = checked(await request(page, `/orders/${order.id}/delivery-otp`))
  const deliveryCode = codes.jobs.find(row => row.job_id === job.id).otp_code
  assert.match(deliveryCode, /^\d{6}$/)
  let photo
  for (let i = 0; i < 2; i++) photo = checked(await evidence(driver, `${jobPath}/photos`, 'file', { ...coords, phase: 'DELIVERY' }), 201)
  assert.equal((await request(driver, `${jobPath}/complete`, 'POST', { ...coords, otp: deliveryCode === '000000' ? '111111' : '000000' })).status, 400)
  const done = checked(await request(driver, `${jobPath}/complete`, 'POST', { ...coords, otp: deliveryCode }))
  assert.equal(done.status, 'DELIVERED')
  assert.equal((await request(driver, `${jobPath}/complete`, 'POST', { ...coords, otp: deliveryCode })).status, 409)
  const cash = checked(await evidence(driver, `${jobPath}/cod-collection`, 'evidence_file', { amount: done.cod.total }), 201)
  checked(await request(accounts.ADMIN, `/admin/cod-collection/reports/${cash.report_id}/review`, 'POST', { approved: true, reason: 'fixture reconciliation' }))
  const handoff = checked(await request(driver, `${jobPath}/receipt/handoffs`, 'POST', {
    order_item_id: order.items[0].id, quantity: 1, photo_id: photo.id, handoff_at: new Date().toISOString(),
  }), 201)
  const receipt = checked(await request(page, `/orders/${order.id}/receipt`))
  const record = receipt.parcels.flatMap(parcel => parcel.items).flatMap(item => item.handoffs).find(item => item.id === handoff.id)
  checked(await request(page, `/orders/${order.id}/receipt/handoffs/${handoff.id}/confirm`, 'POST', { quantity: 1, handoff_at: record.handoff_at }))
  checked(await request(page, `/products/${product.id}/reviews`, 'POST', { order_id: order.id, rating: 5, comment: 'Fixture only' }), 201)
  const today = new Date(Date.now() + 7 * 3600000).toISOString().slice(0, 10)
  const tomorrow = new Date(Date.now() + 86400000 + 7 * 3600000).toISOString().slice(0, 10)
  const mis = checked(await request(accounts.ADMIN, `/admin/mis/overview?start=${today}&end=${tomorrow}`))
  assert.equal(mis.data_mode, 'TEST')
  assert.equal(mis.metrics.orders, 1)
  assert.equal(Number(mis.metrics.placed_order_value_vnd), Number(order.total_amount))
  assert.equal(Number(mis.metrics.gross_external_collections_vnd), Number(order.total_amount))
  assert.equal(Number(mis.metrics.reconciled_cod_cash_vnd), Number(order.total_amount))
  assert.equal(mis.metrics.reviews_submitted, 1)
  assert.equal(mis.orders_by_source.length, 1)
  assert.equal(mis.orders_by_source[0].source, 'TEST')
  assert.equal(mis.orders_by_source[0].orders, 1)
  assert.equal(Number(mis.orders_by_source[0].gross_external_collections_vnd), Number(order.total_amount))
  const admin = accounts.ADMIN
  await openScreen(admin, '/admin', '#commercial-mis-title', 360)
  const filter = admin.locator('.mis-filter')
  await filter.locator('input[type=date]').nth(0).fill(today)
  await filter.locator('input[type=date]').nth(1).fill(tomorrow)
  await filter.getByRole('button', { name: 'Xem báo cáo' }).click()
  const orderChart = admin.getByRole('region', { name: 'Số đơn đã đặt' })
  await orderChart.getByText('TEST', { exact: true }).waitFor()
  assert.equal(await orderChart.locator('strong').textContent(), String(mis.orders_by_source[0].orders))
  const paymentChart = admin.getByRole('region', { name: 'Tiền thu COD và payOS trước hoàn' })
  const expectedPayment = new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND' }).format(order.total_amount)
  assert.equal(await paymentChart.locator('strong').textContent(), expectedPayment)
  await checkWidths(admin, 'Admin MIS report')
  await admin.locator('.admin-tabs').getByRole('button', { name: /Toàn bộ Đơn hàng/ }).click()
  await orderChart.waitFor({ state: 'hidden' })
  await admin.locator('.admin-tabs').getByRole('button', { name: /Tổng quan & AI Copilot/ }).click()
  await orderChart.getByText('TEST', { exact: true }).waitFor()
  const csv = await accounts.ADMIN.evaluate(async ({ today, tomorrow }) => {
    const query = new URLSearchParams({ start: today, end: tomorrow, format: 'csv' })
    const response = await fetch(`/api/v1/admin/mis/overview?${query}`)
    if (!response.ok) throw new Error('Admin CSV request failed')
    return response.text()
  }, { today, tomorrow })
  assert(csv.includes(`${today},${tomorrow},TEST,orders,1`))
  console.log('PASS browser HTTP: catalog, cart, VIETMAP fixture quote, COD replay, Seller, Driver, photos, OTP, receipt, review and MIS')

  for (const entry of [
    { role: 'SELLER', phone: '0901000001', business_name: 'Synthetic Shop', shop_address: 'Fixture only' },
    { role: 'DRIVER', phone: '0901000002', vehicle_type: 'MOTORBIKE', vehicle_number: 'FIXTURE', service_area: 'Fixture only' },
  ]) {
    const applicant = await browser.newPage({ ignoreHTTPSErrors: true })
    await applicant.goto(origin + '/register')
    const email = `pending-${entry.role.toLowerCase()}@example.org`
    checked(await request(applicant, '/auth/register', 'POST', { ...forSignup, ...entry, email }), 202)
    const code = execFileSync('docker', ['exec', apiContainer, 'cat', '/tmp/fixture-commercial-otp'], { encoding: 'utf8' }).trim()
    checked(await request(applicant, '/auth/verify-email', 'POST', { email, code, password: forSignup.password }))
    await browserLogin(applicant, email, forSignup.password, entry.role)
    const endpoint = entry.role === 'SELLER' ? '/seller/products' : '/drivers/jobs'
    assert.equal((await request(applicant, endpoint)).status, 403)
    const me = checked(await request(applicant, '/auth/me'))
    checked(await request(accounts.ADMIN, `/admin/onboarding/${me.id}/decision`, 'POST', { status: 'APPROVED', expected_status: 'PENDING' }))
    checked(await request(applicant, endpoint))
    await applicant.close()
  }

  const google = await browser.newPage({ ignoreHTTPSErrors: true })
  await google.goto(origin + '/register')
  const oauth = checked(await request(google, '/auth/social/google/start', 'POST', { action: 'register', terms_version: 'pilot-fixture-v1', role: 'ADMIN' }))
  const authURL = new URL(oauth.authorization_url)
  const details = authURL.searchParams
  assert.equal(details.get('code_challenge_method'), 'S256')
  const providerCode = Buffer.from(JSON.stringify({ email: 'fixture-google@gmail.com', subject: 'commercial-fixture-1', test: 'role',
    nonce: details.get('nonce'), challenge: details.get('code_challenge') })).toString('base64url')
  const callback = new URL(details.get('redirect_uri'))
  callback.search = new URLSearchParams({ code: providerCode, state: details.get('state') })
  await google.goto(callback.href)
  assert.equal(checked(await request(google, '/auth/me')).role, 'CUSTOMER')
  await google.goto(callback.href)
  assert.equal(new URL(google.url()).searchParams.get('social'), 'invalid')
  console.log('PASS Seller/Driver pending denied then Admin approval; signed Google fixture creates only Customer, callback replay denied')
} finally {
  await browser.close()
}
