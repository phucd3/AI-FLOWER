import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const origin = new URL(process.argv[2] || 'http://127.0.0.1:4173')
assert.equal(origin.hostname, '127.0.0.1', 'Browser fixtures must run on loopback')
const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const browser = await chromium.launch({ executablePath: process.env.BROWSER_EXECUTABLE || undefined, headless: true })
const widths = [[320,720],[360,800],[375,812],[390,844],[414,896],[430,932],
  [768,1024],[1024,768],[1280,800],[1440,900],[1920,1080]]
const product = {
  id: 1, name: 'Bó hoa hồng với tên đủ dài để kiểm tra thẻ sản phẩm',
  base_price: 125000, description: 'Bó hoa dùng trong kiểm thử.', shop_id: 1, shop_name: 'Cửa hàng thử',
  image_url: '/media/rose.svg', image_urls: ['/media/rose.svg?cacheBust=1'],
  variants: [{ id: 1, name: 'Mẫu gốc', price: 125000, stock_quantity: 8, image_urls: ['/media/rose.svg'] },
    { id: 2, name: 'Mẫu khác', price: 175000, stock_quantity: 9, image_urls: ['/media/tulip.svg'] }],
}
const products = Array.from({ length: 6 }, (_, i) => ({ ...product, id: i + 1 }))
const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><rect width="20" height="20" fill="#f0dbd8"/></svg>'
const future = new Date(Date.now() + 24 * 3600000).toISOString().slice(0, 10)

async function fixture(viewport, role = 'CUSTOMER', signedIn = true) {
  const context = await browser.newContext({ viewport })
  if (signedIn) await context.addInitScript(() => localStorage.setItem('flowerai_token', 'local-browser-fixture'))
  const page = await context.newPage()
  const failures = []
  let shop = null
  let resendCount = 0
  let providerRequests = 0
  page.on('pageerror', error => failures.push(error.name))
  await page.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin.origin) return route.abort()
    const p = url.pathname
    if (p.startsWith('/media/')) return route.fulfill({ contentType: 'image/svg+xml', body: svg })
    if (!p.startsWith('/api/v1/')) return route.continue()
    const method = route.request().method()
    const json = (value, status = 200) => route.fulfill({ json: value, status })
    if (p.endsWith('/products')) return json(products)
    if (p.endsWith('/auth/me')) return json({ id: 1, role, full_name: 'Tài khoản thử' })
    if (p.endsWith('/auth/register')) return json({ email_verification_required: true }, 202)
    if (p.endsWith('/auth/verify-email')) return route.request().postDataJSON().code === '624315'
      ? json({}) : json({ detail: 'Mã OTP không đúng.' }, 400)
    if (p.endsWith('/auth/resend-verification')) { resendCount++; return json({ message: 'Đã gửi lại mã.' }) }
    if (p.endsWith('/auth/login')) return json({ access_token: 'local-browser-fixture' })
    if (p.endsWith('/auth/logout')) return json({})
    if (p.endsWith('/cart')) return json({ items: [{ id: 1, product_id: 1, variant_id: 1,
      name: product.name, shop_name: product.shop_name, shop_id: 1, quantity: 1, unit_price: 125000,
      line_total: 125000, stock_quantity: 8 }] })
    if (p.endsWith('/payments/payos/availability')) return json({ available: false })
    if (p.includes('/payments/payos')) { providerRequests++; return json({}, 503) }
    if (p.endsWith('/delivery-slots')) return json({ server_time: new Date().toISOString(), slots: [
      { slot: '17:00-18:00', available: false, shops: [{ reason: 'full' }] },
      { slot: '18:00-19:00', available: true, remaining_capacity: 2 },
    ] })
    if (p.endsWith('/delivery-quote')) return json({ eligible: false, reason: 'DESTINATION_UNVERIFIED' })
    if (p.endsWith('/wallet/me')) return json({ balance: 0, demo_topup_enabled: false })
    if (p.endsWith('/seller/shop')) {
      if (method === 'PUT') {
        shop = { id: 1, ...route.request().postDataJSON() }
        return json(shop)
      }
      return shop ? json(shop) : json({ detail: 'Shop chưa được tạo' }, 404)
    }
    return json([])
  })
  const open = path => page.goto(new URL(path, origin).href, { waitUntil: 'domcontentloaded' })
  const finish = async () => {
    assert.deepEqual(failures, [])
    assert.equal(providerRequests, 0)
    await context.close()
  }
  return { page, open, finish, context, resendCount: () => resendCount }
}

try {
  for (const [width, height] of widths) {
    const { page, open, finish } = await fixture({ width, height }, 'CUSTOMER', false)
    await open('/')
    const grid = page.locator('.marketplaceProductGrid').first()
    await grid.locator('.productCard').first().waitFor()
    const metrics = await grid.evaluate(element => ({
      columns: getComputedStyle(element).gridTemplateColumns.split(' ').length,
      overflow: document.documentElement.scrollWidth > innerWidth + 1,
      cardsOverflow: [...element.querySelectorAll('.productCard')].some(card => card.scrollWidth > card.clientWidth + 1),
    }))
    if (width < 768) assert.equal(metrics.columns, 2, 'mobile product columns at ' + width)
    assert.equal(metrics.overflow, false, 'page overflow at ' + width)
    assert.equal(metrics.cardsOverflow, false, 'product card overflow at ' + width)
    await finish()
    console.log('PASS storefront viewport ' + width + 'x' + height)
  }
  const checkout = await fixture({ width: 390, height: 844 })
  await checkout.open('/product/1')
  await checkout.page.getByRole('button', { name: /^Xem ảnh/ }).first().waitFor()
  assert.equal(await checkout.page.getByRole('button', { name: /^Xem ảnh/ }).count(), 2)
  assert.match(await checkout.page.locator('.productGalleryView img').getAttribute('src'), /rose/)
  await checkout.page.getByRole('button', { name: /Mẫu khác/ }).click()
  assert.match(await checkout.page.locator('.productGalleryView img').getAttribute('src'), /tulip/)
  await checkout.page.getByRole('button', { name: 'Xem ảnh 1', exact: true }).click()
  assert.match(await checkout.page.locator('.productGalleryView img').getAttribute('src'), /rose/)
  assert.equal(await checkout.page.locator('.productGalleryView').count(), 1)
  await checkout.open('/checkout')
  await checkout.page.locator('#checkout-date').fill(future)
  const slots = checkout.page.locator('#checkout-slot')
  await slots.locator('option[value="18:00-19:00"]').waitFor({ state: 'attached' })
  assert.equal(await slots.locator('option[value="17:00-18:00"]').isDisabled(), true)
  assert.equal(await checkout.page.getByRole('radio', { name: /VietQR/ }).isDisabled(), true)
  assert.equal(await checkout.page.getByRole('radio', { name: /Ví MoMo/ }).isDisabled(), true)
  assert.equal(await checkout.page.getByRole('radio', { name: /Thẻ ngân hàng/ }).isDisabled(), true)
  assert.equal(await checkout.page.getByRole('button', { name: /Xác nhận đặt hàng/ }).isDisabled(), true)
  await checkout.finish()
  console.log('PASS product gallery identity, variant media, slot capacity and disabled providers (local fixtures)')

  const seller = await fixture({ width: 390, height: 844 }, 'SELLER')
  await seller.open('/seller?tab=shop')
  await seller.page.getByRole('heading', { name: 'Khởi tạo cửa hàng' }).waitFor()
  await seller.page.getByLabel('Tên shop', { exact: true }).fill('Shop thử nghiệm')
  const toggle = seller.page.getByRole('checkbox', { name: 'Giao tiêu chuẩn' })
  assert.equal(await toggle.isChecked(), true)
  await seller.page.getByRole('button', { name: 'Tạo cửa hàng', exact: true }).click()
  await seller.page.getByRole('heading', { name: 'Hồ sơ cửa hàng' }).waitFor()
  await seller.finish()
  console.log('PASS seller onboarding and form (local fixtures)')

  const auth = await fixture({ width: 390, height: 844 }, 'CUSTOMER', false)
  await auth.page.clock.install()
  await auth.open('/register')
  await auth.page.locator('input[autocomplete="name"]').fill('Test Customer')
  await auth.page.locator('input[type="email"]').fill('customer@example.test')
  for (const input of await auth.page.locator('input[type="password"]').all()) await input.fill('Fixture-only-123!')
  await auth.page.getByRole('button', { name: /Đăng ký & nhận mã OTP/ }).click()
  const cells = auth.page.locator('.otpCell')
  await cells.first().fill('123456')
  await auth.page.getByText('Mã OTP không đúng.', { exact: true }).waitFor()
  assert.equal(await cells.count(), 6)
  const visible = await cells.evaluateAll(inputs => inputs.every(input =>
    getComputedStyle(input).opacity === '1' && input.getBoundingClientRect().width > 0))
  assert.equal(visible, true)
  const resend = auth.page.getByRole('button', { name: 'Gửi lại mã OTP' })
  assert.equal(await resend.isDisabled(), true)
  await auth.page.clock.fastForward(61_000)
  await resend.click()
  await auth.page.getByText('Đã gửi lại mã.', { exact: true }).waitFor()
  assert.equal(auth.resendCount(), 1)
  assert.equal(await resend.isDisabled(), true)
  await cells.nth(2).evaluate(input => {
    const data = new DataTransfer()
    data.setData('text/plain', '624315')
    input.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  })
  await auth.page.waitForURL(origin.origin + '/')
  await auth.finish()
  console.log('PASS OTP wrong, resend cooldown, full-code paste and correct verification (local fixtures)')
} finally {
  await browser.close()
}
