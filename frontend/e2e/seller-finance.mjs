import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright'

const origin = new URL(process.argv[3])
assert.equal(origin.hostname, '127.0.0.1')
const { password } = JSON.parse(readFileSync(0, 'utf8'))
const browser = await chromium.launch({ headless: true, executablePath: process.env.BROWSER_EXECUTABLE || undefined })
const browserErrors = []
const beneficiary = { account_number: '000000012345', bank_code: 'TESTBANK', account_holder: 'Fixture Beneficiary' }

async function login(account, destination) {
  const context = await browser.newContext()
  await context.route('**/*', route => {
    const url = new URL(route.request().url())
    return url.origin === origin.origin || !['https:', 'http:'].includes(url.protocol) ? route.continue() : route.abort()
  })
  const page = await context.newPage()
  page.on('pageerror', err => browserErrors.push(err.name))
  page.setDefaultTimeout(12000)
  await page.goto(new URL('/login', origin).href)
  await page.locator('input[type=email]').fill(account + '@example.com')
  await page.locator('input[type=password]').fill(password)
  await page.locator('.authSubmit').click()
  await page.waitForURL(url => url.pathname === destination)
  return page
}

async function submit(page, form, button, path, status = 200) {
  const response = page.waitForResponse(item => new URL(item.url()).pathname === path && item.request().method() === 'POST')
  await form.getByRole('button', { name: button, exact: true }).click()
  assert.equal((await response).status(), status)
}

function box(page, name) {
  return page.locator('.financeBox').filter({ has: page.getByRole('heading', { name, exact: true }) }).first()
}

async function fillBank(form) {
  for (const [name, value] of Object.entries(beneficiary)) await form.locator('[name="' + name + '"]').fill(value)
}

try {
  const seller = await login('seller', '/seller')
  await seller.getByRole('tab', { name: 'Ví doanh thu' }).click()
  const sellerPanel = seller.locator('.financePanel')
  await sellerPanel.getByText('Doanh thu thuần đã đối soát').waitFor()
  for (const width of [320, 390, 768, 1440]) {
    await seller.setViewportSize({ width, height: 850 })
    const rect = await sellerPanel.boundingBox()
    assert.ok(rect && rect.x >= -1 && rect.x + rect.width <= width + 1, 'seller finance fits at ' + width)
  }
  const registration = box(seller, 'Tài khoản thụ hưởng').locator('form')
  await fillBank(registration)
  await submit(seller, registration, 'Thêm tài khoản', '/api/v1/seller/finance/bank-accounts', 201)
  await sellerPanel.getByText(/••••2345.*Chờ xác minh/).waitFor()

  const admin = await login('admin', '/admin')
  const openAdmin = async page => {
    await page.getByRole('button', { name: 'Đối soát nhà bán' }).click()
    await page.getByRole('heading', { name: 'Đối soát doanh thu và rút tiền' }).waitFor()
  }
  await openAdmin(admin)
  const bank = box(admin, 'Xác minh thụ hưởng').locator('details').filter({ hasText: '••••2345' })
  await bank.locator('summary').click()
  const verification = bank.locator('form')
  await fillBank(verification)
  await verification.locator('[name=evidence_ref]').fill('fixture-bank-browser')
  const bankId = await admin.evaluate(async () => {
    const headers = { Authorization: 'Bearer ' + localStorage.getItem('flowerai_token') }
    return (await (await fetch('/api/v1/admin/finance/bank-accounts', { headers })).json())[0].id
  })
  await submit(admin, verification, 'Xác minh từ chứng từ', '/api/v1/admin/finance/bank-accounts/' + bankId + '/verify')

  const candidate = box(admin, 'Kiện hàng chờ quyết toán').locator('details').filter({ hasText: 'Kiện #76' })
  await candidate.locator('summary').click()
  const settlement = candidate.locator('form')
  await settlement.locator('[name=shipping_cost]').fill('10000')
  await settlement.locator('[name=confirmed_amount]').fill('100000')
  await settlement.locator('[name=evidence_ref]').fill('fixture-collection-browser')
  await submit(admin, settlement, 'Ghi nhận quyết toán', '/api/v1/admin/finance/settlements/76')

  await seller.reload()
  const withdraw = box(seller, 'Yêu cầu rút tiền').locator('form')
  await withdraw.locator('[name=bank_account_id]').selectOption(String(bankId))
  await withdraw.locator('[name=amount]').fill('40000')
  const response = seller.waitForResponse(item => new URL(item.url()).pathname === '/api/v1/seller/finance/withdrawals' && item.request().method() === 'POST')
  await withdraw.getByRole('button', { name: 'Gửi yêu cầu rút' }).click()
  const withdrawal = await response
  assert.equal(withdrawal.status(), 201)
  const { id } = await withdrawal.json()
  const reviewPath = '/api/v1/admin/finance/withdrawals/' + id + '/review'
  await admin.reload()
  await openAdmin(admin)
  async function review(page, status, extra = {}) {
    const form = box(page, 'Yêu cầu rút tiền').locator('form')
    await form.locator('[name=status]').selectOption(status)
    for (const [name, value] of Object.entries(extra)) await form.locator('[name="' + name + '"]').fill(value)
    await submit(page, form, 'Ghi nhận xử lý', reviewPath)
  }
  await review(admin, 'APPROVED')
  await box(admin, 'Yêu cầu rút tiền').getByText(/Đã duyệt/).first().waitFor()
  await review(admin, 'PROCESSING')
  const reviewer = await login('second-admin', '/admin')
  await openAdmin(reviewer)
  await reviewer.setViewportSize({ width: 390, height: 850 })
  await review(reviewer, 'PAID', { evidence_ref: 'fixture-payout-browser', amount: '40000', beneficiary_last_four: '2345' })
  await box(reviewer, 'Yêu cầu rút tiền').getByText(/Đã chi/).first().waitFor()
  await seller.reload()
  await box(seller, 'Yêu cầu rút tiền').getByText(/Đã chi/).first().waitFor()
  assert.deepEqual(browserErrors, [])
  console.log('PASS Browser Seller/Admin beneficiary, settlement, withdrawal hold and independent payout review')
} finally {
  await browser.close()
}
