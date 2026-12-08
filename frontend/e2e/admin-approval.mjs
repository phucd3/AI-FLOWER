import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { readFile, mkdir } from 'node:fs/promises'
import { extname, join, resolve, sep } from 'node:path'
import { chromium } from 'playwright'

const [build, baseline, output] = process.argv.slice(2)
if (!build || !baseline || !output) throw new Error('Usage: node admin-approval.mjs <build> <baseline> <screenshots>')
const commercialBuild = !process.argv.includes('--academic')
await mkdir(output, { recursive: true })
const servers = []

async function serve(directory) {
  const root = resolve(directory)
  const mime = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml' }
  const server = createServer(async (req, res) => {
    const pathname = new URL(req.url, 'http://localhost').pathname
    const file = extname(pathname) ? resolve(root, '.' + pathname) : join(root, 'index.html')
    if (!file.startsWith(root + sep)) { res.writeHead(403).end(); return }
    try {
      const content = await readFile(file)
      res.writeHead(200, { 'content-type': mime[extname(file)] ?? 'application/octet-stream' }).end(content)
    } catch { if (!res.headersSent) res.writeHead(404); res.end() }
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  servers.push(server)
  return `http://127.0.0.1:${server.address().port}`
}

const stamp = '2026-11-29T02:15:00'
const make = (id, name, role, status = 'PENDING') => ({
  id, name, role, status, reason: null, verified_at: stamp, email: `record-${id}@example.test`, decisions: [],
  details: {
    phone: '0000000000',
    ...(role === 'SELLER' ? { business_name: 'Cửa hàng TEST', shop_address: 'Địa chỉ TEST' }
      : { vehicle_type: 'Xe máy TEST', vehicle_number: 'TEST-000', service_area: 'Khu vực TEST' }),
  },
})
const fixtures = () => [
  make(1, 'Lan TEST', 'SELLER'), make(2, 'Minh TEST', 'DRIVER'), make(3, 'Hương TEST', 'SELLER'),
  make(4, 'Đạt TEST', 'DRIVER'), make(5, 'Mai TEST', 'SELLER', 'APPROVED'), make(6, 'Quân TEST', 'DRIVER', 'LOCKED'),
  ...Array.from({ length: 19 }, (_, i) => make(i + 7, `Hồ sơ TEST ${i + 7}`, 'SELLER', 'APPROVED')),
  make(26, 'Trang hai TEST', 'DRIVER'),
]
const summary = ({ email, details, decisions, ...row }) => row
const browser = await chromium.launch({ executablePath: process.env.COMMERCIAL_TEST_BROWSER || 'C:/Program Files/Google/Chrome/Application/chrome.exe' })

async function fixturePage(settings = {}) {
  const state = {
    rows: fixtures(), role: 'ADMIN', enabled: true, requests: [], writes: [], categories: [], ...settings,
  }
  const page = await browser.newPage({ viewport: { width: 1440, height: 950 } })
  page.setDefaultTimeout(10000)
  page.on('pageerror', error => console.error(error.message))
  page.on('console', message => { if (message.type() === 'error' && !message.text().startsWith('Failed to load resource')) console.error(message.text()) })
  await page.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.hostname !== '127.0.0.1') return route.abort()
    if (!url.pathname.startsWith('/api/v1/')) return route.continue()
    const path = url.pathname.slice(7)
    state.requests.push(path)
    const reply = (json, status = 200) => route.fulfill({ json, status })
    if (path === '/auth/me') return reply({
      id: 99, role: state.role, full_name: 'Tài khoản TEST', email: 'role@example.test',
      approval_required: Boolean(state.applicant),
    })
    if (path === '/auth/social/registration') return reply({ email_public: state.enabled })
    if (path === '/auth/social/links') return reply({ providers: [], linked: [] })
    if (path === '/auth/onboarding') return reply(state.applicant ?? { status: 'APPROVED' })
    if (path.startsWith('/admin/onboarding') && (state.role !== 'ADMIN' || (!state.enabled && !commercialBuild))) {
      return reply({ detail: 'Không có quyền.' }, state.role === 'ADMIN' ? 404 : 403)
    }
    if (path === '/admin/onboarding') {
      if (state.delayList) {
        const wait = state.delayList
        state.delayList = null
        await wait
      }
      if (state.failList) { state.failList = false; return reply({ detail: 'Danh sách tạm thời không tải được.' }, 503) }
      return reply(state.rows.filter(row => row.id > Number(url.searchParams.get('after'))).slice(0, 25).map(summary))
    }
    const selection = path.match(/^\/admin\/onboarding\/(\d+)(\/decision)?$/)
    if (selection) {
      const row = state.rows.find(entry => entry.id === Number(selection[1]))
      if (!row) return reply({ detail: 'Không tìm thấy hồ sơ.' }, 404)
      if (!selection[2]) {
        if (state.failDetail === row.id) { state.failDetail = null; return reply({ detail: 'Chi tiết tạm thời không tải được.' }, 503) }
        return reply(row)
      }
      assert.equal(route.request().method(), 'POST')
      const payload = route.request().postDataJSON()
      state.writes.push({ id: row.id, ...payload })
      if (state.failSave === row.id) { state.failSave = null; return reply({ detail: 'Không thể lưu lúc này.' }, 503) }
      if (state.conflict === row.id) {
        state.conflict = null
        row.status = 'APPROVED'
        return reply({ detail: 'Trạng thái hồ sơ đã thay đổi.' }, 409)
      }
      if (state.delaySave) {
        const wait = state.delaySave
        state.delaySave = null
        await wait
      }
      if (row.status !== payload.expected_status) return reply({ detail: 'Trạng thái hồ sơ đã thay đổi.' }, 409)
      if (payload.status !== 'APPROVED' && !payload.reason.trim()) return reply({ detail: 'Vui lòng nhập lý do.' }, 422)
      row.status = payload.status
      row.reason = payload.reason
      row.decisions.unshift({ id: state.writes.length, admin_id: 99, status: payload.status, reason: payload.reason, created_at: stamp })
      return reply(summary(row))
    }
    if (path === '/admin/summary') return reply({
      gmv: 0, delivered_orders: 0, total_orders: 0, active_sellers: 0, total_sellers: 0, top_products: [],
    })
    if (path.startsWith('/admin/catalog/categories')) {
      if (state.role !== 'ADMIN') return reply({ detail: 'Không có quyền.' }, 403)
      const method = route.request().method()
      if (method === 'GET') return reply(state.categories)
      const data = route.request().postDataJSON()
      if (method === 'POST') {
        if (state.categories.some(row => row.name === data.name)) return reply({ detail: 'Tên danh mục đã được sử dụng.' }, 409)
        const category = { id: state.categories.length + 1, ...data }
        state.categories.push(category)
        return reply(category, 201)
      }
      const category = state.categories.find(row => row.id === Number(path.split('/').at(-1)))
      Object.assign(category, data)
      return reply(category)
    }
    if (path === '/seller/shop') return reply({ id: 1, name: 'Cửa hàng TEST', status: 'ACTIVE' })
    if (path === '/seller/categories') return reply(state.categories)
    if (path === '/seller/finance') return reply({ reconciliation_difference: 0 })
    if (path === '/seller/finance/history') return reply({ ledger: [], refunds: [], settlements: [] })
    if (path === '/drivers/me') {
      if (state.failDriver) { state.failDriver = false; return reply({ detail: 'Hồ sơ tài xế tạm thời chưa tải được.' }, 503) }
      return reply({ full_name: 'Tài xế TEST', status: 'OFFLINE' })
    }
    if (path === '/drivers/earnings') return reply({ total_earnings: 0, entries: [] })
    return reply([])
  })
  return { page, state }
}

const chooseTab = page => page.getByRole('tab', { name: 'Duyệt hồ sơ', exact: true }).click()
const detailName = (page, name) => page.getByRole('region', { name: 'Chi tiết hồ sơ' }).getByRole('heading', { name, exact: true })
const queueItem = (page, name) => page.locator('.approval-queue').getByRole('button', { name: new RegExp(name) })
const save = page => page.getByRole('button', { name: 'Lưu quyết định' })
const dialog = page => page.getByRole('dialog', { name: 'Xác nhận quyết định' })
const reason = page => page.getByRole('textbox', { name: /^Lý do/ })
const pick = (page, name) => page.getByRole('radio', { name, exact: true }).check()
const commit = async page => {
  await save(page).click()
  await dialog(page).getByRole('button', { name: 'Xác nhận lưu' }).click()
  await dialog(page).waitFor({ state: 'hidden' })
}

try {
  const origin = await serve(build)
  const oldOrigin = await serve(baseline)
  const old = await fixturePage()
  await old.page.goto(oldOrigin + '/admin')
  try { await chooseTab(old.page) } catch (error) {
    console.error('Baseline', old.page.url(), old.state.requests, (await old.page.locator('body').innerText()).slice(0, 400))
    throw error
  }
  await old.page.getByRole('button', { name: /Lan TEST/ }).click()
  await old.page.getByText('record-1@example.test').waitFor()
  await old.page.evaluate(() => window.scrollTo(0, 0))
  await old.page.screenshot({ path: join(output, 'before-desktop.png'), fullPage: true })
  await old.page.close()

  let releaseList
  const listDelay = new Promise(resolve => { releaseList = resolve })
  const { page, state } = await fixturePage({ delayList: listDelay, failList: true })
  await page.goto(origin + '/admin')
  await chooseTab(page)
  await page.getByText('Đang tải danh sách…', { exact: true }).waitFor()
  releaseList()
  await page.getByText('Danh sách tạm thời không tải được.').waitFor()
  await page.getByRole('button', { name: 'Thử lại', exact: true }).click()
  await detailName(page, 'Lan TEST').waitFor()
  assert(await save(page).isDisabled())
  const workspace = page.getByRole('region', { name: 'Duyệt hồ sơ' })
  assert(await workspace.getByRole('button', { name: 'Danh sách', exact: true }).isHidden())
  assert(await workspace.evaluate(node => {
    const bodyFont = getComputedStyle(node).fontFamily
    return [...node.querySelectorAll('button, input, select')].every(control => getComputedStyle(control).fontFamily === bodyFont)
  }))
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: join(output, 'after-desktop.png'), fullPage: true })

  for (const width of [360, 390, 768, 1024, 1440, 1920]) {
    await page.setViewportSize({ width, height: 900 })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Page overflows at ${width}px`)
    if (width === 390) {
      await page.evaluate(() => window.scrollTo(0, 0))
      await page.screenshot({ path: join(output, 'after-mobile.png'), fullPage: true })
    }
  }
  const search = page.getByRole('searchbox', { name: 'Tìm theo họ tên' })
  await search.fill('huong')
  await detailName(page, 'Hương TEST').waitFor()
  await page.getByLabel('Vai trò', { exact: true }).selectOption('DRIVER')
  await page.getByText('Không có hồ sơ phù hợp', { exact: true }).waitFor()
  await search.fill('')
  await detailName(page, 'Minh TEST').waitFor()
  await page.getByRole('button', { name: 'Trang sau' }).click()
  await detailName(page, 'Trang hai TEST').waitFor()
  await page.getByRole('button', { name: 'Trang trước' }).click()
  await page.getByLabel('Vai trò', { exact: true }).selectOption('')
  await detailName(page, 'Lan TEST').waitFor()

  state.failDetail = 2
  await queueItem(page, 'Minh TEST').focus()
  await page.keyboard.press('Enter')
  await page.getByText('Chi tiết tạm thời không tải được.').waitFor()
  await page.getByRole('button', { name: 'Tải lại hồ sơ' }).click()
  await detailName(page, 'Minh TEST').waitFor()
  await queueItem(page, 'Lan TEST').click()
  await detailName(page, 'Lan TEST').waitFor()
  assert.equal(await queueItem(page, 'Lan TEST').getAttribute('aria-current'), 'true')
  await pick(page, 'Phê duyệt')
  await save(page).press('Enter')
  assert(await dialog(page).getByRole('button', { name: 'Quay lại' }).evaluate(button => button === document.activeElement))
  await page.keyboard.press('Escape')
  await dialog(page).waitFor({ state: 'hidden' })
  assert(await save(page).evaluate(button => button === document.activeElement))
  assert.equal(state.writes.length, 0)

  let releaseSave
  state.delaySave = new Promise(resolve => { releaseSave = resolve })
  await save(page).click()
  const confirm = dialog(page).getByRole('button', { name: 'Xác nhận lưu' })
  await confirm.evaluate(button => { button.click(); button.click() })
  await dialog(page).getByRole('button', { name: 'Đang lưu…' }).waitFor()
  releaseSave()
  await detailName(page, 'Minh TEST').waitFor()
  assert.deepEqual(state.writes, [{ id: 1, status: 'APPROVED', reason: '', expected_status: 'PENDING' }])
  await page.getByText('Đã lưu quyết định').waitFor()

  await pick(page, 'Từ chối')
  await reason(page).fill('   ')
  assert(await save(page).isDisabled())
  assert.equal(await reason(page).getAttribute('maxlength'), '1000')
  await reason(page).fill('a'.repeat(1001))
  assert.equal((await reason(page).inputValue()).length, 1000)
  await page.getByText('1000/1000 ký tự').waitFor()
  await page.getByLabel('Mẫu lý do từ chối').selectOption('Thông tin hồ sơ chưa đầy đủ.')
  state.failSave = 2
  await save(page).click()
  await dialog(page).getByRole('button', { name: 'Xác nhận lưu' }).click()
  await dialog(page).getByRole('alert').getByText('Không thể lưu lúc này.').waitFor()
  await dialog(page).getByRole('button', { name: 'Xác nhận lưu' }).click()
  await detailName(page, 'Hương TEST').waitFor()
  assert.equal(state.writes.at(-1).status, 'REJECTED')
  assert.equal(state.writes.at(-1).reason, 'Thông tin hồ sơ chưa đầy đủ.')

  await pick(page, 'Yêu cầu bổ sung')
  await reason(page).fill('Cập nhật địa chỉ TEST.')
  await commit(page)
  await detailName(page, 'Đạt TEST').waitFor()
  assert.equal(state.writes.at(-1).status, 'NEEDS_INFORMATION')
  await pick(page, 'Phê duyệt')
  state.conflict = 4
  await commit(page)
  await page.getByText('Hồ sơ đã thay đổi', { exact: true }).waitFor()
  await page.getByLabel('Trạng thái', { exact: true }).selectOption('')
  await queueItem(page, 'Mai TEST').click()
  await detailName(page, 'Mai TEST').waitFor()
  assert.equal(await page.getByRole('radio').count(), 1)
  await pick(page, 'Khóa tài khoản')
  assert(await save(page).isDisabled())
  await reason(page).fill('Lý do TEST.')
  await commit(page)
  assert.equal(state.writes.at(-1).expected_status, 'APPROVED')
  await queueItem(page, 'Mai TEST').click()
  await page.getByText('Hồ sơ đã khóa.', { exact: true }).waitFor()
  assert.equal(await save(page).count(), 0)
  const history = page.getByRole('region', { name: 'Lịch sử xét duyệt' })
  await history.getByText('Lý do TEST.').waitFor()
  await history.getByText(/Admin #99.*giờ Việt Nam/).waitFor()
  await page.setViewportSize({ width: 390, height: 844 })
  await detailName(page, 'Mai TEST').waitFor()
  await page.getByRole('button', { name: 'Danh sách', exact: true }).click()
  assert(await page.locator('.approval-column').first().evaluate(node => node === document.activeElement))
  await page.close()

  for (const [role, status, path] of [['SELLER', 'NEEDS_INFORMATION', '/seller'], ['DRIVER', 'REJECTED', '/driver']]) {
    const applicant = await fixturePage({ role, enabled: !commercialBuild, applicant: { status, reason: 'Lý do hồ sơ TEST.' } })
    await applicant.page.goto(origin + path)
    await applicant.page.getByRole('heading', { name: 'Hồ sơ đăng ký' }).waitFor()
    await applicant.page.getByRole('list', { name: 'Tiến trình xét duyệt' }).waitFor()
    await applicant.page.getByText(/Lý do hồ sơ TEST\./).waitFor()
    assert.equal(await applicant.page.getByText(/Academic Demo/).count(), 0)
    applicant.state.applicant = { status: 'APPROVED' }
    await applicant.page.getByRole('button', { name: 'Kiểm tra lại' }).click()
    await applicant.page.getByRole('button', { name: 'Mở trang quản lý' }).waitFor()
    await applicant.page.close()
  }
  const customer = await fixturePage({ role: 'CUSTOMER' })
  await customer.page.goto(origin + '/admin')
  await customer.page.waitForURL(url => url.pathname === '/')
  assert(!customer.state.requests.some(path => path.startsWith('/admin/onboarding')))
  await customer.page.close()
  const closed = await fixturePage({ enabled: false })
  await closed.page.goto(origin + '/admin')
  await closed.page.getByRole('tablist', { name: 'Điều hướng quản trị' }).waitFor()
  if (commercialBuild) {
    await chooseTab(closed.page)
    await detailName(closed.page, 'Lan TEST').waitFor()
    await pick(closed.page, 'Phê duyệt')
    await commit(closed.page)
    assert.equal(closed.state.writes[0].expected_status, 'PENDING')
    await closed.page.getByRole('tab', { name: 'Danh mục sản phẩm', exact: true }).click()
    await closed.page.getByText('Chưa có danh mục sản phẩm.', { exact: true }).waitFor()
    await closed.page.getByRole('button', { name: 'Thêm danh mục' }).click()
    await closed.page.getByRole('textbox', { name: 'Tên danh mục' }).fill('Danh mục TEST')
    await closed.page.getByRole('button', { name: 'Lưu danh mục' }).click()
    await closed.page.getByRole('button', { name: 'Sửa danh mục Danh mục TEST' }).click()
    await closed.page.getByRole('textbox', { name: 'Tên danh mục' }).fill('Danh mục đã sửa TEST')
    await closed.page.getByRole('button', { name: 'Lưu danh mục' }).click()
    await closed.page.getByRole('button', { name: 'Sửa danh mục Danh mục đã sửa TEST' }).waitFor()

    const seller = (await fixturePage({ role: 'SELLER', categories: closed.state.categories })).page
    await seller.goto(origin + '/seller')
    const sellerTabs = seller.getByRole('tablist', { name: 'Quản lý shop' })
    for (const name of ['Cửa hàng', 'Tồn kho', 'Đơn hàng', 'Ví doanh thu', 'Bảo mật', 'Sản phẩm']) {
      await sellerTabs.getByRole('tab', { name, exact: true }).click()
    }
    await seller.getByRole('button', { name: 'Thêm sản phẩm', exact: true }).first().click()
    await seller.getByRole('option', { name: 'Danh mục đã sửa TEST' }).waitFor({ state: 'attached' })
    for (const label of ['Giá cơ bản (đ)', 'Giá (đ)', 'Tồn kho không theo lô']) {
      const value = await seller.getByLabel(label, { exact: true }).inputValue()
      assert.equal(value, '', label)
    }
    assert(await seller.locator('.productEditor select').first().evaluate(node => !getComputedStyle(node).fontFamily.includes('Times New Roman')))
    for (const width of [360, 390, 768, 1024, 1440, 1920]) {
      await seller.setViewportSize({ width, height: 900 })
      assert(await seller.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Seller overflows at ${width}px`)
    }
    await seller.close()

    const driver = (await fixturePage({ role: 'DRIVER', failDriver: true })).page
    await driver.goto(origin + '/driver')
    await driver.getByRole('alert').getByText('Hồ sơ tài xế tạm thời chưa tải được.').waitFor()
    await driver.getByRole('button', { name: 'Thử lại' }).click()
    const driverTabs = driver.getByRole('navigation', { name: 'Điều hướng tài xế' }).last()
    for (const [tab, heading] of [['Công việc', /Công việc/], ['Lịch sử', 'Lịch sử giao'], ['Thu nhập', 'Thu nhập'], ['Hồ sơ', 'Hồ sơ tài xế']]) {
      await driverTabs.getByRole('button', { name: tab, exact: true }).click()
      await driver.getByRole('heading', { name: heading }).waitFor()
    }
    for (const width of [360, 390, 768, 1024, 1440, 1920]) {
      await driver.setViewportSize({ width, height: 900 })
      assert(await driver.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Driver overflows at ${width}px`)
    }
    await driver.close()
  } else {
    assert(closed.state.requests.includes('/auth/social/registration'))
    assert.equal(await closed.page.getByRole('tab', { name: 'Duyệt hồ sơ', exact: true }).count(), 0)
  }
  await closed.page.close()
  console.log('PASS Admin approval browser flows, six widths, role boundaries, and TEST screenshots')
} finally {
  await browser.close()
  for (const server of servers) server.close()
}
