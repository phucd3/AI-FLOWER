import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright'

const [executablePath, origin = 'http://127.0.0.1:5239', screenshots] = process.argv.slice(2)
assert(executablePath && /^http:\/\/127\.0\.0\.1:\d+$/u.test(origin), 'Use local Chrome and a loopback commercial-style Vite server')
if (screenshots) await mkdir(screenshots, { recursive: true })
const browser = await chromium.launch({ executablePath })
try {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, permissions: ['geolocation'],
    geolocation: { latitude: 10.773541, longitude: 106.701298, accuracy: 13 } })
  const page = await context.newPage()
  const oldAddress = { id: 901, recipient_name: 'Khách Kiểm Thử', recipient_phone: '0900000001',
    address: '10 Đường Cũ', city: 'Hà Nội', district: '', latitude: 21.03, longitude: 105.85,
    routing_verified: false, is_default: true }
  const writes = [], reverse = [], quotes = [], estimates = [], submissions = []
  const cart = [{ id: 41, product_id: 41, variant_id: 41, shop_id: 7, name: 'Bó hoa QA', variant_name: 'Mẫu QA', quantity: 1,
    shop_name: 'Shop QA', availability_type: 'IN_STOCK', stock_quantity: 3, unit_price: 140000,
    line_total: 140000, options: [], option_ids: [] }]
  const deliveryDate = new Date(Date.now() + 2 * 86400000).toISOString().slice(0, 10)
  const coordinate = { latitude: 10.773541, longitude: 106.701298 }
  const proof = 'synthetic-reverse-fixture'
  let returnedVerification = false
  await page.route('**/*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin !== origin) return route.abort()
    if (!url.pathname.startsWith('/api/v1/')) return route.continue()
    const path = url.pathname.slice('/api/v1'.length)
    const ok = json => route.fulfill({ json })
    if (path === '/auth/me') return ok({ id: 71, role: 'CUSTOMER', full_name: 'Khách Kiểm Thử' })
    if (path === '/storefront-mode') return ok({ demo_read_only: false, academic_test: true, operations: { operational_guard: true, cod_checkout: true } })
    if (path === '/cart') return ok({ items: cart })
    if (path === '/customer/addresses') return ok([oldAddress])
    if (path === '/locations/address-reverse') {
      const body = request.postDataJSON()
      reverse.push(body)
      return ok({ ...body, street_detail: '20 Đường QA', ward: 'phường Bến Nghé', city: 'Hồ Chí Minh', district: '',
        location_verification_token: proof, verification_source: 'VIETMAP_REVERSE_V4' })
    }
    if (path === '/customer/addresses/901' && request.method() === 'PUT') {
      const body = request.postDataJSON()
      writes.push(body)
      return ok({ ...oldAddress, ...body, routing_verified: returnedVerification, location_verification_token: null })
    }
    if (path === '/delivery-slots') return ok({ checkout_allowed: true, server_time: new Date().toISOString(),
      slots: [{ slot: '19:00-20:00', available: true, remaining_capacity: 3 }] })
    if (path === '/delivery-estimate') {
      estimates.push(url.searchParams.get('address_id'))
      return ok({ fees: { EXPRESS: 15000, STANDARD: 9000 } })
    }
    if (path === '/delivery-quote') {
      quotes.push(Object.fromEntries(url.searchParams))
      return ok({ eligible: true, fee: 15000, subtotal: 140000, total_amount: 155000,
        quote_expires_at: new Date(Date.now() + 300000).toISOString(), delivery_quote_token: 'synthetic-quote-fixture' })
    }
    if (path === '/orders/checkout' && request.method() === 'POST') {
      submissions.push(request.postDataJSON())
      return route.fulfill({ status: 409, json: { detail: 'Dữ liệu kiểm thử không tạo đơn hàng' } })
    }
    if (path === '/payments/payos/availability') return ok({ available: false })
    return ok([])
  })

  await page.goto(origin + '/checkout?items=41')
  const input = page.getByLabel('Địa chỉ chi tiết', { exact: true })
  await page.getByText('10 Đường Cũ, Hà Nội', { exact: true }).waitFor()
  const gps = page.getByRole('button', { name: 'Dùng vị trí hiện tại' })
  await gps.click()
  await page.getByText(/VIETMAP tìm thấy địa chỉ gần ghim/).waitFor()
  assert.deepEqual(reverse, [coordinate])
  assert.equal(await input.inputValue(), '20 Đường QA')
  assert.equal(await page.getByLabel('Tỉnh / Thành phố *').inputValue(), 'Hồ Chí Minh')
  const confirm = page.getByRole('checkbox', { name: /Tôi đã kiểm tra bản đồ/ })
  const save = page.getByRole('button', { name: 'Lưu điểm giao đã xác nhận' })
  assert(await save.isDisabled())
  await confirm.check()
  await save.click()
  await page.getByText(/Địa chỉ đã lưu/).waitFor()
  await page.locator('#checkout-date').fill(deliveryDate)
  await page.getByRole('button', { name: /19:00-20:00/ }).click()
  assert.equal(estimates.length, 0)
  assert.equal(quotes.length, 0)

  returnedVerification = true
  await page.getByRole('button', { name: 'Tra địa chỉ từ ghim' }).click()
  await page.getByText(/VIETMAP tìm thấy địa chỉ gần ghim/).waitFor()
  await confirm.check()
  await save.click()
  await page.getByText('Điểm giao đã được xác minh.', { exact: true }).waitFor()
  assert.deepEqual(writes.map(body => ({ latitude: body.latitude, longitude: body.longitude })), [coordinate, coordinate])
  assert(writes.every(body => body.location_verification_confirmed === true && body.location_verification_token === proof))
  const submit = page.getByRole('button', { name: /Xác nhận đặt hàng/ })
  await submit.locator('xpath=self::button[not(@disabled)]').waitFor()
  await page.getByText('Còn 3 chỗ', { exact: true }).waitFor()
  assert(estimates.every(id => id === '901') && estimates.length > 0)
  assert(quotes.every(query => query.address_id === '901' && query.time_slot === '19:00-20:00') && quotes.length > 0)
  if (screenshots) await page.screenshot({ path: join(screenshots, 'checkout-verified-mobile.png'), fullPage: true })

  await submit.click()
  await page.getByText('Dữ liệu kiểm thử không tạo đơn hàng', { exact: true }).waitFor()
  assert.equal(submissions.length, 1)
  const [order] = submissions
  assert.deepEqual({ latitude: order.latitude, longitude: order.longitude }, coordinate)
  assert.equal(order.address_id, 901)
  assert.equal(order.requested_time_slot, '19:00-20:00')
  assert.equal(order.payment_method, 'COD')
  assert.equal(Number(order.expected_total), 155000)
  assert.equal(order.delivery_quote_token, 'synthetic-quote-fixture')

  const staleQuoteCount = quotes.length
  await input.fill('22 Đường mới QA')
  assert(await submit.isDisabled())
  assert.equal(quotes.length, staleQuoteCount)
  assert.equal(submissions.length, 1)
  assert(await page.getByRole('button', { name: 'Lưu địa chỉ chưa xác minh' }).isVisible())
  if (screenshots) await page.screenshot({ path: join(screenshots, 'checkout-address-edited-mobile.png'), fullPage: true })
  console.log('PASS isolated checkout fixture: exact GPS, reverse, explicit confirmation, verified-only fees and stale quote invalidation; no order or provider call')
} finally {
  await browser.close()
}
