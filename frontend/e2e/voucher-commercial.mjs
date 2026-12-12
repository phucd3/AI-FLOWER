import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'

const { chromium } = await import(process.env.FLOWER_PLAYWRIGHT_MODULE || 'playwright')
const [port, executablePath, evidenceDir] = process.argv.slice(2)
assert(/^\d+$/.test(port) && Number(port) > 1024 && Number(port) <= 65535)
assert(evidenceDir)
const credentials = JSON.parse(await new Promise(resolve => {
  let data = ''
  process.stdin.setEncoding('utf8').on('data', chunk => { data += chunk }).on('end', () => resolve(data))
}))
const origin = 'https://pilot.flower.test'
const browser = await chromium.launch({ executablePath, args: ['--no-proxy-server',
  '--host-resolver-rules=MAP pilot.flower.test 127.0.0.1:' + port] })
const checks = { started: new Date().toISOString(), orders: [], browserErrors: [], counts: {} }
await mkdir(evidenceDir, { recursive: true })

async function request(page, path, method = 'GET', body) {
  return page.evaluate(async ({ path, method, body }) => {
    const marker = localStorage.getItem('flowerai_browser_session')
    const headers = { 'Content-Type': 'application/json' }
    if (marker && path !== '/auth/me') headers['X-AI-Flower-Session'] = marker
    const result = await fetch('/api/v1' + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
    return { status: result.status, data: await result.json().catch(() => null) }
  }, { path, method, body })
}

function checked(reply, code = 200) {
  assert.equal(reply.status, code, JSON.stringify(reply.data?.detail ?? null))
  return reply.data
}

async function login(role) {
  const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' })
  await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort())
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  page.on('pageerror', error => checks.browserErrors.push({ role, type: error.name }))
  await page.goto(origin + '/login')
  await page.locator('input[type=email]').fill(role.toLowerCase() + '@example.org')
  await page.locator('input[type=password]').fill(credentials[role])
  const [loginResult] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/v1/auth/login') && response.request().method() === 'POST'),
    page.locator('form button.authSubmit').click(),
  ])
  assert.equal(loginResult.status(), 204)
  assert.equal(checked(await request(page, '/auth/me')).role, role)
  return page
}

const voucherRegion = page => page.getByRole('region', { name: 'Mã ưu đãi' })
const voucherForm = page => page.getByRole('form', { name: 'Tạo voucher' })
const voucherReply = page => page.waitForResponse(response =>
  new URL(response.url()).pathname === '/api/v1/vouchers' && response.request().method() === 'POST')
async function createVoucher(page, role, shop, { code, percentage = false, sku = false }) {
  await page.goto(origin + (role === 'ADMIN' ? '/admin?tab=vouchers' : '/seller?tab=vouchers'))
  const panel = voucherRegion(page)
  await panel.getByRole('button', { name: 'Tạo voucher', exact: true }).click()
  const form = voucherForm(page)
  await form.getByLabel('Mã voucher').fill(code)
  await form.getByLabel('Tên voucher').fill('Fixture voucher kiểm toán')
  if (role === 'ADMIN') await form.getByRole('combobox', { name: 'Phạm vi', exact: true }).selectOption('SHOP')
  const shops = form.locator('#voucher-shop_id')
  await shops.locator('option[value="' + shop + '"]').waitFor({ state: 'attached' })
  const options = await shops.locator('option').evaluateAll(items => items.map(item => item.value))
  assert(options.includes(String(shop)))
  if (role === 'SELLER') assert.deepEqual(options, ['', String(shop)])
  await shops.selectOption(String(shop))
  await form.getByRole('combobox', { name: 'Cách giảm giá', exact: true }).selectOption(percentage ? 'PERCENTAGE' : 'FIXED')
  await form.getByLabel('Mức giảm').fill(percentage ? '10' : '20000')
  await form.getByLabel('Tổng lượt dùng').fill('5')
  await form.getByRole('combobox', { name: 'Đối tượng áp dụng', exact: true }).selectOption('SELECTED')
  await form.getByRole('combobox', { name: 'Nguồn tài trợ', exact: true }).selectOption('SELLER')
  await form.getByRole('textbox', { name: 'Ngân sách (đ)', exact: true }).fill('100000')
  await form.getByRole('searchbox', { name: /Tìm sản phẩm/ }).fill('Fixture Rose')
  await form.getByRole('button', { name: 'Tìm sản phẩm', exact: true }).click()
  const select = form.getByRole('checkbox', { name: sku ? /SKU TEST-ROSE/ : /Cả sản phẩm · Fixture Rose/ })
  await select.check()
  const [response] = await Promise.all([voucherReply(page), form.getByRole('button', { name: 'Lưu voucher' }).click()])
  assert.equal(response.status(), 201, JSON.stringify((await response.json()).detail ?? null))
  const row = await response.json()
  assert.equal(row.shop_id, shop)
  assert.equal(row.is_active, true)
  console.log('PASS browser created ' + role + ' voucher')
  await panel.getByRole('status').filter({ hasText: 'Đã tạo voucher ' + code }).waitFor()
  await panel.getByRole('heading', { name: new RegExp(code) }).waitFor()
  checks.counts[role] = row.id
  await page.screenshot({ path: join(evidenceDir, role.toLowerCase() + '-voucher.png'), animations: 'disabled' })

  // An existing code is refused by the Backend. Readback proves it did not create a second voucher.
  await panel.getByRole('button', { name: 'Tạo voucher', exact: true }).click()
  await form.getByLabel('Mã voucher').fill(code)
  await form.getByLabel('Tên voucher').fill('Fixture giữ dữ liệu')
  await form.getByLabel('Mức giảm').fill('10')
  if (role === 'SELLER') await form.locator('#voucher-shop_id').selectOption(String(shop))
  const [duplicate] = await Promise.all([voucherReply(page), form.getByRole('button', { name: 'Lưu voucher' }).click()])
  assert.equal(duplicate.status(), 409)
  await form.getByText('Mã voucher đã tồn tại.').waitFor()
  assert.equal(await form.getByLabel('Tên voucher').inputValue(), 'Fixture giữ dữ liệu')
  assert.equal(checked(await request(page, '/vouchers')).filter(item => item.code === code).length, 1)
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
  }
  await form.getByRole('button', { name: 'Hủy', exact: true }).click()
  console.log('PASS browser refused duplicate ' + role + ' code and kept form values')
  const search = panel.getByRole('searchbox', { name: 'Tìm voucher', exact: true })
  await search.fill(code.toLowerCase())
  const entry = panel.getByRole('heading', { name: new RegExp(code) })
  await entry.waitFor()
  const status = panel.getByRole('combobox', { name: 'Trạng thái', exact: true })
  await status.selectOption('Đã hết hạn')
  await entry.waitFor({ state: 'hidden' })
  await panel.getByText('Không tìm thấy voucher phù hợp.', { exact: true }).waitFor()
  await status.selectOption('Đang hiệu lực')
  await entry.waitFor()
  checks.counts[role + '_search_filter'] = true
  return row
}

async function orderWithVoucher(customer, address, products, voucher, discount) {
  for (const product of products) checked(await request(customer, '/cart/items', 'POST', {
    product_id: product.id, variant_id: product.variants[0].id, quantity: 1,
  }))
  await customer.goto(origin + '/checkout')
  await customer.getByLabel('Sổ địa chỉ đã lưu').selectOption(String(address.id))
  const date = new Date(Date.now() + 2 * 86400000 + 7 * 3600000).toISOString().slice(0, 10)
  await customer.getByLabel('Ngày giao hàng').fill(date)
  await customer.getByRole('radio', { name: /Tiêu chuẩn/i }).check()
  await customer.locator('.checkoutSlotGrid').getByRole('button', { name: /17:00-18:00/ }).click()
  await customer.getByLabel('Mã ưu đãi').fill(voucher.code)
  await customer.getByText('Giảm giá voucher (' + voucher.code + ')', { exact: true }).waitFor()
  const [response] = await Promise.all([
    customer.waitForResponse(result => new URL(result.url()).pathname === '/api/v1/orders/checkout' && result.request().method() === 'POST'),
    customer.getByRole('button', { name: /Xác nhận đặt hàng/ }).click(),
  ])
  const order = checked({ status: response.status(), data: await response.json() }, 201)
  console.log('PASS browser checkout with ' + voucher.code)
  assert.equal(Number(order.discount_amount), discount)
  assert.equal(Number(order.subtotal), 300000)
  assert.equal(Number(order.total_amount), 300000 + Number(order.delivery_fee) - discount)
  assert.equal(order.payment.method, 'COD')
  assert.equal(order.payment.status, 'PENDING')
  await customer.waitForURL(origin + '/orders/' + order.id)
  checks.orders.push({ id: order.id, voucher: voucher.code, discount, goods: 300000, fee: Number(order.delivery_fee), total: Number(order.total_amount) })
}

try {
  const seller = await login('SELLER')
  const admin = await login('ADMIN')
  const customer = await login('CUSTOMER')
  const mode = checked(await request(customer, '/storefront-mode'))
  assert.equal(mode.demo_read_only, false)
  assert.notEqual(mode.operations?.operational_guard, true)
  const fixture = checked(await request(seller, '/seller/products')).find(row => row.name === 'Fixture Rose')
  assert(fixture?.variants?.[0]?.sku === 'TEST-ROSE')
  const excluded = checked(await request(seller, '/seller/products', 'POST', {
    name: 'Fixture Mixed Cart', base_price: 120000,
    variants: [{ name: 'Fixture noneligible', price: 120000, sku: 'TEST-MIXED', stock_quantity: 10 }],
  }), 201)
  const pickupUrl = '/admin/routing-locations/shop/' + fixture.shop_id
  const pickup = checked(await request(admin, pickupUrl))
  checked(await request(admin, pickupUrl, 'PUT', { fingerprint: pickup.fingerprint, evidence_reference: 'Fixture voucher TEST' }))
  const place = checked(await request(customer, '/locations/address-place', 'POST', { ref_id: 'auto:fixture' }))
  const address = checked(await request(customer, '/customer/addresses', 'POST', {
    recipient_name: 'Nguyễn An', recipient_phone: '0900000002', address: place.address, city: place.city, district: place.district,
    latitude: place.latitude, longitude: place.longitude, is_default: true,
    location_verification_token: place.location_verification_token, location_verification_confirmed: true,
  }), 201)
  assert.equal(address.routing_verified, true)
  const forged = { code: 'TEST-FOREIGN', name: 'Fixture', discount_type: 'FIXED', discount_value: '100',
    scope: 'SHOP', shop_id: 2000000000 }
  checked(await request(seller, '/vouchers', 'POST', forged), 403)
  checked(await request(customer, '/vouchers', 'POST', forged), 403)
  const invalid = checked(await request(seller, '/vouchers', 'POST', { ...forged, shop_id: fixture.shop_id, usage_limit: true }), 422)
  assert.deepEqual(invalid.detail, [{ loc: ['body', 'usage_limit'], type: 'int_type' }])
  assert.equal(checked(await request(admin, '/vouchers')).filter(row => row.code === forged.code).length, 0)

  const createdBySeller = await createVoucher(seller, 'SELLER', fixture.shop_id, { code: 'TEST-SELLER-SKU', sku: true })
  assert.deepEqual(createdBySeller.variant_ids, [fixture.variants[0].id])
  await orderWithVoucher(customer, address, [fixture, excluded], createdBySeller, 20000)
  const createdByAdmin = await createVoucher(admin, 'ADMIN', fixture.shop_id, { code: 'TEST-ADMIN-PRODUCT', percentage: true })
  assert.deepEqual(createdByAdmin.product_ids, [fixture.id])
  await orderWithVoucher(customer, address, [fixture, excluded], createdByAdmin, 18000)
  const list = checked(await request(admin, '/vouchers'))
  for (const row of [createdByAdmin, createdBySeller]) {
    assert.equal(list.find(item => item.id === row.id)?.used_count, 1)
  }
  assert.deepEqual(checks.browserErrors, [])
  checks.passed = true
  console.log('PASS Admin and Seller voucher UI, rejected duplicates/ownership, and two COD mixed-cart checkouts')
} finally {
  checks.finished = new Date().toISOString()
  await writeFile(join(evidenceDir, 'browser.json'), JSON.stringify(checks, null, 2), 'utf8')
  await browser.close()
}
