import assert from 'node:assert/strict'
import { request as httpsRequest } from 'node:https'
import { chromium } from 'playwright'

const [, , port, executablePath, runWithProviders] = process.argv
const origin = 'https://www.academic.test'
const fixture = JSON.parse(await new Promise(resolve => {
  let data = ''
  process.stdin.setEncoding('utf8').on('data', value => { data += value }).on('end', () => resolve(data))
}))
const browser = await chromium.launch({ executablePath, args: [
  '--no-proxy-server', `--host-resolver-rules=MAP www.academic.test 127.0.0.1:${port}`,
] })

async function session(width = 1440) {
  const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width, height: 850 },
    isMobile: width < 600, hasTouch: width < 600 })
  const page = await context.newPage()
  await page.goto(origin + '/login')
  return { context, page }
}

function request(page, path, body) {
  return page.evaluate(async ({ path, body }) => {
    const response = await fetch('/api/v1' + path, body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })
    return { status: response.status, data: await response.json().catch(() => null) }
  }, { path, body })
}

async function passwordLogin(page, role) {
  await page.locator('input[type=email]').fill(`academic-${role}@example.com`)
  await page.locator('input[autocomplete=current-password]').fill(fixture[role])
  const [found] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/auth/login') && response.request().method() === 'POST'),
    page.locator('form button.authSubmit').click(),
  ])
  assert.equal(found.status(), 204)
  await page.waitForURL(url => url.pathname === (role === 'customer' ? '/' : `/${role}`))
  assert.equal((await request(page, '/auth/me')).data.role, role.toUpperCase())
}

function rejectedOrigin(path, issuer) {
  return new Promise((resolve, reject) => {
    const payload = JSON.stringify({ action: 'login' })
    const probe = httpsRequest({ host: '127.0.0.1', port, servername: 'www.academic.test',
      method: 'POST', path: '/api/v1' + path, rejectUnauthorized: false,
      headers: { Host: 'www.academic.test', 'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(payload), ...(issuer ? { Origin: issuer } : {}) },
    }, response => { response.resume(); response.on('end', () => resolve(response.statusCode)) })
    probe.on('error', reject)
    probe.end(payload)
  })
}

async function handoff(context, provider, data, { abandon = false } = {}) {
  let callback, binding
  const pattern = provider === 'google' ? /accounts\.google\.com\/o\/oauth2\/v2\/auth\?/ : /www\.facebook\.com\/v\d+\.\d+\/dialog\/oauth\?/
  let seen
  const triggered = new Promise(resolve => { seen = resolve })
  await context.route(pattern, async route => {
    const url = new URL(route.request().url())
    const params = url.searchParams
    assert.equal(params.get('redirect_uri'), `${origin}/api/v1/auth/social/${provider}/callback`)
    assert.equal(params.get('response_type'), 'code')
    if (provider === 'google') {
      assert.equal(params.get('code_challenge_method'), 'S256')
      assert.equal(params.get('scope'), 'openid email profile')
    } else assert.equal(params.get('scope'), 'public_profile')
    const code = Buffer.from(JSON.stringify({ ...data, nonce: params.get('nonce'), challenge: params.get('code_challenge') })).toString('base64url')
    const query = new URLSearchParams({ code, state: params.get('state') })
    callback = `${params.get('redirect_uri')}?${query}`
    binding = (await context.cookies()).find(item => item.name === '__Host-ai_flower_oauth')
    assert.ok(binding?.secure && binding.httpOnly && binding.sameSite === 'Lax')
    if (abandon) await route.fulfill({ status: 200, body: 'OAuth fixture paused' })
    else await route.fulfill({ status: 302, headers: { location: callback } })
    seen()
  }, { times: 1 })
  return async () => { await triggered; return { callback, binding } }
}

async function socialLogin(provider, profile, route, width = 1440) {
  const entry = await session(width)
  const transport = await handoff(entry.context, provider, profile)
  const button = entry.page.getByRole('button', { name: `Đăng nhập bằng ${provider === 'google' ? 'Google' : 'Facebook'}` })
  await button.waitFor()
  if (provider === 'google') {
    const dimensions = await button.locator('img').evaluate(async image => {
      await image.decode()
      return [image.width, image.height]
    })
    assert.deepEqual(dimensions, [18, 18])
    assert.ok(await button.evaluate(async element => {
      const fonts = await document.fonts.load('500 14px "Google Sans"', element.textContent.trim())
      return fonts.length > 0 && getComputedStyle(element).backgroundColor === 'rgb(255, 255, 255)'
    }))
  }
  assert.ok(await entry.page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1))
  const next = entry.page.waitForURL(url => url.origin === origin && route(url))
  await button.click()
  const attempt = await transport()
  await next
  return { ...entry, ...attempt }
}

const linked = url => url.searchParams.get('social') === 'linked'
const reason = status => url => url.searchParams.get('social') === status
const home = url => url.pathname === '/'
const seller = url => url.pathname === '/seller'

try {
  if (runWithProviders !== 'true') {
    const { context, page } = await session(390)
    assert.deepEqual((await request(page, '/auth/social/providers')).data, { providers: [] })
    assert.equal((await request(page, '/auth/social/google/start', { action: 'login' })).status, 404)
    assert.equal((await request(page, '/auth/social/facebook/start', { action: 'login' })).status, 404)
    assert.equal(await page.getByRole('button', { name: /Đăng nhập bằng (Google|Facebook)/ }).count(), 0)
    await context.close()
    console.log('PASS provider routes and buttons stay disabled without credentials')
  } else {
    assert.equal(await rejectedOrigin('/auth/social/google/start', 'https://foreign.example'), 403)
    assert.equal(await rejectedOrigin('/auth/social/google/start'), 403)
    const google = { subject: 'google-new-customer', email: 'social-customer@gmail.com', test: 'role' }
    const first = await socialLogin('google', google, home, 390)
    const identity = (await request(first.page, '/auth/me')).data
    assert.equal(identity.role, 'CUSTOMER')
    assert.equal((await request(first.page, '/admin/summary')).status, 403)
    assert.equal((await request(first.page, '/seller/orders')).status, 403)
    assert.equal((await request(first.page, '/drivers/me')).status, 403)
    const cookie = (await first.context.cookies()).find(row => row.name === '__Host-ai_flower_session')
    assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === 'Lax')
    assert.equal((await request(first.page, '/auth/logout', {})).status, 204)
    await first.context.addCookies([cookie])
    assert.equal((await request(first.page, '/auth/me')).status, 401)
    await first.context.addCookies([first.binding])
    await first.page.goto(first.callback)
    assert.ok(reason('invalid')(new URL(first.page.url())))
    await first.context.close()
    const repeated = await socialLogin('google', { ...google, email: 'different-address@example.com' }, home)
    assert.equal((await request(repeated.page, '/auth/me')).data.id, identity.id)
    await repeated.context.close()
    console.log('PASS Google Customer signup, session, repeat login, logout and consumed-state replay')

    const duplicate = await socialLogin('google', { subject: 'new-provider-id', email: 'AcAdEmIc-CuStOmEr@example.com' }, reason('link_required'))
    assert.equal((await request(duplicate.page, '/auth/me')).status, 401)
    await duplicate.page.getByRole('alert').filter({ hasText: 'xác minh tài khoản AI FLOWER hiện có' }).waitFor()
    await duplicate.context.close()
    for (const [email, test] of [['unapproved@gmail.com', 'role'], ['unverified@example.com', 'email'],
      ['external@example.com', 'external']]) {
      const denied = await socialLogin('google', { subject: `denied-${test}`, email, test }, reason('signup_unavailable'))
      assert.equal((await request(denied.page, '/auth/me')).status, 401)
      await denied.page.getByRole('alert').filter({ hasText: 'chưa đủ điều kiện tạo tài khoản' }).waitFor()
      await denied.context.close()
    }
    for (const failure of ['nonce', 'audience', 'issuer', 'expired', 'signature']) {
      const rejected = await socialLogin('google', { subject: `negative-${failure}`, email: `negative-${failure}@example.com`, test: failure },
        reason('failed'))
      assert.equal((await request(rejected.page, '/auth/me')).status, 401)
      await rejected.context.close()
    }
    const pending = await session()
    const handoffPending = await handoff(pending.context, 'google', google, { abandon: true })
    await pending.page.getByRole('button', { name: 'Tiếp tục với Google' }).click()
    const control = await handoffPending()
    const copied = await session()
    await copied.page.goto(control.callback)
    assert.ok(reason('invalid')(new URL(copied.page.url())))
    await copied.context.close()
    await pending.page.goto(control.callback)
    await pending.page.waitForURL(home)
    await pending.context.close()
    console.log('PASS exact redirect, PKCE, JWT, email collision, Google allowlist, Vietnamese notices and browser-bound state')

    const admin = await session()
    await passwordLogin(admin.page, 'admin')
    assert.equal((await request(admin.page, '/auth/social/google/start', { action: 'link', password: fixture.admin })).status, 403)
    await admin.context.close()

    const driver = await session()
    await passwordLogin(driver.page, 'driver')
    assert.equal((await request(driver.page, '/drivers/me')).status, 200)
    assert.equal((await request(driver.page, '/auth/social/google/start', { action: 'link', password: fixture.driver })).status, 403)
    await driver.context.close()

    const owner = await session()
    await passwordLogin(owner.page, 'seller')
    const openSecurity = async () => {
      await owner.page.goto(origin + '/seller?tab=settings')
      await owner.page.getByRole('heading', { name: 'Đăng nhập liên kết' }).waitFor()
    }
    const confirmConnection = async (page, action, label, password) => {
      const trigger = page.getByRole('button', { name: `${action} ${label}`, exact: true })
      await trigger.click()
      await page.getByLabel('Mật khẩu hiện tại', { exact: true }).fill(password)
      const confirmation = action === 'Liên kết' ? `Tiếp tục với ${label}` : 'Xác nhận hủy liên kết'
      await page.getByRole('button', { name: confirmation, exact: true }).click()
    }
    await openSecurity()
    const linkGoogle = owner.page.getByRole('button', { name: 'Liên kết Google', exact: true })
    assert.equal(await owner.page.getByLabel('Mật khẩu hiện tại', { exact: true }).count(), 0)
    await linkGoogle.click()
    assert.equal(await linkGoogle.getAttribute('aria-expanded'), 'true')
    assert.equal(await owner.page.getByRole('button', { name: 'Tiếp tục với Google', exact: true }).isEnabled(), false)
    await owner.page.getByRole('button', { name: 'Quay lại', exact: true }).click()
    assert.equal(await owner.page.getByLabel('Mật khẩu hiện tại', { exact: true }).count(), 0)
    const invalidPassword = await request(owner.page, '/auth/social/google/start', { action: 'link', password: 'incorrect-test-password' })
    assert.equal(invalidPassword.status, 401)
    const externalSeller = { subject: 'existing-seller-google', email: 'academic-seller@example.com' }
    const facebook = { subject: '101234567890' }
    for (const [provider, label, profile] of [['google', 'Google', externalSeller], ['facebook', 'Facebook', facebook]]) {
      await openSecurity()
      const transport = await handoff(owner.context, provider, profile)
      await Promise.all([owner.page.waitForURL(linked), transport(),
        confirmConnection(owner.page, 'Liên kết', label, fixture.seller)])
    }
    assert.deepEqual((await request(owner.page, '/auth/social/links')).data.linked.sort(), ['facebook', 'google'])
    assert.equal((await request(owner.page, '/auth/me')).data.role, 'SELLER')
    await owner.context.close()

    const competing = await session()
    await passwordLogin(competing.page, 'customer')
    await competing.page.goto(origin + '/settings')
    const competeTransport = await handoff(competing.context, 'google', externalSeller)
    const conflict = competing.page.waitForURL(reason('conflict'))
    await confirmConnection(competing.page, 'Liên kết', 'Google', fixture.customer)
    await competeTransport()
    await conflict
    assert.deepEqual((await request(competing.page, '/auth/social/links')).data.linked, [])
    assert.equal((await request(competing.page, '/auth/me')).data.role, 'CUSTOMER')
    const wrongAccountTransport = await handoff(competing.context, 'google', {
      ...externalSeller, subject: 'different-google-with-seller-email',
    })
    const wrongAccount = competing.page.waitForURL(reason('link_email_conflict'))
    await confirmConnection(competing.page, 'Liên kết', 'Google', fixture.customer)
    await wrongAccountTransport()
    await wrongAccount
    await competing.page.getByRole('alert').filter({ hasText: 'thuộc một tài khoản AI FLOWER khác' }).waitFor()
    assert.deepEqual((await request(competing.page, '/auth/social/links')).data.linked, [])
    await competing.context.close()

    for (const failure of ['app_id', 'different_subject']) {
      const rejected = await socialLogin('facebook', { ...facebook, test: failure }, reason('failed'))
      assert.equal((await request(rejected.page, '/auth/me')).status, 401)
      await rejected.context.close()
    }
    const resumed = await socialLogin('facebook', facebook, seller, 390)
    assert.equal((await request(resumed.page, '/auth/me')).data.role, 'SELLER')
    assert.equal((await request(resumed.page, '/admin/summary')).status, 403)
    assert.equal((await request(resumed.page, '/auth/logout', {})).status, 204)
    await resumed.context.close()
    const googleSeller = await socialLogin('google', externalSeller, seller)
    const sessionBeforeUnlink = (await googleSeller.context.cookies()).find(row => row.name === '__Host-ai_flower_session')
    await googleSeller.page.goto(origin + '/seller?tab=settings')
    await confirmConnection(googleSeller.page, 'Hủy liên kết', 'Google', fixture.seller)
    await googleSeller.page.getByText('Đã hủy liên kết Google.').waitFor()
    assert.deepEqual((await request(googleSeller.page, '/auth/social/links')).data.linked, ['facebook'])
    const old = await session()
    await old.context.addCookies([sessionBeforeUnlink])
    assert.equal((await request(old.page, '/auth/me')).status, 401)
    await old.context.close()
    await googleSeller.context.close()
    const unlinked = await socialLogin('google', externalSeller, reason('link_required'))
    assert.equal((await request(unlinked.page, '/auth/me')).status, 401)
    await unlinked.context.close()
    console.log('PASS Customer/Seller/Admin RBAC, password re-auth, link/unlink, and Facebook token checks and logout')
  }
} finally {
  await browser.close()
}
