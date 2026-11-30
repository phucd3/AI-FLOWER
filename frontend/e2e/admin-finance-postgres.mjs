import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright'

const origin = new URL(process.argv[3])
assert.equal(origin.hostname, '127.0.0.1')
const fixture = { ...JSON.parse(readFileSync(0, 'utf8')), caseId: process.argv[4], shopId: process.argv[5] }
const browser = await chromium.launch({ headless: true, executablePath: process.env.BROWSER_EXECUTABLE || undefined })
const pageErrors = []
const apiResponses = []
const apiFailures = []

async function login(email, route) {
  const context = await browser.newContext()
  await context.route('**/*', request => {
    const url = new URL(request.request().url())
    return url.origin === origin.origin || !['https:', 'http:'].includes(url.protocol)
      ? request.continue() : request.abort()
  })
  const page = await context.newPage()
  page.on('pageerror', error => pageErrors.push(error.name))
  page.on('response', response => {
    const url = new URL(response.url())
    if (url.pathname.startsWith('/api/v1/'))
      apiResponses.push([url.pathname + url.search, response.status()])
  })
  page.on('requestfailed', request => {
    const url = new URL(request.url())
    if (url.pathname.startsWith('/api/v1/')) apiFailures.push([url.pathname, request.failure()?.errorText])
  })
  page.setDefaultTimeout(12000)
  await page.goto(new URL('/login', origin).href)
  await page.locator('input[type=email]').fill(email)
  await page.locator('input[type=password]').fill(fixture.password)
  await page.locator('.authSubmit').click()
  await page.waitForURL(url => url.pathname === route)
  return page
}

async function openFinance(page) {
  await page.getByRole('button', { name: 'Đối soát nhà bán' }).click()
  await page.getByRole('heading', { name: 'Đối soát doanh thu và rút tiền' }).waitFor()
}

function financeBox(page) {
  return page.locator('.financeBox').filter({ has: page.getByRole('heading', { name: 'Đối soát ngoại lệ tài chính', exact: true }) }).first()
}

async function filterCase(page, status) {
  const box = financeBox(page)
  await page.waitForTimeout(500)
  if (!await box.getByLabel('Lọc theo cửa hàng').count())
    throw new Error(`Reconciliation controls unavailable; statuses=${JSON.stringify(apiResponses)}; failures=${JSON.stringify(apiFailures)}; errors=${JSON.stringify(pageErrors)}; panel=${(await box.innerText()).slice(0, 500)}`)
  await box.getByLabel('Lọc theo cửa hàng').selectOption(String(fixture.shopId))
  await box.getByLabel('Lọc theo loại').selectOption('SHIPPING')
  await box.getByLabel('Lọc theo trạng thái').selectOption(status)
  const response = page.waitForResponse(request => new URL(request.url()).pathname === '/api/v1/admin/finance/reconciliation')
  await box.getByRole('button', { name: 'Lọc hồ sơ' }).click()
  const result = await response
  assert.equal(result.status(), 200)
  return box
}

try {
  const admin = await login('admin@example.com', '/admin')
  await openFinance(admin)
  const box = await filterCase(admin, 'PENDING')
  const marker = `SHIPPING · Shop #${fixture.shopId} · SellerOrder #${fixture.parcelId}`
  const entry = box.locator('article.financeBox').filter({ hasText: marker })
  await entry.waitFor()
  await entry.getByRole('button', { name: 'Xem nhật ký kiểm toán' }).click()
  await entry.locator('ol.financeList li').first().waitFor()
  assert.match(await entry.locator('ol.financeList').innerText(), /Chờ duyệt/)
  assert.match(await box.innerText(), /COD \/ chưa quyết toán.*COMMISSION/)
  assert.match(await box.innerText(), /COD \/ chưa quyết toán.*REFUND/)

  const makerAttempt = await admin.evaluate(async caseId => {
    const response = await fetch(`/api/v1/admin/finance/reconciliation/${caseId}/decision`, {
      method: 'POST', headers: { Authorization: 'Bearer ' + localStorage.getItem('flowerai_token'),
        'Content-Type': 'application/json' },
      body: JSON.stringify({ status: 'APPLIED', reason: 'EVIDENCE_VERIFIED', evidence_ref: 'maker-self-approval-proof' }),
    })
    return response.status
  }, fixture.caseId)
  assert.equal(makerAttempt, 409, 'case submitter must not approve their own case')

  const reviewer = await login('second-admin@example.com', '/admin')
  await openFinance(reviewer)
  const reviewerBox = await filterCase(reviewer, 'PENDING')
  const reviewEntry = reviewerBox.locator('article.financeBox').filter({ hasText: marker })
  const decision = reviewEntry.locator('form').first()
  await decision.locator('[name=status]').selectOption('APPLIED')
  await decision.locator('[name=evidence_ref]').fill('reviewer-verified-invoice')
  const decisionResponse = reviewer.waitForResponse(request =>
    new URL(request.url()).pathname === `/api/v1/admin/finance/reconciliation/${fixture.caseId}/decision`)
  await decision.getByRole('button', { name: 'Lưu quyết định độc lập' }).click()
  assert.equal((await decisionResponse).status(), 200)

  const retryResult = await reviewer.evaluate(async ({ caseId }) => {
    const response = await fetch(`/api/v1/admin/finance/reconciliation/${caseId}/decision`, {
      method: 'POST', headers: { Authorization: 'Bearer ' + localStorage.getItem('flowerai_token'),
        'Content-Type': 'application/json' },
      body: JSON.stringify({ status: 'APPLIED', reason: 'EVIDENCE_VERIFIED',
        evidence_ref: 'reviewer-verified-invoice' }),
    })
    const detail = await fetch(`/api/v1/admin/finance/reconciliation/${caseId}`, {
      headers: { Authorization: 'Bearer ' + localStorage.getItem('flowerai_token') },
    })
    return { status: response.status, history: (await detail.json()).history }
  }, { caseId: fixture.caseId })
  assert.equal(retryResult.status, 200, 'identical decision retries are idempotent')
  assert.equal(retryResult.history.length, 2, 'retry must not append a duplicate audit event')

  const appliedBox = await filterCase(reviewer, 'APPLIED')
  const appliedEntry = appliedBox.locator('article.financeBox').filter({ hasText: /SHIPPING.*Đã áp dụng/ })
  await appliedEntry.waitFor()
  await appliedEntry.getByRole('button', { name: 'Xem nhật ký kiểm toán' }).click()
  await appliedEntry.locator('ol.financeList li').nth(1).waitFor()
  assert.match(await appliedEntry.locator('ol.financeList').innerText(), /reviewer-verified-invoice/)

  const customer = await login('customer@example.com', '/')
  const forbidden = await customer.evaluate(async () => {
    const response = await fetch('/api/v1/admin/finance/reconciliation', {
      headers: { Authorization: 'Bearer ' + localStorage.getItem('flowerai_token') },
    })
    return response.status
  })
  assert.equal(forbidden, 403, 'non-admin must not access financial cases')
  assert.deepEqual(pageErrors, [])
  console.log('PASS PostgreSQL-backed Admin reconciliation filters, COD obligation, audit history, maker-checker and RBAC')
} finally {
  await browser.close()
}
