import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright'

const origin = 'https://defense.flower.test'
const { password, spki, baseline } = JSON.parse(readFileSync(0, 'utf8'))
const browser = await chromium.launch({
  executablePath: '/ms-playwright/chromium-1208/chrome-linux64/chrome',
  args: ['--no-proxy-server', '--host-resolver-rules=MAP defense.flower.test 127.0.0.1',
    '--ignore-certificate-errors-spki-list=' + spki],
})
const evidence = { at: new Date().toISOString(), baseline: Boolean(baseline), visits: [], requests: [], voucherRequests: [], deniedWrites: [], checks: [] }
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' })
const page = await context.newPage()
page.setDefaultTimeout(10000)
const pathOf = url => new URL(url).pathname
const isAdmin = path => path.startsWith('/api/v1/admin/')
const isRestrictedAdmin = path => isAdmin(path) && !/^\/api\/v1\/admin\/(?:finance\/|wallet\/fundings)/.test(path)
const isEvidence = path => /\/api\/v1\/admin\/cod-collection\/reports\/\d+\/evidence$/.test(path)
let phase = 'sign-in'
await context.route('**/*', route => {
  const request = route.request()
  const url = new URL(request.url())
  if (url.origin !== origin) return route.abort()
  if (request.method() === 'GET' && !baseline) {
    if (request.resourceType() === 'document') return route.fulfill({ path: '/build/index.html' })
    if (/^\/assets\/[\w.-]+$/.test(url.pathname)) return route.fulfill({ path: '/build' + url.pathname })
  }
  if (request.method() === 'GET' || request.method() === 'HEAD' || (request.method() === 'POST' && url.pathname === '/api/v1/auth/login')) return route.continue()
  evidence.deniedWrites.push({ method: request.method(), path: url.pathname })
  return route.abort()
})
page.on('response', response => {
  const path = pathOf(response.url())
  if (isAdmin(path)) evidence.requests.push({ phase, path, status: response.status(), retryAfter: response.headers()['retry-after'] })
  if (path === '/api/v1/vouchers') evidence.voucherRequests.push({ phase, method: response.request().method(), status: response.status() })
})
const refresh = page.locator('.adminWorkspaceTop').getByRole('button', { name: 'Làm mới', exact: true })
const check = (label, value) => {
  evidence.checks.push({ label, passed: Boolean(value) })
  if (!baseline) assert.ok(value, label)
}
async function visit(tab, expectedRead, operation = 'navigate') {
  const preceding = evidence.requests.length
  const read = baseline ? null : page.waitForResponse(response => pathOf(response.url()) === expectedRead, { timeout: 8000 })
  if (operation === 'reload') await page.reload()
  else await page.locator('#admin-tab-' + tab).click()
  await page.waitForURL(url => url.pathname === '/admin' && (url.searchParams.get('tab') || 'overview') === tab)
  await page.getByRole('tabpanel').waitFor()
  await read
  await page.waitForTimeout(350)
  evidence.visits.push({ tab, operation, requests: evidence.requests.slice(preceding) })
}
try {
  await page.goto(origin + '/login')
  await page.locator('input[type=email]').fill('admin@example.org')
  await page.locator('input[type=password]').fill(password)
  await page.locator('form button.authSubmit').click()
  await page.waitForURL(url => url.pathname !== '/login')
  if (!page.url().includes('/admin')) await page.goto(origin + '/admin?tab=overview')
  await page.getByText('Công việc ưu tiên', { exact: true }).waitFor()
  await page.waitForTimeout(500)

  phase = 'ordinary'
  for (const [tab, read] of [
    ['copilot', '/api/v1/admin/summary'],
    ['mis', '/api/v1/admin/mis/finance'],
    ['crm', '/api/v1/admin/crm/customers'],
    ['deliveries', '/api/v1/admin/cod-collection/reports'],
  ]) await visit(tab, read)
  const proof = page.getByRole('button', { name: 'Xem chứng từ' }).first()
  await proof.waitFor()
  check('Opening four tabs did not download COD evidence until requested', !evidence.requests.some(row => isEvidence(row.path)))
  const photoStart = evidence.requests.filter(row => isEvidence(row.path)).length
  await proof.click()
  const dialog = page.getByRole('dialog')
  await dialog.locator('img').waitFor()
  await page.waitForFunction(() => [...document.querySelectorAll('dialog[open] img')].some(image => image.complete && image.naturalWidth > 0))
  check('Opening one proof downloaded exactly one authenticated image',
    evidence.requests.filter(row => isEvidence(row.path)).length === photoStart + 1)
  await dialog.getByRole('button', { name: 'Đóng chứng từ' }).click()
  await dialog.waitFor({ state: 'hidden' })
  await page.screenshot({ path: '/evidence/deliveries.png' })

  for (const [tab, read, operation] of [
    ['deliveries', '/api/v1/admin/cod-collection/reports', 'reload'],
    ['orders', '/api/v1/admin/orders'],
    ['users', '/api/v1/admin/users'],
    ['overview', '/api/v1/admin/summary'],
    ['overview', '/api/v1/admin/summary', 'reload'],
    ['deliveries', '/api/v1/admin/cod-collection/reports'],
    ['overview', '/api/v1/admin/summary'],
  ]) await visit(tab, read, operation)

  const ordinary = evidence.requests.filter(row => row.phase !== 'protection' && row.phase !== 'expired')
  check('No 429 during login, tab switches, evidence viewing, two reloads and revisits',
    ordinary.every(row => row.status !== 429))
  check('No unintended wallet reads during the normal journey',
    ordinary.every(row => !row.path.startsWith('/api/v1/admin/wallet')))
  if (!baseline) {
    phase = 'voucher'
    const voucherList = page.waitForResponse(response => pathOf(response.url()) === '/api/v1/vouchers')
    await page.locator('#admin-tab-vouchers').click()
    check('Voucher tab loads the actual list API', (await voucherList).ok())
    const voucherArea = page.getByRole('region', { name: 'Mã ưu đãi' })
    await voucherArea.getByRole('searchbox', { name: 'Tìm voucher' }).waitFor()
    await voucherArea.locator('.voucherList').waitFor({ state: 'attached' })
    check('Voucher list filters and read-only notice are visible on guarded TEST',
      await voucherArea.getByText('Chỉ tra cứu voucher. Môi trường hiện tại chưa mở tạo voucher.', { exact: true }).isVisible())
    check('Guarded TEST hides voucher creation', await voucherArea.getByRole('button', { name: 'Tạo voucher', exact: true }).count() === 0)
    await page.screenshot({ path: '/evidence/voucher-read-only.png' })
    await visit('overview', '/api/v1/admin/summary')
    check('Voucher visit issued one GET without repetition', evidence.voucherRequests.length === 1 && evidence.voucherRequests[0].method === 'GET')
    check('Voucher and return to overview stay under the normal rate limit',
      evidence.requests.filter(row => row.phase === 'voucher').every(row => row.status !== 429))
    check('Normal navigation sent no business mutation', !evidence.deniedWrites.length)
    phase = 'protection-probe'
    await refresh.waitFor()
    let limit
    for (let count = 1; count <= 122; count++) {
      const { status, retryAfter } = await page.evaluate(async () => {
        const response = await fetch('/api/v1/admin/drivers', { cache: 'no-store' })
        await response.body?.cancel()
        return { status: response.status, retryAfter: Number(response.headers.get('Retry-After')) }
      })
      assert.ok(status === 200 || status === 429)
      if (status !== 429) continue
      if (retryAfter <= 2 && count < 61) {
        await page.waitForTimeout((retryAfter + 1) * 1000)
        continue
      }
      limit = { count, status, retryAfter }
      break
    }
    evidence.serverLimit = limit
    check('Real PostgreSQL-backed rate limit returns 429 and numeric Retry-After', limit?.retryAfter > 0 && limit.retryAfter <= 60)
    phase = 'protection'
    const prior = evidence.requests.length
    await refresh.click()
    await page.getByRole('alert').getByText(/Vui lòng chờ \d+ giây/).first().waitFor()
    const server429 = evidence.requests.slice(prior).filter(row => row.status === 429)
    check('Dashboard surfaces real 429 returned on read', server429.length > 0)
    const count = evidence.requests.filter(row => isRestrictedAdmin(row.path)).length
    await refresh.click()
    await page.waitForTimeout(400)
    check('Refresh during Retry-After stays local for the restricted group',
      evidence.requests.filter(row => isRestrictedAdmin(row.path)).length === count)
    await page.screenshot({ path: '/evidence/retry-after.png' })

    phase = 'expired'
    await context.clearCookies()
    // Bypass the in-memory read cooldown by reloading a protected Admin page.
    await page.reload()
    await page.waitForURL(url => url.pathname === '/login')
    check('Expired cookie at reload returns to login without restored Admin data',
      await page.getByRole('tabpanel').count() === 0)
  }
} catch (error) {
  evidence.error = { name: error.name, message: String(error.message).split('\n')[0] }
  throw error
} finally {
  evidence.endedAt = new Date().toISOString()
  await writeFile('/evidence/browser.json', JSON.stringify(evidence, null, 2))
  await browser.close()
}
