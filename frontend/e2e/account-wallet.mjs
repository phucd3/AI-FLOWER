import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { preview } from 'vite'
import { createRequire } from 'node:module'
import { after, before, test } from 'node:test'

let origin = process.argv[2] ? new URL(process.argv[2]) : null
if (origin) assert.equal(origin.hostname, '127.0.0.1')
let server
const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const email = 'nguyen.fixture@example.com'
let browser

before(async () => {
  if (!origin) {
    server=await preview({build:{outDir:process.env.ACCOUNT_WALLET_DIST || 'dist'},preview:{host:'127.0.0.1',port:0}})
    origin=new URL('http://127.0.0.1:'+server.httpServer.address().port)
  }
  browser = await chromium.launch({ executablePath: process.env.BROWSER_EXECUTABLE || undefined })
})
after(async () => {
  await browser?.close()
  if (server) await new Promise(resolve=>server.httpServer.close(resolve))
})

async function setup(t, mobile = false, role = 'CUSTOMER', logoutStatus = 204, timezoneId) {
  const context = await browser.newContext({
    timezoneId,
    viewport: mobile ? { width: 360, height: 800 } : { width: 1440, height: 900 },
    isMobile: mobile,
    hasTouch: mobile,
    reducedMotion: 'reduce',
  })
  t.after(() => context.close())
  const token = randomUUID()
  await context.addInitScript(({ expectedOrigin, token }) => {
    if (location.origin === expectedOrigin && !sessionStorage.getItem('fixture-started')) {
      localStorage.setItem('flowerai_token', token)
      localStorage.setItem('flowerai_remember_email', 'nguyen.fixture@example.com')
      sessionStorage.setItem('fixture-started', '1')
    }
  }, { expectedOrigin: origin.origin, token })
  const calls = {}
  await context.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin.origin) return route.abort()
    if (!url.pathname.startsWith('/api/v1/')) return route.continue()
    const path = url.pathname.slice('/api/v1/'.length)
    calls[path] = (calls[path] || 0) + 1
    if (path === 'auth/logout') {
      assert.equal(route.request().method(), 'POST')
      assert.equal(route.request().headers().authorization, `Bearer ${token}`)
      return route.fulfill({ status: logoutStatus })
    }
    if (path === 'orders/43') return route.fulfill({ status: 404, json: { detail: 'Order not found' } })
    if (path === 'orders/44/payments/payos') {
      const create = route.request().method() === 'POST'
      return route.fulfill({ json: { status: 'PENDING', can_create: !create,
        checkout_url: create ? `https://pay.payos.vn/web/${'a'.repeat(32)}` : null } })
    }
    const data = {
      'auth/me': { id: 1, role, full_name: 'Account Fixture', email },
      'wallet/me': { balance: 100000, is_active: true, demo_topup_enabled: false },
      'orders/42': { order_code: 'ORD-FIXTURE', payment_status: calls[path] === 1 ? 'PENDING' : 'PAID' },
      'orders/44': { order_code: 'ORD-PAYOS-FIXTURE', payment_status: 'UNPAID', payment: { method: 'PAYOS' } },
      cart: { items: [{ id: 1, product_id: 2, variant_id: 3, name: 'Hoa mẫu', variant_name: 'Bó nhỏ',
        quantity: 1, unit_price: '100000', line_total: '100000' }] },
      'admin/summary': {},
      'seller/shop': {},
    }
    return route.fulfill({ json: data[path] ?? [] })
  })
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  return { page, calls }
}

test('desktop dropdown logout fits its row and closes on Escape, outside click and route change', async t => {
  const { page, calls } = await setup(t)
  await page.goto(new URL('/', origin).href)
  const trigger = page.getByRole('button', { name: 'Mở menu tài khoản' })
  await trigger.click()
  const menu = page.locator('.profileDropdown')
  const logout = menu.getByRole('button', { name: /Đăng xuất/ })
  const fits = await logout.evaluate(button => {
    const icon = button.querySelector('svg').getBoundingClientRect()
    const row = button.getBoundingClientRect()
    const label = document.createRange()
    label.selectNodeContents(button)
    const content = label.getBoundingClientRect()
    return getComputedStyle(button).display === 'flex' && row.width > 100 &&
      icon.top >= row.top && content.bottom <= row.bottom + 1 && content.right <= row.right + 1
  })
  assert.ok(fits, 'Logout text and icon must fit a full-width menu row')
  await page.keyboard.press('Escape')
  await menu.waitFor({ state: 'hidden' })
  assert.equal(await trigger.evaluate(el => document.activeElement === el), true)
  await trigger.click()
  await page.getByRole('main').click({ position: { x: 15, y: 25 } })
  await menu.waitFor({ state: 'hidden' })
  await trigger.click()
  await menu.getByRole('link', { name: 'Ví AI FLOWER' }).click()
  await page.waitForURL('**/wallet')
  await menu.waitFor({ state: 'hidden' })
  await page.reload()
  await trigger.waitFor()
  await menu.waitFor({ state: 'hidden' })
  await trigger.click()
  await logout.click()
  await page.waitForURL('**/login')
  await page.waitForFunction(() => !localStorage.getItem('flowerai_token') && !localStorage.getItem('flowerai_remember_email'))
  assert.equal(calls['auth/logout'], 1)
})

test('mobile logout clears local credentials even when the revocation request fails and protected paths stay guarded', async t => {
  const { page, calls } = await setup(t, true, 'CUSTOMER', 503)
  await page.goto(new URL('/wallet', origin).href)
  await page.getByRole('heading', { name: 'Ví AI FLOWER', exact: true }).waitFor()
  await page.goto(new URL('/profile', origin).href)
  const menu = page.getByRole('dialog', { name: 'Menu điều hướng' })
  await page.getByRole('button', { name: 'Mở menu' }).click()
  await menu.getByRole('button', { name: /Đăng xuất/ }).click()
  await page.waitForURL('**/login')
  assert.equal(await page.evaluate(() => localStorage.getItem('flowerai_token')), null)
  assert.equal(calls['auth/logout'], 1)
  await page.goBack()
  await page.waitForURL('**/login')
  for (const path of ['/wallet', '/account', '/orders', '/orders/42']) {
    await page.goto(new URL(path, origin).href)
    await page.waitForURL('**/login')
    await page.reload()
    assert.equal(new URL(page.url()).pathname, '/login')
  }
})

test('wallet masks email and payment preview has no payment or credit action', async t => {
  const { page, calls } = await setup(t, true)
  await page.goto(new URL('/wallet', origin).href)
  await page.getByRole('heading', { name: 'Ví AI FLOWER', exact: true }).waitFor()
  assert.ok(!(await page.locator('main').textContent()).includes(email), 'Full email must not be in the wallet DOM')
  await page.getByRole('button', { name: 'Xem trước nạp tiền', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Nạp tiền vào Ví AI FLOWER' })
  await dialog.getByText('Nạp tiền trực tuyến đang được phát triển.', { exact: true }).waitFor()
  await dialog.getByText('Chưa tạo giao dịch', { exact: true }).waitFor()
  await dialog.getByRole('button', { name: /50.000/ }).click()
  assert.equal(await dialog.getByRole('spinbutton').inputValue(), '50000')
  assert.ok(await dialog.getByRole('button', { name: 'Tiếp tục thanh toán' }).isDisabled())
  await page.keyboard.press('Escape')
  await dialog.waitFor({ state: 'hidden' })
  assert.equal(calls['wallet/topup'] || 0, 0)
})

test('back-office role cannot enter the customer wallet', async t => {
  const { page, calls } = await setup(t, false, 'SELLER')
  await page.goto(new URL('/wallet', origin).href)
  await page.getByRole('heading', { name: 'Bạn không có quyền truy cập trang này', exact: true }).waitFor()
  assert.equal(calls['wallet/me'] || 0, 0)
  await page.getByRole('link', { name: 'Về trang chính', exact: true }).click()
  await page.waitForURL('**/seller')
})

// Legacy PostgreSQL timestamps are UTC even when their JSON has no suffix.
// Expected strings below are independently fixed, not generated by the formatter.
for (const timezoneId of ['UTC', 'Asia/Ho_Chi_Minh', 'America/New_York']) {
  for (const createdAt of ['2026-12-06T18:04:53', '2026-12-06T18:04:53Z', '2026-12-07T01:04:53+07:00']) {
    test('wallet timestamp uses Vietnam business time: ' + timezoneId + ' / ' + createdAt, async t => {
      const { page } = await setup(t, true, 'CUSTOMER', 204, timezoneId)
      await page.route(new URL('/api/v1/wallet/transactions', origin).href, route => route.fulfill({ json: [{
        id: 7001, tx_type: 'REFUND', amount: 100000, balance_after: 100000,
        status: 'COMPLETED', created_at: createdAt, description: 'Synthetic UTC refund timestamp',
      }] }))
      await page.goto(new URL('/wallet', origin).href)
      const row = page.locator('.walletTableScroll tbody tr').first()
      await row.waitFor()
      await row.scrollIntoViewIfNeeded()
      if (process.env.WALLET_TIME_EVIDENCE) {
        mkdirSync(process.env.WALLET_TIME_EVIDENCE, { recursive:true })
        const name=(timezoneId+'-'+createdAt).replace(/[^a-zA-Z0-9-]/g,'_')+'.png'
        await page.screenshot({path:join(process.env.WALLET_TIME_EVIDENCE,name)})
      }
      const badge = row.locator('td').nth(1).locator('span')
      const geometry = await badge.evaluate(el=>({height:el.getBoundingClientRect().height,font:parseFloat(getComputedStyle(el).fontSize)}))
      assert(geometry.height <= geometry.font * 2 + 8, 'Transaction type must remain a readable compact badge')
      assert.equal((await row.locator('td').first().innerText()).replace(/\s+/g, ' ').trim(), '01:04:53 7/12/2026')
    })
  }
}


test('payment return trusts the order API, ignores browser status, and hides foreign orders', async t => {
  const { page, calls } = await setup(t, true)
  await page.goto(new URL('/orders/42/payment?status=PAID', origin).href)
  await page.getByRole('heading', { name: 'Đang chờ thanh toán' }).waitFor()
  assert.equal(await page.getByRole('heading', { name: 'Đã thanh toán', exact: true }).count(), 0)
  await page.getByRole('button', { name: 'Kiểm tra lại' }).click()
  await page.getByRole('heading', { name: 'Đã thanh toán', exact: true }).waitFor()
  assert.equal(calls['orders/42'], 2)
  await page.goto(new URL('/orders/43/payment?status=PAID', origin).href)
  await page.getByText('Không tìm thấy đơn hàng của bạn.').waitFor()
  assert.equal(await page.getByRole('heading', { name: 'Đã thanh toán', exact: true }).count(), 0)
})

test('external Checkout methods are disabled while COD and Wallet can be selected', async t => {
  const { page, calls } = await setup(t, true)
  await page.goto(new URL('/checkout', origin).href)
  const wallet = page.getByRole('radio', { name: /Ví điện tử AI FLOWER/ })
  const cod = page.getByRole('radio', { name: /Thanh toán tiền mặt/ })
  await wallet.waitFor()
  for (const name of [/VietQR/, /Ví MoMo/, /Thẻ ATM/]) {
    assert.equal(await page.getByRole('radio', { name }).isDisabled(), true)
  }
  await cod.check()
  assert.equal(await cod.isChecked(), true)
  await wallet.check()
  assert.equal(await wallet.isChecked(), true)
  assert.equal(calls['orders/checkout'] || 0, 0)
})

test('VietQR result offers a hosted link only after an explicit backend request', async t => {
  const { page, calls } = await setup(t, true)
  await page.goto(new URL('/orders/44/payment?status=PAID', origin).href)
  const create = page.getByRole('button', { name: 'Tạo link VietQR' })
  await create.waitFor()
  const link = page.getByRole('link', { name: 'Mở trang thanh toán payOS' })
  assert.equal(await link.count(), 0)
  await create.click()
  await link.waitFor()
  assert.equal(await link.getAttribute('href'), `https://pay.payos.vn/web/${'a'.repeat(32)}`)
  assert.equal(calls['orders/44/payments/payos'], 2)
  assert.equal(await page.getByRole('heading', { name: 'Đã thanh toán', exact: true }).count(), 0)
})
