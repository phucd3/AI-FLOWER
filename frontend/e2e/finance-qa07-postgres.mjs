import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright'

const [port, executablePath] = process.argv.slice(2)
assert(/^\d+$/.test(port))
const origin = 'https://pilot.flower.test'
const passwords = JSON.parse(readFileSync(0, 'utf8'))
const browser = await chromium.launch({ executablePath, args: [
  '--no-proxy-server', '--host-resolver-rules=MAP pilot.flower.test 127.0.0.1:' + port,
] })
async function login(email, role) {
  const context = await browser.newContext({ ignoreHTTPSErrors: true })
  await context.route('**/*', route => {
    const url = new URL(route.request().url())
    return !['http:', 'https:'].includes(url.protocol) || url.origin === origin ? route.continue() : route.abort()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(18000)
  await page.goto(origin + '/login')
  await page.locator('input[type=email]').fill(email)
  await page.locator('input[type=password]').fill(passwords[role])
  await page.locator('form button.authSubmit').click()
  await page.waitForURL(url => url.pathname === '/' + role.toLowerCase())
  return page
}
async function wallet(page, driver) {
  await page.goto(origin + (driver ? '/driver' : '/seller?tab=finance'))
  if (driver) await page.locator('.driverTabs').getByRole('button', { name: 'Thu nhập', exact: true }).click()
  return page.locator(driver ? '.sellerFinancePanel' : '#seller-revenue-wallet')
}
const confirmations = []
async function confirm(page) {
  // Exercise the actual per-Admin limit. Wait before the next password check.
  const dialog = page.getByRole('dialog')
  await dialog.waitFor()
  if (confirmations.length >= 5) {
    await delay(Math.max(0, confirmations.shift() + 301000 - Date.now()))
  }
  await dialog.getByLabel('Mật khẩu Admin').fill(passwords.ADMIN)
  const result = page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/admin/finance/confirmation')
  await dialog.getByRole('button', { name: 'Xác nhận thao tác' }).click()
  assert.equal((await result).status(), 200, 'password confirmation')
  confirmations.push(Date.now())
  await dialog.waitFor({ state: 'hidden' })
}
try {
  const admin = await login('admin@example.org', 'ADMIN')
  for (const role of ['SELLER', 'DRIVER']) {
    const driver = role === 'DRIVER'
    const owner = await login('finance-' + role.toLowerCase() + '07@example.org', role)
    const funds = await wallet(owner, driver)
    const bankPath = driver ? '/drivers/wallet/bank-accounts' : '/seller/finance/bank-accounts'
    const afterBank = owner.waitForResponse(r => r.url().endsWith(bankPath) && r.request().method() === 'POST')
    const form = funds.locator('.financeBankForm')
    await form.locator('[name=beneficiary_bank_code]').fill('VCB')
    await form.locator('[name=beneficiary_account_digits]').fill('000000009107')
    await form.locator('[name=beneficiary_holder_name]').fill('TEST FLOWER')
    await form.getByRole('button').click()
    const added = await afterBank
    assert.equal(added.status(), 201)
    const bank = await added.json()
    const base = '/admin/finance' + (driver ? '/drivers' : '')
    await admin.goto(origin + '/admin?tab=sellerFinance')
    const section = admin.locator('section.financeBox').filter({ has: admin.getByRole('heading', {
      name: driver ? 'Tài khoản nhận tiền và yêu cầu rút của tài xế' : 'Xác minh thụ hưởng', exact: true,
    }) })
    const details = section.locator('details').filter({ has: admin.locator('summary').filter({ hasText: /9107/ }) })
    await details.locator('summary').click()
    await details.getByText('Xem thông tin tài khoản đã đăng ký').click()
    await confirm(admin)
    await details.locator('[name=evidence_ref]').fill('test-bank-' + role.toLowerCase())
    await details.getByRole('checkbox').check()
    const verified = admin.waitForResponse(r => r.url().endsWith(base + '/bank-accounts/' + bank.id + '/verify'), { timeout: 330000 })
    await details.getByRole('button', { name: 'Xác minh từ chứng từ' }).click()
    await confirm(admin)
    assert.equal((await verified).status(), 200)
    await wallet(owner, driver)
    const path = driver ? '/drivers/wallet/withdrawals' : '/seller/finance/withdrawals'
    const keys = []
    const ids = []
    const network = await owner.context().newCDPSession(owner)
    await network.send('Fetch.enable', { patterns: [{ urlPattern: origin + '/api/v1' + path, requestStage: 'Response' }] })
    network.on('Fetch.requestPaused', async event => {
      const id = event.requestId
      if (event.request.method !== 'POST') return network.send('Fetch.continueRequest', { requestId: id })
      assert.equal(event.responseStatusCode, 201, 'withdrawal committed before response drop')
      const header = Object.entries(event.request.headers).find(([name]) => name.toLowerCase() === 'idempotency-key')
      keys.push(header?.[1])
      const body = await network.send('Fetch.getResponseBody', { requestId: id })
      ids.push(JSON.parse(body.base64Encoded ? Buffer.from(body.body, 'base64').toString() : body.body).id)
      if (ids.length === 1) await network.send('Fetch.failRequest', { requestId: id, errorReason: 'Failed' })
      else await network.send('Fetch.continueRequest', { requestId: id })
    })
    await funds.locator('[name=bank_account_id]').selectOption(String(bank.id))
    await funds.getByLabel('Số tiền rút (VND)').fill('500000')
    await funds.getByRole('button', { name: 'Gửi yêu cầu rút' }).click()
    await funds.getByRole('button', { name: 'Đối chiếu yêu cầu rút' }).waitFor()
    await wallet(owner, driver)
    await funds.getByRole('button', { name: 'Đối chiếu yêu cầu rút' }).click()
    await funds.getByText('Đã đối chiếu yêu cầu rút tiền.', { exact: true }).waitFor()
    assert.equal(ids.length, 2)
    assert.equal(ids[0], ids[1])
    assert.equal(keys[0], keys[1])
    assert(keys[0])
    const balancePath = driver ? '/drivers/wallet' : '/seller/finance'
    const balances = () => owner.evaluate(async url => (await fetch('/api/v1' + url)).json(), balancePath)
    const held = await balances()
    assert.equal(Number(held.available), 500000)
    assert.equal(Number(held.reserved), 500000)
    await admin.goto(origin + '/admin?tab=sellerFinance')
    const queue = admin.locator('section.financeBox').filter({ has: admin.getByRole('heading', {
      name: driver ? 'Tài khoản nhận tiền và yêu cầu rút của tài xế' : 'Yêu cầu rút tiền', exact: true,
    }) })
    const row = queue.locator('article.financeBox').filter({ has: admin.locator('p').filter({ hasText: /VCB .*9107/ }) })
    const select = row.locator('[name=status]')
    for (const target of ['APPROVED', 'PROCESSING', 'PAID']) {
      if (target === 'PAID') {
        await row.getByRole('button', { name: 'Xem thông tin chuyển khoản' }).click()
        await confirm(admin)
        await row.getByText('000000009107', { exact: true }).waitFor()
      }
      await select.selectOption(target)
      if (target === 'PAID') {
        await row.locator('[name=evidence_ref]').fill('test-paid-' + role.toLowerCase())
        await row.locator('[name=amount]').fill('500000')
        await row.locator('[name=beneficiary_last_four]').fill('9107')
      }
      const reviewed = admin.waitForResponse(r => r.url().endsWith(base + '/withdrawals/' + ids[0] + '/review'),
        { timeout: 330000 })
      await row.getByRole('button', { name: 'Ghi nhận xử lý' }).click()
      await confirm(admin)
      const result = await reviewed
      assert.equal(result.status(), 200, target)
      assert.equal((await result.json()).status, target)
      await row.getByRole('heading', { name: new RegExp({ APPROVED: 'Đã duyệt', PROCESSING: 'Đang xử lý', PAID: 'Đã chi' }[target]) }).waitFor()
    }
    if (process.env.QA07_SCREENSHOTS) {
      for (const width of [390, 1440]) {
        await admin.setViewportSize({ width, height: 900 })
        await row.scrollIntoViewIfNeeded()
        assert(await admin.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
        await admin.screenshot({ path: join(process.env.QA07_SCREENSHOTS, 'postgres-paid-' + role + '-' + width + '.png') })
      }
    }
    const paid = await balances()
    assert.equal(Number(paid.available), 500000)
    assert.equal(Number(paid.reserved), 0)
    assert.equal(Number(paid.withdrawn) - Number(held.withdrawn), 500000)
    await owner.context().close()
    console.log('PASS QA-07 browser + PostgreSQL ' + role + ': verified beneficiary, lost response, same key after reload, one hold, one Admin paid')
  }
} finally { await browser.close() }
