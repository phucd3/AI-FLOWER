import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { randomUUID } from 'node:crypto'

const origin = new URL(process.argv[3])
assert.equal(origin.hostname, '127.0.0.1')
const { password } = JSON.parse(readFileSync(0, 'utf8'))
const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const browser = await chromium.launch({ executablePath: process.env.BROWSER_EXECUTABLE || undefined, headless: true })

try {
  const localOnly = route => {
    const url = new URL(route.request().url())
    return url.origin === origin.origin || !['http:', 'https:'].includes(url.protocol)
      ? route.continue() : route.abort()
  }
  const context = await browser.newContext()
  await context.route('**/*', localOnly)
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  const errors = []
  page.on('pageerror', e => errors.push(e.name))
  page.on('dialog', dialog => dialog.accept())
  const open = path => page.goto(new URL(path, origin).href, { waitUntil: 'domcontentloaded' })
  const watch = (path, method) => page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/v1' + path && response.request().method() === method)

  async function checkLayout(label, control) {
    const original = page.viewportSize()
    for (const width of [320, 360, 375, 390, 414, 430, 768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 900 })
      await control.evaluate(element => element.scrollIntoView({ block: 'center', behavior: 'instant' }))
      const box = await control.boundingBox()
      assert.ok(box && box.width > 0 && box.x >= -1 && box.x + box.width <= width + 1,
        label + ' control fits at ' + width)
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)
      assert.equal(overflow, false, label + ' has no horizontal overflow at ' + width)
      const obstruction = await control.evaluate(element => {
        const rect = element.getBoundingClientRect()
        const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2)
        return element.contains(hit) ? null : hit?.tagName + '.' + hit?.className
      })
      assert.equal(obstruction, null, label + ' control is unobstructed at ' + width)
    }
    await page.setViewportSize(original)
  }

  async function privateFill(locator, value) {
    try { await locator.fill(value) }
    catch { throw new Error('Unable to fill the password field in this test session') }
  }
  async function signIn(target) {
    await target.goto(new URL('/login', origin).href, {waitUntil:'domcontentloaded'})
    await target.locator('input[type=email]').fill('customer@example.com')
    await privateFill(target.locator('input[type=password]'), password)
    await target.locator('form button.authSubmit').click()
    await target.waitForURL(origin.origin + '/')
  }
  await signIn(page)

  async function checkUnusableQuoteAndSlots(confirm) {
    const slots = url => url.pathname === '/api/v1/delivery-slots'
    let release
    const hold = new Promise(resolve => { release = resolve })
    await page.route(slots, async route => {
      await hold
      await route.abort('failed')
    })
    await page.reload({waitUntil:'domcontentloaded'})
    await page.getByText('Đang kiểm tra khung giờ…', {exact:true}).waitFor()
    assert.ok(await confirm.isDisabled())
    release()
    const retrySlots = page.getByRole('button', {name:'Tải lại lịch giao'})
    await retrySlots.waitFor()
    await page.unroute(slots)
    const deliveryDate = await page.locator('#checkout-date').inputValue()
    await page.route(slots, route => route.fulfill({json: {
      delivery_date: deliveryDate,
      server_time: new Date(deliveryDate + 'T12:05:00+07:00').toISOString(),
      slots: [
        {slot:'08:00-09:00', available:true, remaining_capacity:3, shops:[]},
        {slot:'17:00-18:00', available:false, remaining_capacity:0, shops:[{reason:'full'}]},
      ],
    }}))
    await retrySlots.click()
    const slot = page.locator('#checkout-slot')
    for (const label of ['08:00-09:00 · Đã qua', '17:00-18:00 · Đầy']) {
      const option = slot.getByText(label, {exact:true})
      await option.waitFor({state:'attached'})
      assert.ok(await option.isDisabled())
    }
    assert.ok(await confirm.isDisabled())
    await page.unroute(slots)

    const quote = url => url.pathname === '/api/v1/delivery-quote'
    await page.route(quote, route => route.abort('failed'))
    await page.reload({waitUntil:'domcontentloaded'})
    const retryQuote = page.getByRole('button', {name:'Tính lại phí giao'})
    await retryQuote.waitFor()
    assert.ok(await confirm.isDisabled())
    await page.unroute(quote)
    await page.route(quote, route => {
      const url = new URL(route.request().url())
      for (const field of ['address_id', 'latitude', 'longitude']) url.searchParams.delete(field)
      return route.continue({url: url.href})
    })
    const [missing] = await Promise.all([watch('/delivery-quote', 'GET'), retryQuote.click()])
    assert.equal(missing.status(), 422)
    await page.getByText(/Địa chỉ nhận hoa chưa có tọa độ/).waitFor()
    assert.ok(await confirm.isDisabled())
    await page.unroute(quote)
    const [recovered] = await Promise.all([watch('/vouchers/validate', 'POST'), retryQuote.click()])
    assert.equal(recovered.status(), 200)
    console.log('PASS slot loading, network retry, expired/full slots, missing coordinates and quote recovery')
    return recovered.json()
  }

  async function checkout(method) {
    await open('/product/1')
    const [added] = await Promise.all([watch('/cart/items', 'POST'), page.getByRole('button', {name:/Thêm vào giỏ/}).click()])
    assert.equal(added.ok(), true)
    await open('/cart')
    await page.getByRole('heading', {name:'Hoa trong giỏ'}).waitFor()
    const checkoutButton = page.getByRole('button', {name:/Tiến hành thanh toán/})
    await checkLayout('Cart', checkoutButton)
    await page.getByRole('textbox', {name:'Mã ưu đãi'}).fill('FLOWER25')
    const [preview] = await Promise.all([
      watch('/vouchers/validate', 'POST'),
      checkoutButton.click(),
    ])
    assert.equal(preview.status(), 200)
    const params = new URL(preview.url()).searchParams
    assert.equal(params.get('address_id'), '1')
    assert.equal(params.get('delivery_type'), 'EXPRESS')
    assert.ok(params.get('cart_item_ids'))
    let voucher = await preview.json()
    assert.equal(Number(voucher.discount_amount), 25000)
    await page.getByText('Giảm giá voucher (FLOWER25)', {exact:true}).waitFor()
    assert.equal(await page.locator('input[name="deliveryType"]').count(), 2)
    assert.equal(await page.getByRole('radio', {name: /VietQR/}).isDisabled(), true)
    assert.equal(await page.locator('input[name="payMethod"]:enabled').count(), 2)
    for (const option of await page.getByRole('radio', {name: /MoMo|thẻ ngân hàng/i}).all()) {
      assert.ok(await option.isDisabled())
    }
    const standard = page.getByRole('radio', {name:'Giao tiêu chuẩn', exact:true})
    const fast = page.getByRole('radio', {name:'Giao nhanh', exact:true})
    assert.equal(await fast.isChecked(), true)
    if (method === 'COD') {
      const standardResponse = path => page.waitForResponse(response => {
        const url = new URL(response.url())
        return url.pathname.endsWith(path) && url.searchParams.get('delivery_type') === 'STANDARD'
      })
      const [standardQuote, standardVoucher] = await Promise.all([
        standardResponse('/delivery-quote'), standardResponse('/vouchers/validate'), standard.check(),
      ])
      const price = await standardQuote.json()
      const fastFee = Number(voucher.total) + Number(voucher.discount_amount) - Number(voucher.subtotal)
      assert.equal(price.eligible, true)
      assert.equal(price.tariff_configured, true)
      assert.equal(Number(price.fee), fastFee * 0.6)
      voucher = await standardVoucher.json()
      await page.getByText('Giảm giá voucher (FLOWER25)', {exact:true}).waitFor()
    }
    await page.getByRole('radio', {name: method === 'COD' ? /Thanh toán tiền mặt/ : /Ví điện tử AI FLOWER/}).check()
    const confirm = page.getByRole('button', {name:/Xác nhận đặt hàng/})
    if (method === 'WALLET') voucher = await checkUnusableQuoteAndSlots(confirm)
    await checkLayout('Checkout', confirm)
    const [created] = await Promise.all([
      watch('/orders/checkout', 'POST'),
      confirm.click(),
    ])
    assert.equal(created.status(), 201)
    const order = await created.json()
    assert.equal(order.payment.method, method)
    assert.equal(order.payment.status, method === 'WALLET' ? 'PAID' : 'PENDING')
    assert.equal(order.delivery_distance_source, 'SIMULATED')
    assert.equal(Number(order.total_amount), Number(voucher.total))
    assert.equal(Number(order.total_amount), 450000 - 25000 + Number(order.delivery_fee))
    const refreshedQuote = voucher.delivery_quote
    assert.equal(Number(order.delivery_fee), Number(refreshedQuote.total_fee))
    assert.equal(Number(order.delivery_distance_km), Number(refreshedQuote.distance_km))
    assert.equal(order.delivery_type, refreshedQuote.delivery_type)
    assert.equal(order.requested_time_slot, refreshedQuote.time_slot)
    await page.waitForURL(origin.origin + '/orders/' + order.id)
    await page.reload({waitUntil:'domcontentloaded'})
    await page.getByRole('button', {name:'Hủy đơn hàng'}).waitFor()
    await page.getByRole('heading', {name:method === 'COD' ? 'Giao tiêu chuẩn' : 'Giao nhanh', exact:true}).waitFor()
    await checkLayout('Order Detail', page.getByRole('heading', {name: 'Thanh toán', exact: true}))
    await checkLayout('Delivery tracking', page.getByText(/Vận đơn:/).first())
    return order
  }
  const walletOrder = await checkout('WALLET')
  console.log('PASS saved address, Express demo quote, voucher and Wallet checkout through production UI')
  const [cancelled] = await Promise.all([
    watch('/orders/' + walletOrder.id + '/cancel', 'POST'),
    page.getByRole('button', {name:'Hủy đơn hàng'}).click(),
  ])
  assert.equal(cancelled.status(), 200)
  assert.equal((await cancelled.json()).payment_status, 'REFUNDED')
  await page.locator('aside').getByText('Đã hoàn tiền', {exact:true}).waitFor()
  await open('/wallet')
  const refunded = page.getByRole('row').filter({hasText:'+ HOÀN TIỀN'})
  const debited = page.getByRole('row').filter({hasText:'- THANH TOÁN'})
  await refunded.waitFor()
  await debited.waitFor()
  const amount = Number(walletOrder.total_amount).toLocaleString('vi-VN')
  assert.ok((await refunded.innerText()).includes('+' + amount))
  assert.ok((await debited.innerText()).includes('-' + amount))
  assert.ok((await refunded.innerText()).includes('1.000.000'))
  console.log('PASS customer cancellation with Wallet debit and matching refund visible in ledger')
  await page.setViewportSize({ width: 390, height: 900 })
  const codOrder = await checkout('COD')
  assert.equal(Number(codOrder.delivery_fee), Number(walletOrder.delivery_fee) * 0.6)
  console.log('PASS Standard COD quotes 60 percent of Fast per parcel and reuses the released voucher; customer cash remains pending')
  console.log('PASS Cart, Checkout, Order Detail and delivery tracking at 320, 360, 375, 390, 414, 430, 768, 1024 and 1440px')

  const otherContext = await browser.newContext()
  await otherContext.route('**/*', localOnly)
  const other = await otherContext.newPage()
  other.setDefaultTimeout(12000)
  other.on('pageerror', e => errors.push(e.name))
  await signIn(other)
  await other.goto(new URL('/profile', origin).href, {waitUntil:'domcontentloaded'})
  await other.getByRole('heading', {name:'Đổi mật khẩu'}).waitFor()
  await open('/profile')
  await page.getByRole('heading', {name:'Đổi mật khẩu'}).waitFor()
  const replacement = randomUUID()
  await privateFill(page.locator('input[name=current_password]'), password)
  await privateFill(page.locator('input[name=new_password]'), replacement)
  await privateFill(page.locator('input[name=confirm_password]'), replacement)
  const [changed] = await Promise.all([watch('/auth/change-password', 'POST'), page.getByRole('button', {name:'Đổi mật khẩu', exact:true}).click()])
  assert.equal(changed.status(), 200)
  await page.getByText(/Mật khẩu mới đã được lưu thành công/).waitFor()
  const [active] = await Promise.all([watch('/auth/me', 'GET'), page.reload({waitUntil:'domcontentloaded'})])
  assert.equal(active.status(), 200)
  await page.getByRole('heading', {name:'Đổi mật khẩu'}).waitFor()
  const [revoked] = await Promise.all([
    other.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/auth/me'),
    other.reload({waitUntil:'domcontentloaded'}),
  ])
  assert.equal(revoked.status(), 401)
  await other.waitForURL(origin.origin + '/login')
  await other.locator('form button.authSubmit').waitFor()
  assert.deepEqual(errors, [])
  console.log('PASS password change preserves the active profile across reload and redirects the revoked second session to login')
  await otherContext.close()
  await context.close()
} finally {
  await browser.close()
}
