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
  page.setDefaultTimeout(78000)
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
async function confirm(page) {
  const dialog = page.getByRole('dialog')
  await dialog.waitFor()
  for (let attempt = 0; attempt < 2; attempt++) {
    await dialog.getByLabel('Mật khẩu Admin').fill(passwords.ADMIN)
    const result = page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/admin/finance/confirmation')
    await dialog.getByRole('button', { name: 'Xác nhận thao tác' }).click()
    const confirmation = await result
    if (confirmation.status() === 429 && attempt === 0) {
      const seconds = Number(await confirmation.headerValue('retry-after'))
      assert(Number.isInteger(seconds) && seconds > 0 && seconds <= 300)
      await delay(seconds * 1000 + 200)
      continue
    }
    assert.equal(confirmation.status(), 200, 'password confirmation')
    await dialog.waitFor({ state: 'hidden' })
    return
  }
}
try {
  const admin = await login('admin@example.org', 'ADMIN')
  for (const role of ['SELLER', 'DRIVER']) {
    const driver = role === 'DRIVER'
    // Keep fixture setup and the second role in separate finance request windows.
    if (driver) await delay(61000)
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
    // Drop only the application's first acknowledgement after an actual 201.
    // The real POST, session, CSRF checks and ledger commit still run.
    await owner.exposeFunction('recordWithdrawal', (key, id) => { keys.push(key); ids.push(id) })
    const inject = endpoint => {
      const original = window.fetch.bind(window)
      window.fetch = async (url, options) => {
        const response = await original(url, options)
        if (new URL(response.url).pathname === endpoint && options?.method === 'POST' && response.status === 201) {
          const saved = await response.clone().json()
          await window.recordWithdrawal(new Headers(options.headers).get('Idempotency-Key'), saved.id)
          if (!sessionStorage.getItem('qa07-response-dropped')) {
            sessionStorage.setItem('qa07-response-dropped', '1')
            throw new TypeError('Fixture response lost after server commit')
          }
        }
        return response
      }
    }
    await owner.addInitScript(inject, '/api/v1' + path)
    await owner.evaluate(inject, '/api/v1' + path)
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
    const queuePath = '/api/v1' + base + (driver ? '' : '/withdrawals')
    const queueRead = () => admin.waitForResponse(response =>
      new URL(response.url()).pathname === queuePath && response.request().method() === 'GET')
    const initialRead = queueRead()
    await admin.goto(origin + '/admin?tab=sellerFinance')
    const queue = admin.locator('section.financeBox').filter({ has: admin.getByRole('heading', {
      name: driver ? 'Tài khoản nhận tiền và yêu cầu rút của tài xế' : 'Yêu cầu rút tiền', exact: true,
    }) })
    let listing = await initialRead
    if (listing.status() === 429) {
      // Fixture setup deliberately includes response loss and repeated wallet
      // reads. A fixed minute can exhaust the ordinary finance read budget.
      // Verify the real error, respect its window, then reload the read view.
      // Never replay a financial POST or alter the server's rate limit.
      const seconds = Number(await listing.headerValue('retry-after'))
      assert(Number.isInteger(seconds) && seconds > 0 && seconds <= 60)
      await queue.getByText(driver ? 'Chưa tải được dữ liệu ví tài xế.' : 'Chưa tải được yêu cầu rút tiền.',
        { exact: false }).waitFor()
      await delay(seconds * 1000 + 250)
      const refreshed = queueRead()
      await admin.reload()
      listing = await refreshed
      assert.equal(listing.status(), 200, role + ' withdrawal queue reload')
      console.log('PASS QA-07 ' + role + ' finance 429 notice, Retry-After and one explicit GET reload')
    }
    assert.equal(listing.status(), 200, role + ' withdrawal queue read')
    const row = queue.locator('article.financeBox').filter({ has: admin.locator('p').filter({ hasText: /VCB .*9107/ }) })
    const select = row.locator('[name=status]')
    for (const target of ['APPROVED', 'PROCESSING', 'PAID']) {
      // Each transition is followed by fresh account/queue reads.
      await delay(61000)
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
