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
  async function checkout(method) {
    await open('/product/1')
    const [added] = await Promise.all([watch('/cart/items', 'POST'), page.getByRole('button', {name:/Thêm vào giỏ/}).click()])
    assert.equal(added.ok(), true)
    await open('/cart')
    await page.getByRole('heading', {name:'Hoa trong giỏ'}).waitFor()
    await page.getByRole('textbox', {name:'Mã ưu đãi'}).fill('FLOWER25')
    const [preview] = await Promise.all([
      watch('/vouchers/validate', 'POST'),
      page.getByRole('button', {name:/Tiến hành thanh toán/}).click(),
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
    await page.getByRole('radio', {name: method === 'COD' ? /Thanh toán tiền mặt/ : /Ví điện tử AI-FLOWER/}).check()
    const [created] = await Promise.all([
      watch('/orders/checkout', 'POST'),
      page.getByRole('button', {name:/Xác nhận đặt hàng/}).click(),
    ])
    assert.equal(created.status(), 201)
    const order = await created.json()
    assert.equal(order.payment.method, method)
    assert.equal(order.payment.status, method === 'WALLET' ? 'PAID' : 'PENDING')
    assert.equal(order.delivery_distance_source, 'SIMULATED')
    assert.equal(Number(order.total_amount), Number(voucher.total))
    assert.equal(Number(order.total_amount), 450000 - 25000 + Number(order.delivery_fee))
    await page.waitForURL(origin.origin + '/orders/' + order.id)
    await page.reload({waitUntil:'domcontentloaded'})
    await page.getByRole('button', {name:'Hủy đơn hàng'}).waitFor()
    await page.getByRole('heading', {name:method === 'COD' ? 'Giao tiêu chuẩn' : 'Giao nhanh', exact:true}).waitFor()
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
  const codOrder = await checkout('COD')
  assert.equal(Number(codOrder.delivery_fee), Number(walletOrder.delivery_fee) * 0.6)
  console.log('PASS Standard COD quotes 60 percent of Fast per parcel and reuses the released voucher; customer cash remains pending')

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
