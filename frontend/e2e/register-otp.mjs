import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { createRequire } from 'node:module'
import { after, before, test } from 'node:test'

const origin = new URL(process.argv[2])
assert.equal(origin.hostname, '127.0.0.1')
const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')

const email = 'otp-fixture@example.com'
const code = '012345'
const incorrect = 'Mã OTP không chính xác.'
const expired = 'Mã OTP không tồn tại hoặc đã hết hạn.'
const limited = 'Bạn đã nhập sai OTP quá số lần cho phép.'
const resendLimited = 'Vui lòng chờ trước khi yêu cầu mã OTP mới.'
const sent = 'Mã OTP đã được gửi lại.'
let browser

before(async () => {
  browser = await chromium.launch({ executablePath: process.env.BROWSER_EXECUTABLE || undefined })
})
after(() => browser?.close())

async function scenario(t, options = {}) {
  const context = await browser.newContext({
    viewport: options.viewport || { width: 1440, height: 900 },
    isMobile: Boolean(options.viewport),
    hasTouch: Boolean(options.viewport),
    reducedMotion: 'no-preference',
  })
  t.after(() => context.close())
  const counts = {}
  await context.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin.origin) return route.abort()
    if (!url.pathname.startsWith('/api/v1/')) return route.continue()
    const path = url.pathname.slice('/api/v1/'.length)
    const count = counts[path] = (counts[path] || 0) + 1
    let status = 200
    let json = []
    if (path === 'auth/register') {
      status = options.pending ? 409 : 202
      json = options.pending ? { detail: 'Email already exists' } : { email_verification_required: true }
    } else if (path === 'auth/verify-email') {
      assert.equal(route.request().postDataJSON().email, email)
      const [result, message] = options.verify?.[count - 1] || [200, 'Email đã được xác thực.']
      status = result
      json = status === 200 ? { message } : { detail: message }
    } else if (path === 'auth/resend-verification') {
      assert.equal(route.request().postDataJSON().email, email)
      const [result, message] = options.resend?.[count - 1] || [200, sent]
      status = result
      json = status === 200 ? { message } : { detail: message }
    } else if (path === 'auth/login') {
      json = { access_token: randomUUID(), token_type: 'bearer' }
    } else if (path === 'auth/me') {
      json = { id: 1, role: 'CUSTOMER', full_name: 'OTP Fixture', email }
    } else if (path === 'cart') {
      json = { items: [] }
    }
    await route.fulfill({ status, json })
  })
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  await page.clock.install()
  await page.goto(new URL('/register', origin).href)
  const password = `Fixture-${randomUUID()}`
  await page.getByLabel('Họ và tên').fill('OTP Fixture')
  await page.getByLabel('Email', { exact: true }).fill(email)
  await page.getByLabel('Mật khẩu', { exact: true }).fill(password)
  await page.getByLabel('Xác nhận mật khẩu', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Đăng ký & nhận mã OTP' }).click()
  await page.getByRole('heading', { name: 'Xác thực email', exact: true }).waitFor()
  const cells = page.getByRole('group', { name: 'Mã OTP 6 chữ số' }).getByRole('textbox')
  return { page, counts, cells, resend: page.getByRole('button', { name: 'Gửi lại mã OTP' }) }
}

async function enterCode({ page, cells }, value = code) {
  await cells.first().click()
  await page.keyboard.type(value)
}

async function assertOtpVisible({ page, cells }) {
  const layout = await cells.evaluateAll(inputs => inputs.map(input => {
    const { left, right, width, height, top } = input.getBoundingClientRect()
    return { opacity: Number(getComputedStyle(input).opacity), left, right, width, height, top, viewport: innerWidth }
  }))
  assert.equal(layout.length, 6)
  assert.ok(layout.every(cell => cell.opacity > 0), 'All OTP cells must remain painted after an error')
  assert.ok(layout.every(cell => cell.width > 0 && cell.height > 0 && cell.left >= 0 && cell.right <= cell.viewport))
  assert.ok(layout.every(cell => Math.abs(cell.top - layout[0].top) <= 3))
  assert.equal(await page.locator('.authChip b').textContent(), email)
}

for (const [name, viewport] of [['desktop', undefined], ['mobile', { width: 360, height: 800 }]]) {
  for (const message of [incorrect, expired]) {
    test(`${name} keeps all OTP cells painted after "${message}"`, async t => {
      const fixture = await scenario(t, { viewport, verify: [[400, message]] })
      await enterCode(fixture)
      await fixture.page.getByText(message, { exact: true }).waitFor()
      await fixture.page.clock.runFor(900)
      await assertOtpVisible(fixture)
      assert.ok(await fixture.cells.first().isEnabled())
      await fixture.page.waitForFunction(() => document.activeElement === document.querySelector('.otpCell'))
      assert.deepEqual(await fixture.cells.evaluateAll(inputs => inputs.map(input => input.value)), Array(6).fill(''))
      await enterCode(fixture, '654321')
      await fixture.page.waitForURL(origin.origin + '/')
      assert.equal(fixture.counts['auth/verify-email'], 2)
    })
  }
}

test('resend clears the old code, announces success and restarts the cooldown without duplicate requests', async t => {
  const fixture = await scenario(t)
  await enterCode(fixture, '012')
  assert.ok(await fixture.resend.isDisabled())
  await fixture.page.clock.runFor(60_000)
  await fixture.resend.click({ trial: true })
  await fixture.resend.evaluate(button => { button.click(); button.click() })
  await fixture.page.getByText(sent, { exact: true }).waitFor()
  assert.equal(fixture.counts['auth/resend-verification'], 1)
  assert.ok(await fixture.resend.isDisabled())
  assert.equal(await fixture.page.locator('.otpRing span').textContent(), '60')
  assert.deepEqual(await fixture.cells.evaluateAll(inputs => inputs.map(input => input.value)), Array(6).fill(''))
  await fixture.page.waitForFunction(() => document.activeElement === document.querySelector('.otpCell'))
})

test('pending account stays on verification when the server cooldown prevents resend', async t => {
  const fixture = await scenario(t, { pending: true, resend: [[429, resendLimited]] })
  await fixture.page.getByText(resendLimited, { exact: true }).waitFor()
  await fixture.page.clock.runFor(900)
  await assertOtpVisible(fixture)
  assert.ok(await fixture.resend.isDisabled())
  assert.ok(await fixture.cells.first().isEnabled())
  await enterCode(fixture)
  await fixture.page.waitForURL(origin.origin + '/')
  assert.equal(fixture.counts['auth/resend-verification'], 1)
})

test('a successful resend for a pending account reports the API message and preserves the email', async t => {
  const fixture = await scenario(t, { pending: true })
  await fixture.page.getByText(sent, { exact: true }).waitFor()
  await fixture.page.clock.runFor(900)
  await assertOtpVisible(fixture)
  assert.ok(await fixture.resend.isDisabled())
  assert.equal(fixture.counts['auth/resend-verification'], 1)
})

test('attempt limit leaves OTP visible and requires a new code before retrying', async t => {
  const fixture = await scenario(t, { verify: [[429, limited]] })
  await enterCode(fixture)
  await fixture.page.getByText(limited, { exact: true }).waitFor()
  await fixture.page.clock.runFor(900)
  await assertOtpVisible(fixture)
  assert.ok(await fixture.cells.first().isDisabled())
  assert.ok(await fixture.page.getByRole('button', { name: 'Xác thực email', exact: true }).isDisabled())
  await fixture.page.clock.runFor(60_000)
  await fixture.resend.click()
  await fixture.page.getByText(sent, { exact: true }).waitFor()
  assert.ok(await fixture.cells.first().isEnabled())
  await enterCode(fixture)
  await fixture.page.waitForURL(origin.origin + '/')
  assert.equal(fixture.counts['auth/verify-email'], 2)
})
