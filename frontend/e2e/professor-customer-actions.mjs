import assert from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { extname, join, resolve, sep } from 'node:path'
import { chromium } from 'playwright'

const [buildDir, output, channel] = process.argv.slice(2)
assert(buildDir && output && ['chrome', 'msedge'].includes(channel))
const dist = resolve(buildDir)
const root = resolve(output)
assert.equal(root, resolve(process.env.FLOWER_LOCAL_TEST_EVIDENCE))
const port = Number(process.env.FLOWER_LOCAL_TEST_API_PORT)
assert(Number.isInteger(port) && port > 1024 && port <= 65535)
const fixture = JSON.parse(await readFile(join(root, 'browser-ready.json'), 'utf8'))
assert.equal(fixture.scope, 'isolated-customer-actions')
const html = await readFile(join(dist, 'index.html'))
const types = { '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg' }
const server = createServer(async (request, response) => {
  if (request.method !== 'GET') return response.writeHead(405).end()
  const pathname = new URL(request.url, 'http://127.0.0.1').pathname
  const file = resolve(dist, '.' + pathname)
  if (!extname(pathname)) return response.writeHead(200, { 'Content-Type': 'text/html' }).end(html)
  if (!file.startsWith(dist + sep)) return response.writeHead(404).end()
  try {
    const content = await readFile(file)
    response.writeHead(200, { 'Content-Type': types[extname(file)] ?? 'application/octet-stream' }).end(content)
  } catch { response.writeHead(404).end() }
})
await new Promise((accept, reject) => server.listen(0, '127.0.0.1', accept).once('error', reject))
const origin = `http://127.0.0.1:${server.address().port}`
const api = `http://127.0.0.1:${port}`
const browser = await chromium.launch({ channel })
const widths = [320, 360, 390, 768, 1024, 1440]
const results = []
const productName = 'Hồng Đỏ Tình Yêu'
const escapedProductName = new RegExp(productName)
const records = []

async function scenario(name, verify, authenticated = true) {
  const context = await browser.newContext({ viewport: { width: 320, height: 900 }, serviceWorkers: 'block' })
  const item = { name, status: 'PASS', calls: [], viewports: [], timings: [], faults: [] }
  let sessionCookie = authenticated ? '__Host-ai_flower_session=' + fixture.session : ''
  try {
    await context.routeWebSocket('**/*', socket => socket.close())
    await context.route('**/*', async route => {
      const request = route.request()
      const url = new URL(request.url())
      if (url.origin !== origin) return route.abort()
      if (!url.pathname.startsWith('/api/v1/')) return route.continue()
      const headers = { ...request.headers(), origin: 'https://127.0.0.1',
        'x-commercial-proxy-key': fixture.proxyKey, 'x-academic-client-ip': '127.0.0.1' }
      if (sessionCookie) headers.cookie = sessionCookie
      try {
        const response = await fetch(api + url.pathname + url.search, { method: request.method(), headers,
          body: request.postDataBuffer() ?? undefined, redirect: 'manual', signal: AbortSignal.timeout(10000) })
        const updatedCookie = response.headers.getSetCookie().find(cookie => cookie.startsWith('__Host-ai_flower_session='))
        if (updatedCookie) sessionCookie = updatedCookie.split(';', 1)[0]
        const catalogPage = url.pathname.endsWith('/products') ? url.searchParams.get('page') : undefined
        item.calls.push({ method: request.method(), endpoint: url.pathname, status: response.status, catalogPage })
        const safeHeaders = {}
        for (const name of ['x-ai-flower-session', 'x-catalog-has-more']) {
          const value = response.headers.get(name)
          if (value !== null) safeHeaders[name] = value
        }
        await route.fulfill({ status: response.status, contentType: response.headers.get('content-type') ?? 'application/json',
          body: Buffer.from(await response.arrayBuffer()), headers: safeHeaders })
      } catch (error) {
        item.faults.push({ endpoint: url.pathname, name: error.name })
        await route.abort().catch(() => {})
      }
    })
    const page = await context.newPage()
    page.setDefaultTimeout(12000)
    const consoleErrors = []
    page.on('pageerror', error => consoleErrors.push(error.name))
    const visit = async (route, ready) => {
      const start = performance.now()
      await page.goto(origin + route, { waitUntil: 'domcontentloaded' })
      await ready.waitFor()
      const navigation = await page.evaluate(() => {
        const nav = performance.getEntriesByType('navigation')[0]
        return { ttfb_ms: Math.round(nav.responseStart), dom_content_loaded_ms: Math.round(nav.domContentLoadedEventEnd),
          rendered_ms: Math.round(performance.now()) }
      })
      item.timings.push({ route, ...navigation, driver_elapsed_ms: Math.round(performance.now() - start) })
    }
    const checkViewports = async locator => {
      for (const width of widths) {
        await page.setViewportSize({ width, height: 900 })
        await locator.scrollIntoViewIfNeeded()
        const bounds = await locator.evaluate(node => {
          const rect = node.getBoundingClientRect()
          return { width: innerWidth, scrollWidth: document.documentElement.scrollWidth,
            visible: rect.left >= -1 && rect.right <= innerWidth + 1 && rect.width > 0 }
        })
        item.viewports.push(bounds)
        assert(bounds.scrollWidth <= width + 1 && bounds.visible, `Control clipped at ${width} px`)
      }
      await page.setViewportSize({ width: 320, height: 900 })
    }
    const act = (method, pattern, action) => Promise.all([
      page.waitForResponse(response => response.request().method() === method && pattern.test(new URL(response.url()).pathname)), action(),
    ]).then(([response]) => response)
    await verify({ page, visit, checkViewports, act, item })
    assert.deepEqual(consoleErrors, [])
  } catch (error) {
    item.status = 'FAIL'
    item.error = error.message
  } finally {
    await context.close()
    results.push(item)
  }
}

try {
  await scenario('profile-name-cancel-validation-and-persistence', async ({ page, visit, checkViewports, act, item }) => {
    const name = page.getByLabel('Họ và tên', { exact: true })
    await visit('/profile', name)
    const form = page.locator('form').filter({ has: name })
    const edit = form.getByRole('button', { name: 'Sửa', exact: true })
    const save = form.getByRole('button', { name: 'Lưu', exact: true })
    const before = await name.inputValue()
    assert.equal(before, 'Khách Kiểm Thử')
    await edit.click()
    await name.fill('Tên Chưa Lưu')
    await checkViewports(save)
    await form.getByRole('button', { name: 'Hủy', exact: true }).click()
    assert.equal(await name.inputValue(), before, 'Hủy cần hiển thị giá trị đã lưu')
    assert(!item.calls.some(call => call.method === 'PUT'))
    await edit.click()
    await name.fill('Tên 123')
    await form.getByText(/Họ tên phải có từ 2 đến 120 ký tự/).waitFor()
    await save.click()
    assert(!(await name.isDisabled()))
    assert(!item.calls.some(call => call.method === 'PUT'))
    await name.fill('Nguyễn Thị Ánh')
    assert.equal((await act('PUT', /\/auth\/me$/, () => save.click())).status(), 200)
    await form.getByText(/Thông tin tài khoản đã được cập nhật/).waitFor()
    await page.reload()
    await name.waitFor()
    assert.equal(await name.inputValue(), 'Nguyễn Thị Ánh')
  })

  await scenario('search-sort-filter-invalid-price-and-persistence', async ({ page, visit, checkViewports, act, item }) => {
    const result = page.getByRole('link', { name: escapedProductName }).first()
    await visit('/search?max=400000', result)
    const search = page.getByRole('searchbox', { name: 'Từ khóa tìm kiếm' })
      .or(page.getByRole('combobox', { name: 'Từ khóa tìm kiếm' }))
    await search.fill('Hồng Đỏ Tình Yêu')
    await search.press('Enter')
    await page.waitForURL(url => !!url.searchParams.get('q'))
    await result.waitFor()
    const filter = page.getByRole('button', { name: 'Bộ lọc' })
    await filter.click()
    const apply = page.getByRole('button', { name: 'Áp dụng giá' })
    const price = page.getByPlaceholder('Ví dụ: 500000')
    await price.fill('abc')
    await page.getByText('Nhập giá tối đa bằng số nguyên VND từ 0 trở lên.').waitFor()
    assert(await apply.isDisabled())
    for (const value of ['-1', '1.5', '1e6']) {
      await price.fill(value)
      assert(await apply.isDisabled())
    }
    await price.fill('0')
    await checkViewports(apply)
    assert.equal((await act('GET', /\/products$/, () => apply.click())).status(), 200)
    await page.getByText('Chưa tìm thấy bó hoa phù hợp', { exact: true }).waitFor()
    await price.fill('400000')
    assert.equal((await act('GET', /\/products$/, () => apply.click())).status(), 200)
    await result.waitFor()
    await page.getByRole('combobox', { name: /^Sắp xếp/ }).selectOption('priceAsc')
    await page.waitForURL(url => url.searchParams.get('sort') === 'priceAsc')
    await page.reload()
    await result.waitFor()
    assert.equal(new URL(page.url()).searchParams.get('max'), '400000')
    assert(item.calls.some(call => call.endpoint.endsWith('/products') && call.status === 200))
  })

  await scenario('sku-stock-boundaries-cart-save-refresh-delete', async ({ page, visit, checkViewports, act }) => {
    await visit('/product/1', page.getByRole('heading', { name: productName, exact: true }))
    const add = page.getByRole('button', { name: 'Thêm vào giỏ' })
    const increase = page.getByRole('button', { name: 'Tăng số lượng', exact: true })
    await page.getByRole('button', { name: /TEST variant 2/ }).click()
    await page.getByText('Mẫu đã hết hàng').waitFor()
    assert(await add.isDisabled())
    await page.getByRole('button', { name: /TEST variant 1/ }).click()
    assert(await page.getByRole('button', { name: 'Giảm số lượng', exact: true }).isDisabled())
    await increase.click()
    assert(await increase.isDisabled())
    await checkViewports(add)
    const response = await act('POST', /\/cart\/items$/, () => add.click())
    assert(response.ok())
    const body = await response.json()
    assert(Number.isInteger(body.cart_item_id))
    records.push({ cart_item_id: body.cart_item_id, added_quantity: 2 })
    await page.goto(origin + '/cart')
    const line = page.locator('.cartLineBody').filter({ hasText: productName })
    await line.getByText('TEST variant 1', { exact: true }).waitFor()
    assert(await line.getByRole('button', { name: 'Tăng số lượng ' + productName }).isDisabled())
    const decrement = line.getByRole('button', { name: 'Giảm số lượng ' + productName })
    assert((await act('PUT', /\/cart\/items\/\d+$/, () => decrement.click())).ok())
    await page.reload()
    await line.waitFor()
    assert(await line.getByRole('button', { name: 'Giảm số lượng ' + productName }).isDisabled())
    records.at(-1).persisted_quantity_after_refresh = 1
    await line.getByRole('button', { name: 'Xoá', exact: true }).scrollIntoViewIfNeeded()
    assert((await act('DELETE', /\/cart\/items\/\d+$/, () => line.getByRole('button', { name: 'Xoá', exact: true }).click())).ok())
    await page.getByRole('heading', { name: 'Giỏ hoa đang chờ bạn' }).waitFor()
    await page.reload()
    await page.getByRole('heading', { name: 'Giỏ hoa đang chờ bạn' }).waitFor()
  })

  await scenario('address-form-cancel-create-edit-refresh-delete', async ({ page, visit, checkViewports, act, item }) => {
    const section = page.locator('#addresses')
    const empty = section.getByText('Chưa có địa chỉ giao hàng')
    await visit('/settings', empty)
    const add = section.getByRole('button', { name: 'Thêm địa chỉ' }).first()
    const form = section.locator('form')
    await add.click()
    const name = form.getByRole('textbox', { name: /^Người nhận/ })
    const street = form.getByLabel('Địa chỉ chi tiết')
    const save = form.getByRole('button', { name: 'Lưu địa chỉ' })
    await name.fill('Tên 123')
    await form.getByText(/Họ tên phải có từ 2 đến 120 ký tự/).waitFor()
    await checkViewports(save)
    await form.getByRole('button', { name: 'Hủy', exact: true }).click()
    assert(!item.calls.some(call => call.method === 'POST' && call.endpoint.endsWith('/customer/addresses')))
    await add.click()
    await name.fill('Nguyễn Văn Tâm')
    await form.getByRole('textbox', { name: /^Số điện thoại/ }).fill('0901234567')
    await form.getByRole('combobox', { name: /^Tỉnh \/ thành phố/ }).selectOption({ label: 'Hồ Chí Minh' })
    await form.getByRole('textbox', { name: 'Quận / huyện' }).fill('Quận Một')
    await street.fill('123 Đường 3 Tháng 2')
    await form.getByRole('checkbox', { name: 'Đặt làm địa chỉ mặc định' }).check()
    assert.equal((await act('POST', /\/customer\/addresses$/, () => save.click())).status(), 201)
    const address = section.getByRole('article').filter({ hasText: 'Nguyễn Văn Tâm' })
    await address.getByText('Mặc định').waitFor()
    await address.getByRole('button', { name: 'Sửa' }).click()
    await form.getByRole('textbox', { name: 'Ghi chú', exact: true }).fill('Hẹn nhận buổi sáng')
    assert.equal((await act('PUT', /\/customer\/addresses\/\d+$/, () => save.click())).status(), 200)
    await page.reload()
    await address.getByText(/Hẹn nhận buổi sáng/).waitFor()
    page.once('dialog', dialog => dialog.accept())
    assert((await act('DELETE', /\/customer\/addresses\/\d+$/, () => address.getByRole('button', { name: 'Xóa' }).click())).ok())
    await empty.waitFor()
  })

  await scenario('guest-catalog-pagination-and-route-state', async ({ page, visit, checkViewports }) => {
    const pagination = page.getByRole('navigation', { name: 'Phân trang sản phẩm' })
    await visit('/search?q=Hoa+Ki%E1%BB%83m+Th%E1%BB%AD+Ph%C3%A2n+Trang', pagination)
    const next = pagination.getByRole('button', { name: 'Trang sau' })
    const previous = pagination.getByRole('button', { name: 'Trang trước' })
    assert(await previous.isDisabled())
    await checkViewports(next)
    for (const width of widths) {
      await page.setViewportSize({ width, height: 900 })
      await next.click({ trial: true })
    }
    await page.setViewportSize({ width: 320, height: 900 })
    await next.click()
    await page.waitForURL(url => url.searchParams.get('page') === '2')
    await pagination.getByText('Trang 2', { exact: true }).waitFor()
    assert(await next.isDisabled())
    await page.reload()
    await pagination.getByText('Trang 2', { exact: true }).waitFor()
    await previous.click()
    await page.waitForURL(url => !url.searchParams.has('page'))
    await pagination.getByText('Trang 1', { exact: true }).waitFor()
  }, false)

  await scenario('customer-login-invalid-happy-logout', async ({ page, visit, checkViewports, act }) => {
    const login = page.getByRole('heading', { name: 'Đăng nhập', exact: true })
    await visit('/login', login)
    const email = page.getByLabel('Email', { exact: true })
    const password = page.getByLabel('Mật khẩu', { exact: true })
    const submit = page.locator('form.authForm').getByRole('button', { name: 'Đăng nhập', exact: true })
    await email.fill(fixture.email)
    await password.fill('WrongFixturePassword')
    await checkViewports(submit)
    assert.equal((await act('POST', /\/auth\/login$/, () => submit.click())).status(), 401)
    await page.locator('.authNotice[role=alert]').waitFor()
    await password.fill(fixture.password)
    assert.equal((await act('POST', /\/auth\/login$/, () => submit.click())).status(), 204)
    await page.waitForURL(url => url.pathname !== '/login')
    const signOut = page.locator('.settingsSignout').getByRole('button', { name: 'Đăng xuất' })
    await visit('/settings', signOut)
    assert.equal((await act('POST', /\/auth\/logout$/, () => signOut.click())).status(), 204)
    await page.goto(origin + '/profile')
    await page.waitForURL('**/login')
    await login.waitFor()
  }, false)
} finally {
  await browser.close()
  await new Promise(done => server.close(done))
  await mkdir(root, { recursive: true })
  await writeFile(join(root, 'customer-actions.json'), JSON.stringify({ channel, results, records }, null, 2) + '\n', { flag: 'wx' })
}
assert(results.every(item => item.status === 'PASS'), 'See TEST application results in customer-actions.json')
