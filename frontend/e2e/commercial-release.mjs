import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash, createHmac, randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright'
import { verifyAuthForms } from './auth-qa02.mjs'
import { verifyStorefront } from './storefront-qa03.mjs'
import { verifyCheckoutExperience } from './checkout-qa04.mjs'
import { verifySellerInventory } from './seller-qa05.mjs'
import { verifyAdminFinance } from './finance-qa07.mjs'
import { verifyQa08 } from './ui-ux-qa08.mjs'
import { verifyQa09 } from './crm-mis-ai-qa09.mjs'
import { verifyQa10 } from './storefront-qa10.mjs'
import { verifyDriverDelivery } from './driver-qa06.mjs'
import { verifyUrgentUi } from './urgent-ui-closure.mjs'
import { observeDemoMode } from './demo-diagnostics.mjs'
import { installCommercialImageFixture, verifyCommercialImageRetry } from './commercial-ai-image.mjs'
import { navigateAdminWorkspace } from './workspace-navigation.mjs'

const [port, apiContainer, executablePath, mode] = process.argv.slice(2)
const passwords = JSON.parse(await new Promise(resolve => {
  let data = ''
  process.stdin.setEncoding('utf8').on('data', chunk => { data += chunk }).on('end', () => resolve(data))
}))
const origin = 'https://pilot.flower.test'
const browser = await chromium.launch({ executablePath,
  args: ['--no-proxy-server', `--host-resolver-rules=MAP pilot.flower.test 127.0.0.1:${port}`] })

async function request(page, path, method = 'GET', data, headers = {}) {
  const send = () => page.evaluate(async ({ path, method, data, headers }) => {
    const res = await fetch(`/api/v1${path}`, { method, headers: { 'Content-Type': 'application/json', ...headers },
      body: data === undefined ? undefined : JSON.stringify(data) })
    return { status: res.status, data: await res.json().catch(() => null),
      retryAfter: res.headers.get('Retry-After') }
  }, { path, method, data, headers })
  const result = await send()
  // Dashboard reads share the Admin request budget with the following role checks.
  if (result.status !== 429 || !path.startsWith('/admin/') || path === '/admin/finance/confirmation') return result
  const seconds = Number(result.retryAfter)
  assert(Number.isInteger(seconds) && seconds > 0 && seconds <= 60)
  await delay(seconds * 1000 + 250)
  return send()
}

async function confirmAdminRequest(page, path, body) {
  const fingerprint = createHash('sha256').update(body === undefined ? '' : JSON.stringify(body)).digest('hex')
  const confirm = () => request(page, '/admin/finance/confirmation', 'POST',
    { password: passwords.ADMIN, path, fingerprint })
  let response = await confirm()
  if (response.status === 429) {
    await delay((Number(response.retryAfter) || 300) * 1000 + 500)
    response = await confirm()
  }
  const result = checked(response)
  return request(page, path, 'POST', body, { 'X-Finance-Confirmation': result.confirmation })
}

function evidence(page, path, field, data) {
  return page.evaluate(async ({ path, field, data }) => {
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('2d')
    context.fillStyle = data.phase === 'PICKUP' ? '#ca7590' : '#f17b44'
    context.fillRect(0, 0, 100, 100)
    const form = new FormData()
    const image = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
    form.append(field, image, 'test-evidence.png')
    for (const [key, value] of Object.entries(data)) form.append(key, value)
    const res = await fetch(`/api/v1${path}`, { method: 'POST', body: form })
    return { status: res.status, data: await res.json() }
  }, { path, field, data })
}

async function browserLogin(page, email, password, role) {
  // A revoked session has already redirected here. Preserve that completed
  // transition instead of reloading while two stale tabs are synchronizing.
  if (!page.url().startsWith(origin + '/login?session=replaced')) await page.goto(origin + '/login')
  await page.locator('input[type=email]').fill(email)
  await page.locator('input[type=password]').fill(password)
  const [login] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/v1/auth/login')),
    page.locator('form button.authSubmit').click(),
  ])
  assert.equal(login.status(), 204)
  assert.equal((await request(page, '/auth/me')).data.role, role)
  const cookies = await page.context().cookies(origin)
  assert(cookies.some(cookie => cookie.name.startsWith('__Host-') && cookie.httpOnly && cookie.secure))
  assert.equal(await page.evaluate(() => localStorage.getItem('flowerai_token')), null)
}

// Exercise the actual commercial proxy for public files and direct SPA navigation.
const licenseContext = await browser.newContext({ ignoreHTTPSErrors: true })
try {
  // Use Chromium itself so the fixture's host-resolver rule and TLS apply.
  // APIRequestContext uses Node DNS and cannot resolve this synthetic hostname.
  const licensePage = await licenseContext.newPage()
  for (const [file, marker] of [
    ['local-image-NOTICE.txt', 'onnx-community/siglip2-base-patch16-224-ONNX'],
    ['Apache-2.0.txt', 'Apache License'],
    ['onnxruntime-1.31.1-MIT.txt', 'MIT License'],
  ]) {
    const response = await licensePage.goto(`${origin}/licenses/${file}`)
    assert.equal(response.status(), 200, `Public model license ${file}`)
    assert.match(response.headers()['content-type'], /^text\/plain/)
    assert((await response.text()).includes(marker))
  }
  for (const path of ['/licenses/missing.txt', '/config/private.txt']) {
    assert.equal((await licensePage.goto(origin + path)).status(), 404)
  }
  console.log('PASS exact public model license allowlist and unknown-text 404')
  for (const path of ['/vouchers', '/vouchers/?saved=true']) {
    const response = await licensePage.goto(origin + path, { waitUntil: 'commit' })
    assert.equal(response.status(), 200, `Commercial voucher center direct navigation ${path}`)
    assert.match(response.headers()['content-type'], /^text\/html/)
  }
  assert.equal((await licensePage.goto(origin + '/vouchers/not-a-route', { waitUntil: 'commit' })).status(), 404)
  console.log('PASS Commercial voucher center deep links and unknown-subroute 404')
} finally { await licenseContext.close() }

if (mode === '--demo-read-only') {
  try {
    for (const [role, dashboard, apiPath] of [
      ['CUSTOMER', '/profile?tab=orders', '/orders'],
      ['SELLER', '/seller', '/seller/shop'],
      ['DRIVER', '/driver', '/drivers/jobs'],
      ['ADMIN', '/admin', '/admin/summary'],
    ]) {
      const context = await browser.newContext({ ignoreHTTPSErrors: true })
      let demo
      try {
        const page = await context.newPage()
        demo = observeDemoMode(page, role, process.env.QA08_SCREENSHOTS)
        page.on('requestfailed', failed => {
          const url = new URL(failed.url())
          if (url.origin === origin && url.pathname.startsWith('/api/v1/')) {
            console.error(`${role} fixture ${failed.method()} ${url.pathname}: ${failed.failure()?.errorText}`)
          }
        })
        await page.goto(origin + '/login')
        await demo.expect('login')
        // Sign in through the actual same-origin request and cookie jar. The
        // standard browser suite exercises the login form and its validation.
        const login = await request(page, '/auth/login', 'POST', {
          username: `${role.toLowerCase()}@example.org`, password: passwords[role],
        })
        assert.equal(login.status, 204, role)
        assert((await context.cookies(origin)).some(cookie =>
          cookie.name.startsWith('__Host-') && cookie.httpOnly && cookie.secure))
        assert.equal((await request(page, '/auth/me')).data.role, role)
        const loaded = page.waitForResponse(response => response.url().includes('/api/v1' + apiPath) && response.status() === 200)
        await page.goto(origin + dashboard)
        await loaded
        await demo.expect('dashboard')
        checked(await request(page, '/products'))
        const blocked = await request(page, '/orders/checkout', 'POST', {})
        assert.equal(blocked.status, 403)
        assert.match(blocked.data.detail, /Chế độ trình diễn/)
        assert.equal((await request(page, '/auth/logout', 'POST')).status, 204)
        assert.equal((await request(page, '/auth/me')).status, 401)
      } finally { demo?.dispose(); await context.close() }
    }
    await new Promise(resolve => process.stdout.write(
      'PASS Commercial demo browser login, dashboard, direct write denial and logout for all four roles\n', resolve))
  } finally { await browser.close() }
  process.exit(0)
}

function checked(result, status = 200) {
  assert.equal(result.status, status, JSON.stringify(result.data))
  return result.data
}

async function readWithRateLimitRetry(page, path) {
  for (let attempt = 0; attempt < 5; attempt++) {
    const result = await request(page, path)
    if (result.status !== 429) return result
    const retryAfter = Math.max(1, Number(result.retryAfter) || 1)
    await delay(retryAfter * 1000 + 150)
  }
  return request(page, path)
}

const viewports = [360, 390, 768, 1024, 1366, 1440, 1920]

async function assertFits(page, label) {
  const { overflow, staleFont } = await page.evaluate(() => {
    // Some Admin overlays and route transitions render outside the commercial
    // shell. Use the shell when present, then the back-office root/body so the
    // responsive check remains valid for those layouts too.
    const root = document.querySelector('.commercial-ui') ||
      document.querySelector('.backOfficeShell') || document.body
    const font = getComputedStyle(root).fontFamily
    return { overflow: document.documentElement.scrollWidth - innerWidth,
      staleFont: [...root.querySelectorAll('main input, main select, main button, main textarea')]
        .filter(node => node.getClientRects().length).some(node => getComputedStyle(node).fontFamily !== font) }
  })
  assert(overflow <= 1, `${label} overflows by ${overflow}px at ${page.viewportSize().width}px`)
  assert(!staleFont, `${label} has inconsistent controls at ${page.viewportSize().width}px`)
}

async function openScreen(page, path, selector, width) {
  await page.setViewportSize({ width, height: 900 })
  await page.goto(origin + path)
  await page.locator(selector).waitFor()
  await assertFits(page, path)
}

async function checkWidths(page, label, interact) {
  for (const width of viewports) {
    await page.setViewportSize({ width, height: 900 })
    if (interact) await interact()
    await assertFits(page, label)
  }
}

async function checkFinanceWallet(page, role) {
  const seller = role === 'SELLER'
  const label = seller ? 'Seller finance' : 'Driver income'
  const endpoint = seller ? '/seller/finance' : '/drivers/wallet'
  const wallet = seller ? page.locator('#seller-revenue-wallet')
    : page.locator('.financePanel').filter({ has: page.getByRole('heading', { name: 'Ví thu nhập tài xế' }) })
  const balance = wallet.locator('.financeAvailable dd')
  const boundary = page.getByRole('heading', { name: 'AI FLOWER chưa thể hiển thị' })
  const errors = []
  const onError = error => {
    if (/\bReferenceError\b|driver is not defined/.test(String(error))) errors.push(String(error))
  }
  const onConsole = message => { if (message.type() === 'error') onError(message.text()) }
  page.on('pageerror', onError)
  page.on('console', onConsole)
  const pattern = '**/api/v1' + endpoint
  let release
  const held = new Promise(resolve => { release = resolve })
  const failFirstLoad = async route => {
    await held
    await route.fulfill({ status: 503, json: { detail: 'Fixture: ví tạm thời không khả dụng' } })
  }
  await page.route(pattern, failFirstLoad)
  try {
    await page.goto(origin + (seller ? '/seller?tab=finance' : '/driver'))
    if (!seller) await page.locator('.driverTabs').getByRole('button', { name: 'Thu nhập', exact: true }).click()
    const loading = wallet.getByText('Đang tải dữ liệu tài chính…', { exact: true })
    await loading.waitFor()
    assert.equal(await balance.count(), 0)
    const failed = page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1' + endpoint && r.status() === 503)
    release()
    await failed
    await wallet.getByText('Fixture: ví tạm thời không khả dụng').waitFor()
    assert.equal(await balance.count(), 0)
    await page.unroute(pattern, failFirstLoad)
    const [response] = await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1' + endpoint && r.status() === 200),
      wallet.getByRole('button', { name: 'Tải lại', exact: true }).click(),
    ])
    const data = await response.json()
    assert(data.available != null && Number(data.available) === 0, label + ' fixture balance')
    assert.equal(seller ? data.withdrawal_min : data.minimum_vnd, 50000)
    assert.equal((await Promise.race([
      balance.waitFor({timeout: 10000}).then(() => 'rendered'),
      boundary.waitFor({timeout: 10000}).then(() => 'boundary'),
    ])), 'rendered', label + ' errors: ' + errors.join(', '))
    const verifyContent = async () => {
      await wallet.getByRole('heading', { name: 'Yêu cầu rút tiền', exact: true }).waitFor()
      assert.equal((await balance.textContent()).trim(), '0\u00a0₫')
      assert.equal(await boundary.count(), 0)
      assert.equal(await loading.count(), 0)
      assert.equal(await wallet.getByRole('button', { name: 'Gửi yêu cầu rút' }).count(), 0)
    }
    await verifyContent()
    assert.deepEqual(errors, [], label)
    if (seller) {
      await wallet.getByText('Chưa có bút toán.', { exact: true }).waitFor()
      const links = wallet.getByRole('navigation', { name: 'Tác vụ doanh thu' })
      for (const [name, id] of [['Mở Ví doanh thu', 'seller-revenue-wallet'],
        ['Đến yêu cầu rút tiền', 'seller-withdrawal-request']]) {
        const link = links.getByRole('link', { name, exact: true })
        assert.equal(await link.getAttribute('href'), '#' + id)
        await link.click()
        await page.waitForURL(url => url.hash === '#' + id)
        assert.equal(await page.locator('#' + id + ':target').count(), 1)
      }
    } else {
      assert.equal(await page.locator('#seller-withdrawal-request').count(), 0)
      await page.getByText('Chưa có khoản thu nhập nào.', { exact: true }).waitFor()
    }
    assert.equal((await request(page, seller ? '/drivers/wallet' : '/seller/finance')).status, 403)
    await checkWidths(page, label, verifyContent)
  } finally {
    release()
    await page.unroute(pattern, failFirstLoad)
    page.off('pageerror', onError)
    page.off('console', onConsole)
  }
}

async function checkAssistantAndVideo(page, product) {
  await page.goto(origin)
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 80
    canvas.height = 120
    const ctx = canvas.getContext('2d')
    ctx.fillStyle = '#955368'
    ctx.fillRect(0, 0, 80, 120)
    return canvas.toDataURL().split(',')[1]
  })
  const cover = Buffer.from(png, 'base64')
  const videoBytes = await readFile(new URL('./fixture-commercial-product.webm', import.meta.url))
  await page.route('**/media/fixture-cover.png', route => route.fulfill({ contentType: 'image/png', body: cover }))
  await page.route('**/media/fixture-product.webm', route => route.fulfill({ contentType: 'video/webm', body: videoBytes }))
  const reply = { reply: 'Kết quả hoa kiểm thử', products: [product] }
  await page.route('**/api/v1/ai/chat', route => route.fulfill({ json: reply }))
  await page.route('**/api/v1/ai/search', route => route.fulfill({ json: reply }))
  const imageCounters = await installCommercialImageFixture(page, reply)
  await page.goto(origin + '/ai')
  await page.getByRole('heading', { name: 'Trợ lý chọn hoa', exact: true }).waitFor()
  await page.getByRole('textbox', { name: 'Mô tả hoa muốn tìm', exact: true }).fill('Hoa tặng mẹ dưới 500.000 ₫')
  await page.getByRole('button', { name: 'Gửi câu hỏi', exact: true }).click()
  await page.getByText('Kết quả hoa kiểm thử').waitFor()
  const chooser = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: 'Chọn ảnh hoa mẫu', exact: true }).click()
  await (await chooser).setFiles({ name: 'test.png', mimeType: 'image/png', buffer: cover })
  await checkWidths(page, 'AI page attachment')
  await verifyCommercialImageRetry(page, imageCounters)
  await page.getByText('Tìm hoa tương tự ảnh này').waitFor()
  await page.getByRole('heading', { name: 'Trợ lý chọn hoa' }).waitFor()
  await page.getByText('Tìm hoa tương tự ảnh này').waitFor()
  await checkWidths(page, 'full assistant shared conversation')
  await page.goto(origin + '/product/' + product.id)
  const gallery = page.locator('.productGalleryView')
  const video = gallery.locator('video')
  await gallery.waitFor()
  assert.equal(await page.getByText('-20%', { exact: true }).count(), 0, 'commercial products must not show an invented discount')
  await video.waitFor()
  assert(await video.evaluate(item => item.autoplay && item.muted && !item.loop))
  await gallery.locator('img').waitFor()
  const videoButton = page.getByRole('button', { name: 'Xem video', exact: true })
  const imageButton = page.getByRole('button', { name: /Xem ảnh \d+/ }).first()
  // Hold the second download so a short video cannot finish before the manual switch.
  let releaseVideo
  const videoResponse = new Promise(resolve => { releaseVideo = resolve })
  await page.route('**/media/fixture-product.webm', async route => {
    await videoResponse
    await route.abort()
  })
  try {
    await videoButton.click()
    assert.equal(await videoButton.getAttribute('aria-pressed'), 'true')
    await imageButton.click()
    assert.equal(await imageButton.getAttribute('aria-pressed'), 'true')
  } finally { releaseVideo() }
  assert.equal(await video.count(), 0)
  console.log('PASS Commercial AI consent, vector-only retry and text/image conversation, plus muted video-first gallery and automatic cover fallback; embedding and API responses are TEST UI fixtures, not model quality evidence')
}

async function checkResponsiveScreens(customer, accounts, productId) {
  for (const [path, selector] of [
    [`/product/${productId}`, '.productDetailPage .productDetailOverview h1'], ['/cart', '.cartLine'],
    ['/checkout', '.checkoutPage .customerSummary'], ['/wallet', '.walletPage h1'], ['/settings', '.settingsAddressList'],
  ]) {
    await openScreen(customer, path, selector, viewports[0])
    await checkWidths(customer, path, path === '/wallet' ? async () => {
      await customer.getByText('Nạp qua payOS chưa mở cho tài khoản này.').waitFor()
      assert.equal(await customer.getByRole('button', { name: 'Nạp tiền', exact: true }).count(), 0)
      assert.equal(await customer.getByRole('button', { name: /rút tiền/i }).count(), 0)
    } : undefined)
  }
  const seller = accounts.SELLER
  await openScreen(seller, '/seller', '.sellerCenter h1', viewports[0])
  await checkWidths(seller, 'Seller overview')
  await seller.route('https://tile.openstreetmap.org/**', route => route.abort())
  await seller.route('https://tiles.openfreemap.org/**', route => route.abort())
  await openScreen(seller, '/seller?tab=shop', '.commercialLocation', viewports[0])
  await seller.getByRole('button', { name: /Xem vị trí trên bản đồ|Chọn vị trí trên bản đồ/ }).click()
  await seller.getByRole('region', { name: 'Bản đồ chọn vị trí' }).waitFor()
  await checkWidths(seller, 'Seller shop map')
  for (const name of ['Sản phẩm', 'Tồn kho']) {
    await seller.getByRole('tab', { name, exact: true }).click()
    await checkWidths(seller, `Seller ${name}`)
  }
  const driver = accounts.DRIVER
  await checkFinanceWallet(seller, 'SELLER')
  await openScreen(driver, '/driver', '.driverDashboard .driverTabs', viewports[0])
  await checkWidths(driver, 'Driver jobs')
  await checkFinanceWallet(driver, 'DRIVER')
  const admin = accounts.ADMIN
  await openScreen(admin, '/admin?tab=mis', '#commercial-mis-title', viewports[0])
  for (const name of [/Đội ngũ Tài xế/, /Ví & Dòng tiền/, /Đối soát nhà bán/]) {
    await navigateAdminWorkspace(admin, name)
    await checkWidths(admin, `Admin ${name}`)
  }
  console.log(`PASS commercial screens fit viewports ${viewports.join(', ')}px`)
}

try {
  const customerContext = await browser.newContext({ ignoreHTTPSErrors: true })
  const page = await customerContext.newPage()
  // Caddy was just attached to the internal Docker network. Chromium can
  // receive ERR_NETWORK_CHANGED while the runner settles. Warm up the
  // transport with read-only probes before sending the first registration.
  let stableChecks = 0
  for (let attempt = 0; attempt < 12 && stableChecks < 3; attempt += 1) {
    const ready = await page.goto(origin + '/ready', { timeout: 2000 }).catch(() => null)
    stableChecks = ready?.status() === 200 ? stableChecks + 1 : 0
    if (stableChecks < 3) await delay(2500)
  }
  assert.equal(stableChecks, 3, 'the disposable browser network must serve three consecutive /ready checks')
  await verifyAuthForms(browser, origin,
    account => browserLogin(account, 'customer@example.org', passwords.CUSTOMER, 'CUSTOMER'))
  await verifyStorefront(browser, origin)
  await verifyCheckoutExperience(browser, origin)
  await verifySellerInventory(browser, origin)
  await verifyDriverDelivery(browser, origin)
  await verifyAdminFinance(browser, origin)
  if (process.env.QA08_SCREENSHOTS) await verifyQa08(browser, origin)
  if (process.env.QA09_SCREENSHOTS) await verifyQa09(browser, origin)
  if (process.env.QA10_STOREFRONT) await verifyQa10(browser, origin, Number(port))

  page.on('requestfailed', request => {
    const target = new URL(request.url())
    if (target.origin === origin && target.pathname === '/api/v1/auth/register') {
      console.error(`Disposable registration transport error: ${request.failure()?.errorText || 'unknown'}`)
    }
  })
  await page.goto(origin + '/terms')
  await page.getByRole('heading', { name: 'Điều khoản thương mại và quyền riêng tư' }).waitFor()
  await page.locator('article[data-terms-version="public-registration-2026-12-v2"][data-terms-approved="true"]').waitFor()
  await page.getByText(/VIETMAP xử lý các tọa độ/).waitFor()
  await page.getByText(/OpenStreetMap.*OpenFreeMap.*địa chỉ IP.*ghim thủ công/).waitFor()
  for (const demo of ['/mis-demo.html', '/ecommerce-demo.html', '/academic/catalog/rose.webp']) {
    assert.equal(await page.evaluate(async path => (await fetch(path)).status, demo), 404)
  }
  await page.goto(origin + '/register')
  await page.getByRole('radio', { name: /Tài xế/ }).waitFor()
  await page.getByRole('button', { name: 'Tiếp tục với Google' }).waitFor()
  const options = await request(page, '/auth/social/registration')
  assert.equal(options.data.terms_version, 'public-registration-2026-12-v2')
  assert.equal(options.data.commercial_email_public, true)
  assert.equal(options.data.google_public, true)
  const forSignup = { full_name: 'Fixture Browser', email: 'browser-pilot@example.org', password: passwords.CUSTOMER,
    confirm_password: passwords.CUSTOMER, role: 'CUSTOMER', accept_terms: true, terms_version: options.data.terms_version, terms_document_version: options.data.terms_version }
  await page.getByLabel('Họ và tên').fill('Fixture 123')
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    await page.getByText(/Họ tên phải có từ 2 đến 120 ký tự/).waitFor()
    await assertFits(page, 'registration name validation')
  }
  await page.getByRole('radio', { name: /Tài xế/ }).check()
  await page.getByLabel('Số điện thoại').fill('abcdefgh')
  await page.getByText(/Số điện thoại cần là số Việt Nam/).waitFor()
  assert.equal((await request(page, '/auth/register', 'POST', { ...forSignup, full_name: 'Fixture 123' })).status, 422)
  const { terms_document_version: documentVersion, ...cachedSignup } = forSignup
  const staleForm = await request(page, '/auth/register', 'POST', cachedSignup)
  assert.equal(staleForm.status, 422)
  assert.match(staleForm.data.detail, /điều khoản mới/i)
  assert.equal(documentVersion, options.data.terms_version)
  await page.getByRole('radio', { name: /Khách hàng/ }).check()
  await page.getByLabel('Họ và tên').fill(forSignup.full_name)
  await page.locator('input[type=email]').fill(forSignup.email)
  await page.getByLabel('Mật khẩu', { exact: true }).fill(forSignup.password)
  await page.getByLabel('Xác nhận mật khẩu', { exact: true }).fill(forSignup.password)
  await page.locator('#register-terms-checkbox').check()
  const signupResponse = page.waitForResponse(response => response.url().endsWith('/api/v1/auth/register'))
  await page.locator('form button.authSubmit').click()
  const registered = await signupResponse
  assert.equal(registered.status(), 202)
  assert.equal(registered.request().postDataJSON().terms_document_version, documentVersion)
  const otp = execFileSync('docker', ['exec', apiContainer, 'cat', '/tmp/fixture-commercial-otp'], { encoding: 'utf8' }).trim()
  assert.match(otp, /^\d{6}$/)
  assert.equal((await request(page, '/auth/verify-email', 'POST', { email: forSignup.email, code: otp, password: forSignup.password })).status, 200)
  await browserLogin(page, forSignup.email, forSignup.password, 'CUSTOMER')
  await verifyUrgentUi(page, origin)
  assert.equal((await request(page, '/admin/mis/overview?start=2026-11-01&end=2026-12-01')).status, 403)
  const accounts = {}
  for (const role of ['SELLER', 'DRIVER', 'ADMIN']) {
    const accountContext = await browser.newContext({ ignoreHTTPSErrors: true })
    const account = await accountContext.newPage()
    await browserLogin(account, `${role.toLowerCase()}@example.org`, passwords[role], role)
    accounts[role] = account
  }
  for (const account of [page, ...Object.values(accounts)]) {
    assert.equal(await account.locator('.commercialTermsNotice').count(),0)
    await account.getByRole('button',{name:/^Thông báo/}).click()
    const notice=account.locator('#notification-panel').getByRole('link',{name:/Điều khoản và quyền riêng tư/})
    await notice.waitFor()
    assert.equal(await notice.getAttribute('href'),'/terms')
    await account.keyboard.press('Escape')
  }
  const driverCreator = accounts.ADMIN
  assert.equal((await request(driverCreator, '/admin/drivers', 'POST', {
    full_name: 'Fixture Driver', phone: 'abcdefgh', email: 'invalid-driver@example.org', password: passwords.DRIVER,
  })).status, 422)
  await driverCreator.goto(origin + '/admin')
  await navigateAdminWorkspace(driverCreator, /Đội ngũ Tài xế/)
  await driverCreator.getByRole('button', { name: 'Thêm tài xế mới' }).click()
  await driverCreator.getByPlaceholder('0901234567').fill('abcdefgh')
  for (const width of [390, 1440]) {
    await driverCreator.setViewportSize({ width, height: 900 })
    await driverCreator.getByText(/Số điện thoại cần là số Việt Nam/).waitFor()
    await assertFits(driverCreator, 'admin driver phone validation')
  }
  console.log('PASS Browser/Caddy commercial registration with mock email, four roles, secure cookies and admin MIS marked TEST')
  const product = checked(await request(page, '/products'))[0]
  await page.goto(origin + '/settings')
  await page.route('https://tile.openstreetmap.org/**', route => route.abort())
  await page.route('https://tiles.openfreemap.org/**', route => route.abort())
  await page.route('**/api/v1/locations/address-search', route => route.fulfill({
    json: [{ ref_id: 'vm:WARD:hanoi', label: 'Phường Đại Mỗ, Hà Nội' }],
  }))
  await page.getByRole('button', { name: 'Thêm địa chỉ' }).first().click()
  const addressForm = page.locator('.settingsAddressEditor')
  await addressForm.getByLabel('Người nhận').fill('Fixture Customer')
  await addressForm.getByLabel('Số điện thoại').fill('0900000000')
  await addressForm.locator('select').selectOption({ label: 'Hà Nội' })
  await addressForm.getByLabel('Quận / huyện').fill('Nam Từ Liêm')
  await addressForm.getByLabel('Địa chỉ chi tiết').fill('48 Ngọc Trục, Đại Mỗ, Hà Nội')
  assert.equal(await addressForm.getByRole('region', { name: 'Bản đồ chọn vị trí' }).count(), 0)
  const [placeResponse] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/locations/address-place'),
    addressForm.getByRole('button', { name: 'Phường Đại Mỗ, Hà Nội' }).click(),
  ])
  assert.equal(placeResponse.status(), 200, 'the TEST Backend must resolve the selected Place via the VIETMAP fixture')
  const placeAddress = (await placeResponse.json()).address
  assert.equal(placeAddress, 'phường Đại Mỗ')
  await addressForm.getByRole('region', { name: 'Bản đồ chọn vị trí' }).waitFor()
  const mapError = page.getByRole('alert').filter({ hasText: 'Không tải được lớp bản đồ' })
  await mapError.waitFor()
  assert.equal(await mapError.count(), 1)
  const mapSize = await addressForm.locator('.commercialLocationMap').evaluate(el => ({ width: el.clientWidth, height: el.clientHeight }))
  assert(mapSize.width > 0 && mapSize.height >= 230, 'visible Leaflet map must receive a non-zero layout size')
  await addressForm.getByRole('button', { name: 'Thử tải lại' }).click()
  await page.getByRole('alert').filter({ hasText: 'Không tải được lớp bản đồ' }).waitFor()
  assert.equal(await addressForm.getByLabel('Địa chỉ chi tiết').inputValue(), '48 Ngọc Trục')
  await addressForm.getByRole('button', { name: 'Đặt ghim tại tâm bản đồ' }).click()
  await addressForm.locator('.commercialLocationMarker').waitFor()
  await addressForm.getByLabel('Địa chỉ chi tiết').fill('48 Ngọc Trục')
  await addressForm.locator('.commercialLocationMarker').waitFor()
  await page.context().grantPermissions(['geolocation'], { origin })
  await page.context().setGeolocation({ latitude: 21.0001, longitude: 105.8001, accuracy: 15 })
  await addressForm.getByRole('button', { name: 'Dùng vị trí hiện tại' }).click()
  await addressForm.getByText('Đã tìm địa chỉ gần ghim', { exact: false }).waitFor()
  const detailedAddress = addressForm.getByLabel('Địa chỉ chi tiết')
  assert.equal(await detailedAddress.inputValue(), '', 'a ward-only reverse lookup cannot supply a street')
  await detailedAddress.fill('48 Ngọc Trục')
  await addressForm.getByRole('checkbox', { name: /Tôi đã kiểm tra bản đồ và xác nhận ghim/ }).check()
  const [addressCreate] = await Promise.all([
    page.waitForResponse(response => response.request().method() === 'POST' &&
      new URL(response.url()).pathname === '/api/v1/customer/addresses'),
    addressForm.getByRole('button', { name: 'Lưu địa chỉ' }).click(),
  ])
  assert.equal(addressCreate.status(), 201, 'Customer address create must succeed through the actual TEST API')
  await page.getByRole('status').filter({ hasText: /Đã lưu địa chỉ|Địa chỉ đã lưu/ }).waitFor()
  const [address] = checked(await request(page, '/customer/addresses'))
  assert.equal(Number(address.latitude), 21.0001)
  assert.equal(Number(address.longitude), 105.8001)
  assert.equal(address.address, '48 Ngọc Trục, phường Đại Mỗ')
  assert.equal(address.routing_verified, false, 'low-confidence reverse results must stay pending')
  assert.equal((await request(page, '/admin/routing-locations/pending')).status, 403)
  const pendingLocations = checked(await request(accounts.ADMIN, '/admin/routing-locations/pending'))
  assert(pendingLocations.items.some(item => item.kind === 'shop' && item.id === product.shop_id))
  assert(pendingLocations.items.some(item => item.kind === 'customer-address' && item.id === address.id))
  await page.reload()
  const saved = page.locator('.settingsAddress').filter({ hasText: '48 Ngọc Trục, phường Đại Mỗ, Hà Nội' })
  await saved.getByRole('button', { name: 'Sửa', exact: true }).click()
  assert.equal(await addressForm.getByLabel('Địa chỉ chi tiết').inputValue(), '48 Ngọc Trục')
  await addressForm.getByLabel('Địa chỉ chi tiết').fill('48 Ngọc Trục, ngách 3')
  const [addressUpdate] = await Promise.all([
    page.waitForResponse(response => response.request().method() === 'PUT' &&
      new URL(response.url()).pathname === '/api/v1/customer/addresses/' + address.id),
    addressForm.getByRole('button', { name: 'Lưu địa chỉ' }).click(),
  ])
  assert.equal(addressUpdate.status(), 200)
  await page.locator('.settingsAddressList').getByText('48 Ngọc Trục, ngách 3, phường Đại Mỗ, Hà Nội', { exact: true }).waitFor()
  assert(checked(await request(page, '/customer/addresses')).some(row => row.id === address.id && row.address === '48 Ngọc Trục, ngách 3, phường Đại Mỗ'))
  console.log('PASS commercial address result, map pin, edit stored row, reload and permissioned GPS')
  const adminRouting = accounts.ADMIN
  await adminRouting.goto(origin + '/admin')
  await adminRouting.getByRole('tab', { name: /Vận đơn & Tuyến giao/ }).click()
  const routing = adminRouting.getByRole('region', { name: 'Xác minh điểm giao nhận' })
  for (const location of [`shop/${product.shop_id}`, `customer-address/${address.id}`]) {
    const path = `/admin/routing-locations/${location}`
    const [kind, id] = location.split('/')
    await routing.locator('select').selectOption(kind)
    await routing.getByLabel('ID điểm').fill(id)
    await routing.getByRole('button', { name: 'Tải điểm' }).click()
    await routing.getByLabel('Mã phiếu xác minh').fill('fixture only')
    assert(await routing.getByRole('button', { name: 'Xác minh điểm' }).isDisabled())
    await routing.getByRole('checkbox').check()
    await routing.getByRole('button', { name: 'Xác minh điểm' }).click()
    await routing.getByRole('heading', { name: 'Đã xác minh', exact: true }).waitFor()
    assert.equal(checked(await request(accounts.ADMIN, path)).verified, true)
  }
  const afterReview = checked(await request(accounts.ADMIN, '/admin/routing-locations/pending'))
  assert(!afterReview.items.some(item => item.kind === 'shop' && item.id === product.shop_id))
  assert(!afterReview.items.some(item => item.kind === 'customer-address' && item.id === address.id))
  const providerPlace = checked(await request(page, '/locations/address-place', 'POST', { ref_id: 'auto:fixture' }))
  assert.equal(providerPlace.verification_source, 'VIETMAP_PLACE_V4')
  assert(providerPlace.location_verification_token)
  const providerAddress = checked(await request(page, '/customer/addresses', 'POST', {
    recipient_name: 'Fixture verified recipient', recipient_phone: '0900000002',
    address: providerPlace.address, city: providerPlace.city, district: providerPlace.district,
    latitude: providerPlace.latitude, longitude: providerPlace.longitude, is_default: false,
    location_verification_token: providerPlace.location_verification_token,
    location_verification_confirmed: true,
  }), 201)
  assert.equal(providerAddress.routing_verified, true, 'an exact backend-signed Place result may auto-verify')
  assert.equal((await request(page, '/auth/me', 'PUT', { full_name: 'Fixture 123' })).status, 422)
  await page.goto(origin + '/profile')
  await page.getByRole('button', { name: 'Sửa', exact: true }).first().click()
  await page.locator('#profile-full-name').fill('Fixture 🌹')
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    await page.getByText(/Họ tên phải có từ 2 đến 120 ký tự/).waitFor()
    await assertFits(page, 'profile name validation')
  }
  await page.goto(origin + '/settings')
  await page.getByRole('button', { name: 'Thêm địa chỉ', exact: true }).first().click()
  const contactEditor = page.locator('.settingsAddressEditor')
  await contactEditor.locator('input[type=tel]').fill('abcdefgh')
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    await contactEditor.getByText(/Số điện thoại cần là số Việt Nam/).waitFor()
    await assertFits(page, 'address phone validation')
  }
  checked(await request(page, '/cart/items', 'POST', { product_id: product.id, variant_id: product.variants[0].id, quantity: 1 }))
  await checkResponsiveScreens(page, accounts, product.id)
  await page.goto(origin + '/checkout')
  const addressBook = page.getByLabel('Sổ địa chỉ đã lưu')
  await addressBook.selectOption('')
  await page.locator('#checkout-recipient').fill('Fixture 123')
  await page.locator('#checkout-phone').fill('abcdefgh')
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    await page.getByText(/Họ tên phải có từ 2 đến 120 ký tự/).waitFor()
    await page.getByText(/Số điện thoại cần là số Việt Nam/).waitFor()
    await assertFits(page, 'checkout recipient validation')
  }
  await addressBook.selectOption(String(providerAddress.id))
  const estimate = checked(await request(page, `/delivery-estimate?address_id=${providerAddress.id}`))
  assert.equal(estimate.destination_verified, true)
  assert.equal(estimate.fees.STANDARD, Math.round(estimate.fees.EXPRESS * .6))
  assert.equal(estimate.shops[0].distance_source, 'ROAD')
  assert.equal(estimate.shops[0].distance_km, 2)
  assert.equal(estimate.shops[0].estimated_minutes, 13)
  await page.getByRole('list', { name: 'Phí dự kiến theo kiện' }).waitFor()
  await page.getByLabel('Ngày giao hàng').waitFor()
  await page.getByLabel('Ngày giao hàng').fill(new Date(Date.now() + 172800000).toISOString().slice(0, 10))
  const date = new Date(Date.now() + 172800000).toISOString().slice(0, 10)
  const closure = `/seller/shops/${product.shop_id}/delivery-closures/${date}`
  checked(await request(accounts.SELLER, closure, 'PUT', { closed: true }))
  const closed = checked(await request(page, `/delivery-slots?delivery_date=${date}&suggest_next=true`))
  assert(closed.slots.length && closed.slots.every(slot => slot.shops.every(shop => shop.reason === 'shop_closed_date')))
  assert(closed.next_available?.delivery_date > date)
  checked(await request(accounts.SELLER, closure, 'PUT', { closed: false }))
  await page.locator('#checkout-date').fill(date)
  await page.getByRole('radio', { name: /Tiêu chuẩn/i }).check()
  await page.locator('.checkoutSlotGrid').getByRole('button', { name: /17:00-18:00/ }).click()
  await page.getByRole('button', { name: /Xác nhận đặt hàng/ }).waitFor()
  const policy = checked(await request(accounts.ADMIN, '/admin/crm/policies/drafts', 'POST', {
    policy_type: 'LOYALTY', policy_json: {earn_vnd: 10000, earn_points: 1, redeem_vnd: 100, expiry_days: 365, max_redeem_percent: 10},
  }), 200)
  const approvePoints = `/admin/crm/policies/${policy.id}/confirm-loyalty`
  assert.equal((await request(accounts.ADMIN, approvePoints, 'POST')).status, 403)
  checked(await confirmAdminRequest(accounts.ADMIN, approvePoints))
  const quote = checked(await request(page, `/delivery-quote?address_id=${providerAddress.id}&delivery_date=${date}&delivery_type=STANDARD`))
  assert(quote.eligible, JSON.stringify(quote))
  assert.equal(quote.distance_source, 'ROAD')
  assert.equal(Number(quote.shops[0].distance_km), 2)
  assert.equal(quote.shops[0].estimated_minutes, 13)
  assert.equal(quote.shops[0].fee, 9000)
  assert(Math.abs(Date.parse(quote.quote_expires_at) - Date.now() - 300000) < 15000)
  const body = { address_id: providerAddress.id, recipient_name: providerAddress.recipient_name, recipient_phone: providerAddress.recipient_phone,
    shipping_address: providerAddress.address, shipping_city: providerAddress.city, shipping_district: providerAddress.district,
    requested_delivery_date: date, requested_time_slot: '17:00-18:00', delivery_type: 'STANDARD', payment_method: 'COD',
    delivery_quote_token: quote.delivery_quote_token, expected_total: quote.total_amount }
  assert.equal((await request(page, '/orders/checkout', 'POST', body)).status, 400)
  const headers = { 'Idempotency-Key': randomUUID() }
  const order = checked(await request(page, '/orders/checkout', 'POST', body, headers), 201)
  assert.equal(order.payment.method, 'COD')
  const replay = checked(await request(page, '/orders/checkout', 'POST', body, headers))
  assert.equal(replay.id, order.id)
  const sellerOrders = checked(await request(accounts.SELLER, '/seller/orders'))
  const parcel = sellerOrders.find(row => row.order_id === order.id)
  assert(parcel)
  checked(await request(accounts.SELLER, `/seller/orders/${parcel.id}/status?status=PREPARING`, 'PATCH'))
  checked(await request(accounts.DRIVER, '/drivers/status', 'POST', { status: 'OFFLINE' }))
  checked(await request(accounts.SELLER, `/seller/orders/${parcel.id}/status?status=READY`, 'PATCH'))
  const job = checked(await request(accounts.ADMIN, '/admin/delivery-jobs'))[0]
  assert(job)
  assert.equal(job.delivery.sla_deadline_at.slice(0, 16), `${date}T11:00`)
  assert(['SEARCHING_DRIVER', 'CREATED'].includes(job.status), 'offline driver must not be auto-assigned')
  {
    execFileSync('docker', ['exec', apiContainer, 'python', '-c',
      'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["make_driver_available_for_manual_dispatch"]()'])
    // Admin dashboard and validation checks share the fixed-minute budget.
    // A 429 is rejected before dispatch. Retry once after the stated window.
    const afterAdminWindow = async operation => {
      const response = await operation()
      if (response.status() !== 429) return response
      const seconds = Number(await response.headerValue('retry-after'))
      assert(Number.isInteger(seconds) && seconds > 0 && seconds <= 60)
      await delay(seconds * 1000 + 250)
      return operation()
    }
    const dashboardJobs = await afterAdminWindow(async () => (await Promise.all([
      adminRouting.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/admin/delivery-jobs'),
      adminRouting.goto(origin + '/admin'),
    ]))[0])
    assert(dashboardJobs.ok(), `Delivery dashboard HTTP ${dashboardJobs.status()}`)
    const dashboardJob = (await dashboardJobs.json()).find(row => row.id === job.id)
    assert(['SEARCHING_DRIVER', 'CREATED'].includes(dashboardJob?.status), `Waiting dispatch changed to ${dashboardJob?.status}`)
    await adminRouting.getByRole('tab', { name: /Vận đơn & Tuyến giao/ }).click()
    const jobCard = adminRouting.getByRole('group', { name: `Cuốc giao ${job.id}` })
    await jobCard.getByRole('button', { name: 'Phân công tài xế', exact: true }).click()
    await jobCard.getByRole('combobox', { name: `Tài xế cho cuốc ${job.id}` }).selectOption('1')
    await checkWidths(adminRouting, 'Admin driver assignment')
    const assignment = await afterAdminWindow(async () => (await Promise.all([
      adminRouting.waitForResponse(response => new URL(response.url()).pathname === `/api/v1/admin/delivery-jobs/${job.id}/assign`),
      jobCard.getByRole('button', { name: 'Xác nhận phân công', exact: true }).click(),
    ]))[0])
    assert(assignment.ok(), `Dispatch HTTP ${assignment.status()} ${(await assignment.json()).detail || ''}`)
    await jobCard.getByText('Đã phân công tài xế', { exact: true }).waitFor()
  }
  const driver = accounts.DRIVER
  const jobPath = `/drivers/jobs/${job.id}`
  checked(await request(driver, `${jobPath}/accept`, 'POST'))
  const atShop = checked(await request(driver, `${jobPath}/arrived-shop`, 'POST'))
  const coords = { latitude: Number(atShop.delivery.latitude), longitude: Number(atShop.delivery.longitude) }
  for (let i = 0; i < 2; i++) checked(await evidence(driver, `${jobPath}/photos`, 'file', { phase: 'PICKUP' }), 201)
  checked(await evidence(driver, `${jobPath}/cod-advance`, 'evidence_file', { amount: atShop.cod.goods_amount }), 201)
  checked(await request(driver, `${jobPath}/picked-up`, 'POST'))
  const arrived = checked(await request(driver, `${jobPath}/arrived-customer`, 'POST'))
  assert.equal(arrived.delivery.photo_radius_meters, 150)
  const outside = { latitude: coords.latitude + 0.003, longitude: coords.longitude }
  assert.equal((await evidence(driver, `${jobPath}/photos`, 'file', { ...outside, phase: 'DELIVERY' })).status, 409)
  const codes = checked(await request(page, `/orders/${order.id}/delivery-otp`))
  const deliveryCode = codes.jobs.find(row => row.job_id === job.id).otp_code
  assert.match(deliveryCode, /^\d{6}$/)
  assert.equal((await request(driver, `${jobPath}/complete`, 'POST', { ...outside, otp: deliveryCode })).status, 409)
  let photo
  for (let i = 0; i < 2; i++) photo = checked(await evidence(driver, `${jobPath}/photos`, 'file', { ...coords, phase: 'DELIVERY' }), 201)
  assert.equal((await request(driver, `${jobPath}/complete`, 'POST', { ...coords, otp: deliveryCode === '000000' ? '111111' : '000000' })).status, 400)
  const done = checked(await request(driver, `${jobPath}/complete`, 'POST', { ...coords, otp: deliveryCode }))
  assert.equal(done.status, 'DELIVERED')
  const sellerMetrics = checked(await request(accounts.SELLER, '/seller/ai/insights')).metrics
  assert.equal(sellerMetrics.delivered_orders, 1)
  assert.equal(sellerMetrics.overdue_orders, 0)
  assert.equal(sellerMetrics.upcoming_orders, 0)
  assert.equal(Number(sellerMetrics.revenue), 0)
  assert.equal((await request(driver, `${jobPath}/complete`, 'POST', { ...coords, otp: deliveryCode })).status, 409)
  const cash = checked(await evidence(driver, `${jobPath}/cod-collection`, 'evidence_file', { amount: done.cod.total }), 201)
  const codReview = `/admin/cod-collection/reports/${cash.report_id}/review`
  const reviewTerms = { approved: true, reason: 'fixture reconciliation' }
  assert.equal((await request(accounts.ADMIN, codReview, 'POST', reviewTerms)).status, 403)
  checked(await confirmAdminRequest(accounts.ADMIN, codReview, reviewTerms))
  const driverWallet = checked(await request(driver, '/drivers/wallet'))
  assert.equal(driverWallet.minimum_vnd, 50000)
  assert.equal(Number(driverWallet.available), 0)
  assert.equal(checked(await request(accounts.SELLER, '/seller/finance')).withdrawal_min, 50000)
  assert.equal((await request(page, '/drivers/wallet')).status, 403)
  const fixtureBank = { bank_code: 'VCB', account_number: '000000004321', account_holder: 'Fixture Driver' }
  const driverBank = checked(await request(driver, '/drivers/wallet/bank-accounts', 'POST', fixtureBank), 201)
  assert.equal(driverBank.masked_number, '••••4321')
  assert.equal(driverBank.verified, false)
  const verification = `/admin/finance/drivers/bank-accounts/${driverBank.id}/verify`
  assert.equal((await request(accounts.SELLER, verification, 'POST', { ...fixtureBank, evidence_ref: 'test-driver-bank' })).status, 403)
  assert.equal(checked(await confirmAdminRequest(accounts.ADMIN, verification,
    { ...fixtureBank, evidence_ref: 'test-driver-bank' })).verified, true)
  assert.equal((await request(driver, '/drivers/wallet/withdrawals', 'POST',
    { amount: 50000, bank_account_id: driverBank.id }, { 'Idempotency-Key': randomUUID() })).status, 409)
  const handoff = checked(await request(driver, `${jobPath}/receipt/handoffs`, 'POST', {
    order_item_id: order.items[0].id, quantity: 1, photo_id: photo.id, handoff_at: new Date().toISOString(),
  }), 201)
  const receipt = checked(await request(page, `/orders/${order.id}/receipt`))
  const record = receipt.parcels.flatMap(parcel => parcel.items).flatMap(item => item.handoffs).find(item => item.id === handoff.id)
  checked(await request(page, `/orders/${order.id}/receipt/handoffs/${handoff.id}/confirm`, 'POST', { quantity: 1, handoff_at: record.handoff_at }))
  await page.goto(origin + `/orders/${order.id}`)
  const reviews = page.getByRole('region', { name: 'Đánh giá đơn hàng' })
  await reviews.getByRole('button', { name: 'Đánh giá', exact: true }).click()
  const reviewForm = reviews.getByRole('form', { name: 'Viết đánh giá' })
  await reviewForm.getByLabel('Nhận xét').fill('Fixture only')
  await reviewForm.getByRole('button', { name: 'Gửi đánh giá' }).click()
  await reviews.getByText('Đã đánh giá', { exact: true }).waitFor()
  await page.reload()
  await reviews.getByText('Đã đánh giá', { exact: true }).waitFor()
  const today = new Date(Date.now() + 7 * 3600000).toISOString().slice(0, 10)
  const tomorrow = new Date(Date.now() + 86400000 + 7 * 3600000).toISOString().slice(0, 10)
  const misPath = `/admin/mis/overview?start=${today}&end=${tomorrow}`
  let misResponse = await request(accounts.ADMIN, misPath)
  if (misResponse.status === 429) {
    const retry = Number(misResponse.retryAfter)
    assert(retry > 0 && retry <= 60)
    await delay(retry * 1000 + 250)
    misResponse = await request(accounts.ADMIN, misPath)
  }
  const mis = checked(misResponse)
  assert.equal(mis.data_mode, 'TEST')
  assert.equal(mis.metrics.orders, 1)
  assert.equal(Number(mis.metrics.placed_order_value_vnd), Number(order.total_amount))
  assert.equal(Number(mis.metrics.gross_external_collections_vnd), Number(order.total_amount))
  assert.equal(Number(mis.metrics.reconciled_cod_cash_vnd), Number(order.total_amount))
  assert.equal(mis.metrics.reviews_submitted, 1)
  assert.equal(mis.orders_by_source.length, 1)
  assert.equal(mis.orders_by_source[0].source, 'TEST')
  assert.equal(mis.orders_by_source[0].orders, 1)
  assert.equal(Number(mis.orders_by_source[0].gross_external_collections_vnd), Number(order.total_amount))
  const admin = accounts.ADMIN
  await admin.setViewportSize({ width: 360, height: 900 })
  await navigateAdminWorkspace(admin, /Báo cáo & Phân tích/)
  await admin.locator('#commercial-mis-title').waitFor()
  const financeMIS = admin.getByRole('region', { name: 'MIS tài chính Admin' })
  const filter = admin.locator('.financeMISFilters')
  await filter.locator('input[type=date]').nth(0).fill(today)
  await filter.locator('input[type=date]').nth(1).fill(tomorrow)
  const [financeResponse] = await Promise.all([
    admin.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/admin/mis/finance'),
    filter.getByRole('button', { name: 'Cập nhật báo cáo' }).click(),
  ])
  assert.equal(financeResponse.status(), 200)
  const finance = await financeResponse.json()
  assert.equal(finance.data_mode, 'TEST')
  assert.equal(finance.summary.orders, 1)
  assert.equal(Number(finance.summary.gmv_vnd), Number(order.seller_orders[0].subtotal))
  assert.equal(finance.rows.length, 1)
  assert.equal(finance.rows[0].order_code, order.order_code)
  assert.equal(finance.rows[0].shop_name, 'Fixture Flower Shop')
  await financeMIS.getByText(order.order_code, { exact: true }).waitFor()
  await checkWidths(admin, 'Admin MIS report')
  await navigateAdminWorkspace(admin, /Toàn bộ Đơn hàng/)
  await financeMIS.waitFor({ state: 'hidden' })
  await navigateAdminWorkspace(admin, /Báo cáo & Phân tích/)
  await financeMIS.getByText(order.order_code, { exact: true }).waitFor()
  const csv = await accounts.ADMIN.evaluate(async ({ today, tomorrow }) => {
    const query = new URLSearchParams({ start: today, end: tomorrow, format: 'csv' })
    const response = await fetch(`/api/v1/admin/mis/overview?${query}`)
    if (!response.ok) throw new Error('Admin CSV request failed')
    return response.text()
  }, { today, tomorrow })
  assert(csv.includes(`${today},${tomorrow},TEST,orders,1`))
  const incidentPath = `/delivery-incidents/${parcel.id}`
  assert.equal((await request(page, '/delivery-incidents')).status, 403)
  assert.equal((await request(driver, incidentPath)).status, 403)
  assert.equal((await request(accounts.SELLER, `/seller/orders/${parcel.id}/delivery/cancel`, 'POST')).status, 403)
  const raised = checked(await request(accounts.SELLER, incidentPath + '/request', 'POST',
    { kind: 'REPORT', reason: 'Fixture: đề nghị kiểm tra chứng từ' }))
  const items = checked(await request(admin, '/delivery-incidents'))
  assert(items.some(row => row.parcel_id === parcel.id && row.flags.includes('PENDING')))
  await navigateAdminWorkspace(admin, /Yêu cầu đơn hàng/)
  const incident = admin.getByRole('region', { name: 'Yêu cầu đơn hàng' }).getByRole('article', { name: 'Xử lý sự cố giao hàng' })
  await incident.getByText('Fixture: đề nghị kiểm tra chứng từ', { exact: false }).waitFor()
  const action = incident.locator('details').filter({ has: admin.locator('summary', { hasText: 'Yêu cầu bổ sung chứng từ' }) })
  await action.locator('summary').click()
  await action.getByLabel('Lý do').fill('Fixture: bổ sung mã biên nhận')
  await action.getByRole('button', { name: 'Yêu cầu bổ sung chứng từ' }).click()
  const confirmation = admin.getByRole('dialog', { name: 'Xác nhận nghiệp vụ tài chính' })
  await confirmation.getByLabel('Mật khẩu Admin').fill('incorrect-fixture-password')
  await confirmation.getByRole('button', { name: 'Xác nhận thao tác' }).click()
  await confirmation.getByRole('alert').getByText('Mật khẩu xác thực chưa đúng').waitFor()
  await confirmation.getByLabel('Mật khẩu Admin').fill(passwords.ADMIN)
  await confirmation.getByRole('button', { name: 'Xác nhận thao tác' }).click()
  await confirmation.waitFor({ state: 'hidden' })
  await incident.getByText('Báo sự cố · Cần bổ sung chứng từ').waitFor()
  const supplemented = checked(await request(accounts.SELLER, incidentPath + '/request', 'POST',
    { kind: 'REPORT', reason: 'Fixture: mã biên nhận đã bổ sung', supplement_of: raised.id }))
  assert.notEqual(supplemented.id, raised.id)
  await navigateAdminWorkspace(admin, /Toàn bộ Đơn hàng/)
  await incident.waitFor({ state: 'hidden' })
  await navigateAdminWorkspace(admin, /Yêu cầu đơn hàng/)
  await incident.getByText('Fixture: mã biên nhận đã bổ sung', { exact: false }).waitFor()
  console.log('PASS incident queue: four roles, Single Admin re-auth UI, evidence request and Seller supplement')

  console.log('PASS browser HTTP: catalog, cart, VIETMAP fixture quote, COD replay, Seller, Driver, photos, OTP, receipt, review and MIS')

  const voucherCode = 'TEST-EXPRESS-WHOLE'
  const expressVoucherPayload = {
    code: voucherCode, name: 'TEST Express', scope: 'SHOP', shop_id: product.shop_id,
    variant_ids: [product.variants[0].id], discount_type: 'FIXED', discount_value: '1000',
    funded_by: 'SELLER', budget_vnd: 1000, usage_limit: 1,
  }
  checked(await request(accounts.SELLER, '/vouchers', 'POST', {
    ...expressVoucherPayload, discount_value: '1000.75',
  }), 422)
  const expressVoucher = checked(await request(accounts.SELLER, '/vouchers', 'POST', expressVoucherPayload), 201)
  checked(await request(page, '/cart/items', 'POST', { product_id: product.id, variant_id: product.variants[0].id, quantity: 1 }))
  const expressParams = new URLSearchParams({
    address_id: providerAddress.id, delivery_date: date, delivery_type: 'EXPRESS', voucher_code: voucherCode,
  })
  const beforePoints = checked(await request(page, '/customer/crm/loyalty')).balance_points
  assert.equal(beforePoints, Math.floor(Number(parcel.subtotal) / 10000))
  assert(beforePoints >= 2)
  expressParams.set('loyalty_points', '2')
  const staleQuote = checked(await request(page, '/delivery-quote?' + expressParams))
  const draftURL = `/admin/vouchers/${expressVoucher.id}/funding-drafts`
  // Give this UI workflow a full fixed-minute Admin budget after the dashboard tour.
  await delay(60_000 - Date.now() % 60_000 + 250)
  await admin.goto(origin + '/admin?tab=crm')
  const fundingPanel = admin.locator('details').filter({has: admin.locator('summary', {hasText:'Chính sách tài trợ voucher'})})
  await fundingPanel.locator('summary').click()
  await fundingPanel.getByLabel('Voucher có ngân sách').selectOption(String(expressVoucher.id))
  await fundingPanel.getByLabel('Nguồn tài trợ').selectOption('CO_FUNDED')
  await fundingPanel.getByLabel('Tỷ lệ nền tảng').fill('45')
  await fundingPanel.getByLabel('Cơ sở tính hoa hồng').selectOption('SELLER_GOODS_BEFORE_COMMISSION')
  await fundingPanel.getByLabel('Khi hoàn hàng').selectOption('PRORATE_VERIFIED_LINES')
  const submitProposal = async () => (await Promise.all([
    admin.waitForResponse(r => r.url().endsWith(draftURL) && r.request().method() === 'POST'),
    fundingPanel.getByRole('button', {name:'Lưu đề xuất tài trợ'}).click(),
  ]))[0]
  let proposal = await submitProposal()
  if (proposal.status() === 429) {
    const seconds = Number(await proposal.headerValue('retry-after'))
    assert(Number.isInteger(seconds) && seconds > 0 && seconds <= 60)
    await delay(seconds * 1000 + 250)
    proposal = await submitProposal()
  }
  const funding = checked({status:proposal.status(), data:await proposal.json()}, 201)
  await checkWidths(admin, 'Chính sách tài trợ voucher')
  await fundingPanel.getByRole('button', {name:'Duyệt tài trợ trên TEST'}).click()
  await confirmation.getByText(/Nền tảng 45%/).waitFor()
  await confirmation.getByRole('button', {name:'Hủy'}).click()
  assert.equal(checked(await request(admin,draftURL)).drafts[0].status, 'DRAFT')
  checked(await confirmAdminRequest(accounts.ADMIN, `${draftURL}/${funding.id}/approve`))
  const checkoutExpress = q => ({ ...body, delivery_type: 'EXPRESS', loyalty_points: 2,
    voucher_code: voucherCode, delivery_quote_token: q.delivery_quote_token, expected_total: q.total_amount })
  assert.equal((await request(page, '/orders/checkout', 'POST', checkoutExpress(staleQuote), { 'Idempotency-Key': randomUUID() })).status, 409)
  const expressQuote = checked(await request(page, '/delivery-quote?' + expressParams))
  assert(expressQuote.eligible, JSON.stringify(expressQuote))
  assert.equal(Number(expressQuote.voucher_discount_vnd), 1000)
  assert.equal(Number(expressQuote.loyalty_discount_vnd), 200)
  assert.equal(Number(expressQuote.discount_amount), 1200)
  await page.goto(origin + '/checkout')
  await page.getByLabel('Sổ địa chỉ đã lưu').selectOption(String(providerAddress.id))
  await page.getByLabel('Ngày giao hàng').fill(date)
  await page.locator('.checkoutSlotGrid').getByRole('button', { name: /17:00-18:00/ }).click()
  const pointsInput = page.getByLabel('Điểm thưởng muốn đổi', { exact: true })
  await pointsInput.waitFor()
  await pointsInput.fill('-1')
  assert.equal(await pointsInput.inputValue(), '')
  await pointsInput.fill(String(beforePoints + 1))
  await page.getByText(/Đơn này chỉ được đổi tối đa/).waitFor()
  const submitOrder = page.getByRole('button', { name: /Xác nhận đặt hàng/ })
  assert(await submitOrder.isDisabled())
  await pointsInput.fill('2')
  await page.getByLabel('Mã ưu đãi').fill(voucherCode)
  await page.getByText(`Giảm giá voucher (${voucherCode})`).waitFor()
  await page.getByText('Giảm từ điểm thưởng', { exact: false }).waitFor()
  await checkWidths(page, 'Checkout loyalty and voucher')
  const [checkoutResponse] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/orders/checkout' && r.request().method() === 'POST'),
    submitOrder.click(),
  ])
  const submitted = checkoutResponse.request().postDataJSON()
  assert.equal(submitted.loyalty_points, 2)
  assert.equal(submitted.voucher_code, voucherCode)
  assert.equal(Number(submitted.expected_total), Number(expressQuote.total_amount))
  const expressOrder = checked({ status: checkoutResponse.status(), data: await checkoutResponse.json() }, 201)
  const checkoutKey = await checkoutResponse.request().headerValue('idempotency-key')
  assert(checkoutKey)
  const recovered = checked(await request(page, '/orders/checkout/recovery', 'GET', undefined, { 'Idempotency-Key': checkoutKey }))
  assert.deepEqual(recovered, { order_id: expressOrder.id, payment_method: 'COD' })
  await page.waitForURL(origin + '/orders/' + expressOrder.id)
  assert.equal(Number(expressOrder.payment.amount), Number(expressQuote.total_amount))
  const expressParcel = expressOrder.seller_orders[0]
  assert.equal(Number(expressParcel.seller_payout) + Number(expressParcel.commission_amount), Number(expressParcel.subtotal) + 650)
  assert.equal(checked(await request(page, '/customer/crm/loyalty')).held_points, 2)
  const expressDelivery = expressParcel.delivery
  const allJobs = checked(await readWithRateLimitRetry(admin, '/admin/delivery-jobs'))
  const expressJob = allJobs.find(row => row.delivery_id === expressDelivery.id)
  assert(expressJob?.delivery.sla_started_at && expressJob.delivery.sla_deadline_at)
  assert.equal(Date.parse(expressJob.delivery.sla_deadline_at) - Date.parse(expressJob.delivery.sla_started_at), 120 * 60 * 1000)
  assert.equal(checked(await request(page, `/orders/${expressOrder.id}/cancel`, 'POST')).status, 'CANCELLED')
  const released = checked(await request(accounts.SELLER, '/vouchers')).find(row => row.id === expressVoucher.id)
  assert.equal(released.used_count, 0)
  const afterPoints = checked(await request(page, '/customer/crm/loyalty'))
  assert.equal(afterPoints.held_points, 0)
  assert.equal(afterPoints.balance_points, beforePoints)
  console.log('PASS approved co-funded voucher, stale quote, stacking with earned points, COD hold and cancellation')
  console.log('PASS browser HTTP: commercial Express starts a 120-minute SLA at order confirmation')

  // Commercial release keeps wallet funding closed. The positive funding flow,
  // signed replay and policy limits run against the isolated W06 Browser fixture.
  await openScreen(page, '/wallet', '.walletPage h1', 360)
  await page.getByText('Nạp qua payOS chưa mở cho tài khoản này.').waitFor()
  assert.equal(await page.getByRole('button', { name: 'Nạp tiền', exact: true }).count(), 0)
  const balanceBefore = checked(await request(page, '/wallet/me')).balance
  const sellerBefore = checked(await request(accounts.SELLER, '/seller/finance'))
  for (const owner of [page, accounts.SELLER]) {
    const before = checked(await request(owner, '/wallet/fundings'))
    assert.equal(before.available, false)
    assert.equal(before.minimum_vnd, null)
    assert.equal(before.maximum_vnd, null)
    const refused = await request(owner, '/wallet/fundings', 'POST',
      { amount: 10000, idempotency_key: randomUUID() })
    assert.equal(refused.status, 503)
    assert.deepEqual(checked(await request(owner, '/wallet/fundings')).fundings, before.fundings)
  }
  assert.equal((await request(driver, '/wallet/fundings')).status, 403)
  assert.equal(checked(await request(page, '/wallet/me')).balance, balanceBefore)
  const sellerAfter = checked(await request(accounts.SELLER, '/seller/finance'))
  assert.equal(sellerAfter.available, sellerBefore.available)
  assert.equal(sellerAfter.funded, sellerBefore.funded)
  console.log('PASS Commercial wallet funding is disabled in the UI and API without changing balances')

  await checkAssistantAndVideo(page, product)

  for (const entry of [
    { role: 'SELLER', phone: '0901000001', business_name: 'Synthetic Shop', shop_address: 'Fixture only' },
    { role: 'DRIVER', phone: '0901000002', vehicle_type: 'MOTORBIKE', vehicle_number: 'FIXTURE', service_area: 'Fixture only' },
  ]) {
    const applicant = await browser.newPage({ ignoreHTTPSErrors: true })
    await applicant.goto(origin + '/register')
    const email = `pending-${entry.role.toLowerCase()}@example.org`
    checked(await request(applicant, '/auth/register', 'POST', { ...forSignup, ...entry, email }), 202)
    const code = execFileSync('docker', ['exec', apiContainer, 'cat', '/tmp/fixture-commercial-otp'], { encoding: 'utf8' }).trim()
    checked(await request(applicant, '/auth/verify-email', 'POST', { email, code, password: forSignup.password }))
    await browserLogin(applicant, email, forSignup.password, entry.role)
    const endpoint = entry.role === 'SELLER' ? '/seller/products' : '/drivers/jobs'
    assert.equal((await request(applicant, endpoint)).status, 403)
    const me = checked(await request(applicant, '/auth/me'))
    const approve = () => request(accounts.ADMIN, `/admin/onboarding/${me.id}/decision`, 'POST',
      { status: 'APPROVED', expected_status: 'PENDING' })
    let decision = await approve()
    if (decision.status === 429) {
      // The dashboard checks share the Admin account's fixed-minute budget.
      const seconds = Number(decision.retryAfter)
      assert(Number.isInteger(seconds) && seconds >= 1 && seconds <= 60)
      await delay(seconds * 1000 + 250)
      decision = await approve()
    }
    checked(decision)
    checked(await request(applicant, endpoint))
    await applicant.close()
  }

  const outsider = await browser.newPage({ ignoreHTTPSErrors: true })
  await outsider.goto(origin + '/register')
  const outsiderData = { ...forSignup, email: 'outside-checkout@example.org' }
  const initial = checked(await request(outsider, '/auth/register', 'POST', outsiderData), 202)
  const outsiderOtp = execFileSync('docker', ['exec', apiContainer, 'cat', '/tmp/fixture-commercial-otp'], { encoding: 'utf8' }).trim()
  checked(await request(outsider, '/auth/verify-email', 'POST', { email: outsiderData.email, code: outsiderOtp, password: outsiderData.password }))
  await browserLogin(outsider, outsiderData.email, outsiderData.password, 'CUSTOMER')
  const blocked = await request(outsider, '/orders/checkout', 'POST', body, { 'Idempotency-Key': randomUUID() })
  assert.equal(blocked.status, 503)
  assert.equal(blocked.data.detail, 'COMMERCIAL_CHECKOUT_UNAVAILABLE')
  // The fixture may cross a 15-minute rate window during sign-in. Require
  // throttling within a new window too, and check every accepted duplicate.
  let limitedByEmail = false
  for (let i = 0; i < 4; i++) {
    const response = await request(outsider, '/auth/register', 'POST', outsiderData)
    if (response.status === 429) {
      limitedByEmail = true
      break
    }
    assert.deepEqual(checked(response, 202), initial)
  }
  assert(limitedByEmail, 'repeated registration must hit the per-email limit within a rate window')
  assert.equal(execFileSync('docker', ['exec', apiContainer, 'cat', '/tmp/fixture-commercial-otp'], { encoding: 'utf8' }).trim(), outsiderOtp)
  let limitedByIP = false
  for (let i = 0; i < 11; i++) {
    const response = await request(outsider, '/auth/register', 'POST', { ...outsiderData, role: 'ADMIN' })
    if (response.status === 429) { limitedByIP = true; break }
    assert.equal(response.status, 422)
  }
  assert(limitedByIP)
  await outsider.close()
  console.log('PASS public email for three roles, duplicate response with no extra email, PostgreSQL IP/email limits and non-pilot checkout denial')

  async function oauthCallback(browserPage, input, email, subject) {
    const oauth = checked(await request(browserPage, '/auth/social/google/start', 'POST', input))
    const details = new URL(oauth.authorization_url).searchParams
    assert.equal(details.get('code_challenge_method'), 'S256')
    assert.equal(details.get('redirect_uri'), `${origin}/api/v1/auth/social/google/callback`)
    const code = Buffer.from(JSON.stringify({ email, subject, test: 'role', nonce: details.get('nonce'),
      challenge: details.get('code_challenge') })).toString('base64url')
    const callback = new URL(details.get('redirect_uri'))
    callback.search = new URLSearchParams({ code, state: details.get('state') })
    return callback
  }
  const google = await browser.newPage({ ignoreHTTPSErrors: true })
  await google.goto(origin + '/register')
  const registration = { action: 'register', accept_terms: true, terms_version: options.data.terms_version,
    terms_document_version: options.data.terms_version, role: 'ADMIN' }
  const callback = await oauthCallback(google, registration, 'fixture-google@gmail.com', 'commercial-fixture-1')
  await google.goto(callback.href)
  assert.equal(checked(await request(google, '/auth/me')).role, 'CUSTOMER')
  await google.goto(callback.href)
  assert.equal(new URL(google.url()).searchParams.get('social'), 'invalid')

  const duplicate = await browser.newPage({ ignoreHTTPSErrors: true })
  await duplicate.goto(origin + '/register')
  const collision = await oauthCallback(duplicate, registration, 'fixture-google@gmail.com', 'commercial-fixture-duplicate')
  await duplicate.goto(collision.href)
  assert.equal(new URL(duplicate.url()).searchParams.get('social'), 'link_required')
  assert.equal((await request(duplicate, '/auth/me')).status, 401)
  await duplicate.close()

  const existing = checked(await request(page, '/auth/me'))
  const googleEmail = 'fixture-linked-customer@gmail.com'
  const googleSubject = 'commercial-fixture-linked'
  const link = await oauthCallback(page, { action: 'link', password: forSignup.password }, googleEmail, googleSubject)
  await page.goto(link.href)
  assert.equal(new URL(page.url()).searchParams.get('social'), 'linked')
  assert.equal((await request(page, '/auth/logout', 'POST')).status, 204)
  await page.goto(origin + '/login')
  const repeatLogin = await oauthCallback(page, { action: 'login' }, googleEmail, googleSubject)
  await page.goto(repeatLogin.href)
  assert.equal(checked(await request(page, '/auth/me')).id, existing.id)
  console.log('PASS Seller/Driver approval and signed Google fixture: exact callback, Customer only, collision and replay rejected, link retains account ID')

  const replacementNotice = 'Tài khoản của bạn vừa được đăng nhập trên thiết bị khác. Vui lòng đăng nhập lại.'
  const cookieName = '__Host-ai_flower_session'
  const secondBrowser = await chromium.launch({
    executablePath: process.env.SECOND_BROWSER_EXECUTABLE || executablePath,
    args: ['--no-proxy-server', '--host-resolver-rules=MAP pilot.flower.test 127.0.0.1:' + port],
  })
  try {
    // Both tabs share the same cookie. Keep them open through a remote OAuth sign-in.
    await page.goto(origin + '/profile')
    const sibling = await page.context().newPage()
    await sibling.goto(origin + '/profile')
    checked(await request(page, '/cart/items', 'POST', { product_id: product.id, variant_id: product.variants[0].id, quantity: 1 }))
    const savedCart = checked(await request(page, '/cart'))
    assert(savedCart.items.length > 0, 'fixture must retain a nonempty cart')
    const oldMarker = await sibling.evaluate(() => fetch('/api/v1/auth/me').then(result => result.headers.get('X-AI-Flower-Session')))
    assert.match(oldMarker, /^[0-9a-f]{32}$/)
    const oldAccount = checked(await request(sibling, '/auth/me'))
    assert.equal(oldAccount.id, existing.id)

    const wsClient = await page.context().newPage()
    await wsClient.goto(origin + '/frontend-health')
    await wsClient.evaluate(orderId => new Promise((resolve, reject) => {
      const socket = new WebSocket('wss://' + location.host + '/api/v1/orders/' + orderId + '/delivery/stream', 'flowerai')
      window.closedSessionSocket = new Promise(done => socket.addEventListener('close', event => done(event.code), { once: true }))
      socket.onopen = resolve
      socket.onerror = reject
    }), order.id)

    const customerRemote = await secondBrowser.newPage({ ignoreHTTPSErrors: true })
    await customerRemote.goto(origin + '/login')
    await customerRemote.goto((await oauthCallback(customerRemote, { action: 'login' }, googleEmail, googleSubject)).href)
    assert.equal(checked(await request(customerRemote, '/auth/me')).id, existing.id)
    const staleTab = await request(customerRemote, '/auth/logout', 'POST', undefined, { 'X-AI-Flower-Session': oldMarker })
    assert.equal(staleTab.status, 401)
    assert.equal(staleTab.data.detail, 'SESSION_CHANGED')
    // This static tab shares the revoked cookie and stays loaded while the app redirects.
    const oldCheckout = await request(wsClient, '/orders/checkout', 'POST', body, { 'Idempotency-Key': randomUUID() })
    assert.equal(oldCheckout.status, 401)
    assert.equal(oldCheckout.data.detail, 'SESSION_REPLACED')
    assert.equal((await request(wsClient, '/orders/' + order.id + '/payments/payos', 'POST')).status, 401)
    assert.equal((await request(wsClient, '/auth/logout', 'POST')).status, 401)
    for (const tab of [page, sibling]) await tab.getByText(replacementNotice, { exact: true }).waitFor({ timeout: 16000 })
    assert.equal(await wsClient.evaluate(() => window.closedSessionSocket), 4409)
    assert.deepEqual(checked(await request(customerRemote, '/cart')).items, savedCart.items)
    assert.equal(checked(await request(customerRemote, '/orders/' + order.id)).id, order.id)
    await wsClient.close()
    await sibling.close()

    // Password sign-in also revokes a session issued by Google.
    await browserLogin(page, forSignup.email, forSignup.password, 'CUSTOMER')
    assert.equal(checked(await request(page, '/auth/me')).id, existing.id)
    // The stale browser detects replacement asynchronously. Let it reach its
    // login screen before sending the next request from that page.
    await customerRemote.getByText(replacementNotice, { exact: true }).waitFor({ timeout: 16000 })
    assert.equal((await request(customerRemote, '/auth/me')).status, 401)
    const failed = await request(customerRemote, '/auth/login', 'POST',
      { username: forSignup.email, password: 'incorrect-fixture-password' })
    assert.equal(failed.status, 401)
    assert.equal(checked(await request(page, '/auth/me')).id, existing.id)
    await customerRemote.close()

    for (const [role, endpoint, payload] of [
      ['SELLER', '/seller/finance/withdrawals', { amount: 50000, bank_account_id: 1 }],
      ['DRIVER', '/drivers/wallet/withdrawals', { amount: 50000, bank_account_id: 1 }],
      ['ADMIN', '/admin/delivery-jobs/' + job.id + '/assign', { driver_id: 1 }],
    ]) {
      const old = accounts[role]
      await old.goto(origin + '/' + role.toLowerCase())
      const revoked = await old.context().newPage()
      await revoked.goto(origin + '/frontend-health')
      const remote = await secondBrowser.newPage({ ignoreHTTPSErrors: true })
      await browserLogin(remote, role.toLowerCase() + '@example.org', passwords[role], role)
      const denied = await request(revoked, endpoint, 'POST', payload, { 'Idempotency-Key': randomUUID() })
      assert.equal(denied.status, 401)
      assert.equal(denied.data.detail, 'SESSION_REPLACED')
      await old.getByText(replacementNotice, { exact: true }).waitFor({ timeout: 16000 })
      assert.equal((await request(revoked, '/auth/logout', 'POST')).status, 401)
      assert.equal(checked(await request(remote, '/auth/me')).role, role)
      await revoked.close()
      await remote.close()
    }

    // Concurrent commits must leave one and only one usable cookie.
    const first = await secondBrowser.newPage({ ignoreHTTPSErrors: true })
    const second = await browser.newPage({ ignoreHTTPSErrors: true })
    for (const tab of [first, second]) await tab.goto(origin + '/login')
    const credentials = { username: 'customer@example.org', password: passwords.CUSTOMER }
    const raced = await Promise.all([first, second].map(tab => request(tab, '/auth/login', 'POST', credentials)))
    assert(raced.every(row => row.status === 204))
    const raceCookies = await Promise.all([first, second].map(async tab =>
      (await tab.context().cookies(origin)).find(cookie => cookie.name === cookieName)))
    assert(raceCookies.every(Boolean) && raceCookies[0].value !== raceCookies[1].value)
    assert.deepEqual((await Promise.all([first, second].map(tab => request(tab, '/auth/me'))))
      .map(row => row.status).sort(), [200, 401])
    await first.close()
    await second.close()
    console.log('PASS single active session: four roles, two browsers, shared tabs, idle redirect, Google and password replacement, WebSocket, cart, stale logout and concurrent sign-ins')
  } finally {
    await secondBrowser.close()
  }
} finally {
  await browser.close()
}
