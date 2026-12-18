import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { createServer } from 'node:http'
import { readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { promisify } from 'node:util'
import { chromium } from 'playwright'

const evidence = path.resolve(process.argv[2])
assert.equal(evidence, path.resolve(process.env.FLOWER_LOCAL_TEST_EVIDENCE))
const build = path.resolve(process.env.FLOWER_TEST_COMMERCIAL_BUILD)
const apiPort = process.env.FLOWER_LOCAL_TEST_API_PORT
assert.match(apiPort, /^[1-9]\d{3,4}$/)
const postgres = new URL(process.env.CATALOG_UPGRADE_POSTGRES_URL)
assert.equal(postgres.hostname, '127.0.0.1')
assert.equal(postgres.pathname, '/catalog_upgrade_test')
assert.equal(postgres.port, process.env.CATALOG_UPGRADE_VERIFIED_LOCAL_PORT)
assert.equal(process.env.CATALOG_UPGRADE_NETWORK_NONE, '1')

const fixture = JSON.parse(await readFile(path.join(evidence, 'browser-ready.json'), 'utf8'))
assert(['chrome', 'edge'].includes(fixture.browser))
const python = promisify(execFile)
const issueSessions = [
  'import json, os, psycopg',
  'from types import SimpleNamespace',
  'from app.auth import create_token',
  'with psycopg.connect(os.environ["CATALOG_UPGRADE_POSTGRES_URL"]) as connection:',
  '    actors = connection.execute("SELECT id,role,session_version FROM users WHERE id IN (3, 4)")',
  '    print(json.dumps({r: create_token(SimpleNamespace(id=i,role=r,session_version=v)) for i,r,v in actors}))',
].join('\n')
const sessions = JSON.parse((await python(process.env.FLOWER_LOCAL_TEST_PYTHON,
  ['-B', '-c', issueSessions], { cwd: process.env.FLOWER_LOCAL_TEST_BACKEND })).stdout)
assert(sessions.SELLER && sessions.DRIVER)
const apiOrigin = 'http://127.0.0.1:' + apiPort
const mime = {
  '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript',
  '.json': 'application/json', '.png': 'image/png', '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml', '.webp': 'image/webp',
}
const server = createServer(async (request, response) => {
  const pathname = decodeURI(new URL(request.url, 'http://127.0.0.1').pathname)
  const asset = path.resolve(build, '.' + pathname)
  if (request.method !== 'GET' || (!asset.startsWith(build + path.sep) && asset !== build)) {
    response.writeHead(404).end()
    return
  }
  const file = path.extname(pathname) ? asset : path.join(build, 'index.html')
  try {
    const content = await readFile(file)
    response.writeHead(200, { 'content-type': mime[path.extname(file)] || 'application/octet-stream' })
    response.end(content)
  } catch {
    response.writeHead(404).end()
  }
})
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
const storefront = 'http://127.0.0.1:' + server.address().port
const calls = []
const cases = []
const pageErrors = []
const dimensions = [320, 360, 390, 768, 1024, 1440]
const browser = await chromium.launch({ channel: fixture.browser === 'edge' ? 'msedge' : 'chrome' })

async function request(role, endpoint, method = 'GET', body) {
  assert(endpoint.startsWith('/api/v1/'))
  const headers = {
    'x-commercial-proxy-key': fixture.proxyKey,
    'x-academic-client-ip': '127.0.0.1',
    'cookie': '__Host-ai_flower_session=' + sessions[role],
    'origin': 'https://127.0.0.1',
    ...(body === undefined ? {} : { 'content-type': 'application/json' }),
  }
  const response = await fetch(apiOrigin + endpoint, { method, body, headers, redirect: 'manual' })
  calls.push({ role, endpoint: endpoint.split('?')[0], method, status: response.status })
  return response
}

async function rolePage(role) {
  const context = await browser.newContext({ viewport: { width: 390, height: 900 }, timezoneId: 'Asia/Ho_Chi_Minh', serviceWorkers: 'block' })
  const page = await context.newPage()
  page.setDefaultTimeout(20000)
  page.on('pageerror', error => pageErrors.push({ role, name: error.name }))
  await page.route('**/*', async route => {
    const incoming = route.request()
    const url = new URL(incoming.url())
    if (url.origin !== storefront) return route.abort()
    if (!url.pathname.startsWith('/api/v1/')) return route.continue()
    const endpoint = url.pathname + url.search
    const method = incoming.method()
    if (method !== 'GET' &&
        !/^(POST \/api\/v1\/(seller\/products|drivers\/status)|PUT \/api\/v1\/seller\/(shop|variants\/\d+\/direct-stock))$/.test(method + ' ' + url.pathname)) {
      return route.abort()
    }
    try {
      const actual = await request(role, endpoint, method, incoming.postData() ?? undefined)
      await route.fulfill({
        status: actual.status,
        contentType: actual.headers.get('content-type') || 'application/json',
        body: Buffer.from(await actual.arrayBuffer()),
      })
    } catch (error) {
      pageErrors.push({ role, name: error.name, endpoint: url.pathname })
      await route.abort()
    }
  })
  return page
}

async function responsive(page, name, control) {
  const widths = []
  for (const width of dimensions) {
    await page.setViewportSize({ width, height: 900 })
    await control.scrollIntoViewIfNeeded()
    const box = await control.boundingBox()
    const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
    assert(box && box.x >= -1 && box.x + box.width <= width + 1, name + ' inaccessible at ' + width)
    assert(scrollWidth <= width + 1, name + ' overflows at ' + width)
    widths.push(width)
  }
  await page.setViewportSize({ width: 390, height: 900 })
  return widths
}

async function browserWrite(page, action, method, endpoint, status) {
  const [response] = await Promise.all([
    page.waitForResponse(item => item.request().method() === method && new URL(item.url()).pathname === endpoint),
    action.click(),
  ])
  assert.equal(response.status(), status, endpoint)
  return response.json()
}

const seller = 'SELLER'
const sku = 'AI-FLOWER-101-SKU'
const productName = 'Bó hoa TEST 101 cành'
const variantName = 'Mẫu TEST 101'
const productsEndpoint = '/api/v1/seller/products'
const driverEndpoint = '/api/v1/drivers/status'
const writes = () => calls.filter(call => call.method !== 'GET').length

async function shopLocationStatus(expectedSource) {
  const page = await rolePage(seller)
  await page.goto(storefront + '/seller?tab=shop', { waitUntil: 'domcontentloaded' })
  await page.getByRole('heading', { name: 'Hồ sơ cửa hàng', exact: true }).waitFor()
  const save = page.getByRole('button', { name: 'Lưu thông tin shop', exact: true })
  const name = page.getByLabel('Tên shop', { exact: true })
  await name.fill('Cửa hàng TEST 101')
  const widths = await responsive(page, 'shop-save', save)
  const updated = await browserWrite(page, save, 'PUT', '/api/v1/seller/shop', 200)
  assert.equal(updated.routing_verification_source, expectedSource)
  assert.equal(updated.routing_verified, Boolean(expectedSource))
  if (!expectedSource) {
    assert.equal(updated.latitude, null)
    assert.equal(updated.longitude, null)
  }
  const confirmation = await page.locator('.formSuccess').innerText()
  cases.push({ id: expectedSource ? 'seller-shop-location-admin-approval' : 'seller-shop-location-incomplete',
    widths, status: 'OBSERVED', verifiedSource: updated.routing_verification_source,
    hasCoordinates: updated.latitude !== null && updated.longitude !== null, confirmation })
  if (expectedSource) {
    assert.match(confirmation, /Admin/)
    assert.doesNotMatch(confirmation, /VIETMAP/)
  } else {
    assert.match(confirmation, /chưa đủ thông tin vị trí/)
    assert.doesNotMatch(confirmation, /hàng đợi/)
  }
  cases.at(-1).status = 'PASS'
}

async function sellerCatalogAndDriverAvailability() {
  const page = await rolePage(seller)
  await page.goto(storefront + '/seller?tab=products', { waitUntil: 'domcontentloaded' })
  await page.getByRole('heading', { name: 'Sản phẩm của shop', exact: true }).waitFor()
  const catalogSearch = page.getByRole('textbox', { name: 'Tìm sản phẩm theo tên hoặc SKU' })
  await catalogSearch.fill('không có mã TEST 101')
  await page.getByText('Chưa có sản phẩm phù hợp', { exact: true }).waitFor()
  await catalogSearch.fill('')
  await page.getByRole('button', { name: 'Thêm sản phẩm', exact: true }).first().click()
  const name = page.getByLabel('Tên sản phẩm', { exact: true })
  await name.fill(productName)
  await page.locator('label').filter({ hasText: /^Chất liệu/ }).locator('select').selectOption('FRESH')
  await page.getByLabel('Tên biến thể', { exact: true }).fill(variantName)
  const basePrice = page.getByLabel('Giá cơ bản (đ)', { exact: true })
  const stock = page.getByLabel('Tồn trực tiếp ban đầu', { exact: true })
  const create = page.getByRole('button', { name: 'Tạo sản phẩm', exact: true })
  await page.getByLabel('Giá (đ)', { exact: true }).fill('1250')
  await page.getByLabel('SKU', { exact: true }).fill(sku)
  await stock.fill('1')
  const before = writes()
  for (const invalid of ['0', '-1']) {
    await basePrice.fill(invalid)
    await create.click()
    assert.equal(await basePrice.evaluate(input => input.validity.rangeUnderflow), true)
  }
  await basePrice.fill('1250.50')
  await create.click()
  await page.getByText('Kiểm tra giá cơ bản. Giá mới của Commercial phải là số nguyên VND.', { exact: true }).waitFor()
  assert.equal(writes(), before)
  await basePrice.fill('1250')
  await stock.fill('-1')
  await create.click()
  assert.equal(await stock.evaluate(input => input.validity.rangeUnderflow), true)
  assert.equal(writes(), before)
  await stock.fill('1')
  await page.getByRole('button', { name: 'Thêm phụ kiện', exact: true }).click()
  await page.getByLabel('Tên phụ kiện').fill('Thiệp TEST miễn phí')
  await page.locator('.optionRow').getByLabel('Giá (đ)', { exact: true }).fill('0')
  const editorWidths = await responsive(page, 'product-submit', create)
  const product = await browserWrite(page, create, 'POST', productsEndpoint, 201)
  assert.equal(product.name, productName)
  assert.equal(product.variants[0].sku, sku)
  assert.equal(Number(product.variants[0].stock_quantity), 1)
  assert.equal(Number(product.base_price), 1250)
  assert.equal(Number(product.options[0].price), 0)
  await catalogSearch.fill(sku)
  await page.getByRole('button', { name: 'Sửa', exact: true }).click()
  await name.fill('Phiên bản chưa lưu')
  const dialog = page.waitForEvent('dialog').then(value => value.accept())
  await page.getByRole('button', { name: 'Huỷ', exact: true }).click()
  await dialog
  await catalogSearch.waitFor()
  await page.reload({ waitUntil: 'domcontentloaded' })
  await catalogSearch.fill(sku)
  await page.getByRole('button', { name: 'Sửa', exact: true }).click()
  assert.equal(await name.inputValue(), productName)
  const invalidPrice = await request(seller, productsEndpoint, 'POST', JSON.stringify({
    name: 'Bó hoa TEST không lưu', base_price: '1250.50',
    variants: [{ name: variantName, price: 1250, stock_quantity: 1 }],
  }))
  assert.equal(invalidPrice.status, 422)
  cases.push({ id: 'seller-product-sku-price-create-filter-refresh-cancel', widths: editorWidths, status: 'PASS' })

  await page.getByRole('tab', { name: 'Tồn kho', exact: true }).click()
  const inventory = page.getByRole('region', { name: 'Quản lý lô hàng' })
  const variantPicker = inventory.locator('label').filter({ hasText: /^Biến thể/ }).locator('select')
  await variantPicker.selectOption(String(product.variants[0].id))
  const adjust = inventory.getByRole('button', { name: 'Điều chỉnh tồn trực tiếp', exact: true })
  const saveStock = inventory.getByRole('button', { name: 'Lưu tồn đã kiểm kê', exact: true })
  const quantity = inventory.getByLabel('Tồn trực tiếp mới')
  await adjust.click()
  await quantity.fill('5')
  await inventory.getByRole('button', { name: 'Hủy', exact: true }).click()
  await adjust.click()
  assert.equal(await quantity.inputValue(), '1')
  const writesAtStock = writes()
  await quantity.fill('-1')
  await saveStock.click()
  assert.equal(await quantity.evaluate(input => input.validity.rangeUnderflow), true)
  assert.equal(writes(), writesAtStock)
  await quantity.fill('0')
  const stockEndpoint = '/api/v1/seller/variants/' + product.variants[0].id + '/direct-stock'
  const stockWidths = await responsive(page, 'stock-submit', saveStock)
  await browserWrite(page, saveStock, 'PUT', stockEndpoint, 200)
  await adjust.waitFor()
  const stale = await request(seller, stockEndpoint, 'PUT', JSON.stringify({ expected_quantity: 1, quantity: 4 }))
  assert.equal(stale.status, 409)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await variantPicker.selectOption(String(product.variants[0].id))
  await adjust.click()
  assert.equal(await quantity.inputValue(), '0')
  cases.push({ id: 'seller-direct-stock-zero-negative-cancel-stale-refresh', widths: stockWidths, status: 'PASS' })

  const driver = await rolePage('DRIVER')
  await driver.goto(storefront + '/driver', { waitUntil: 'domcontentloaded' })
  const offline = driver.getByRole('button', { name: 'Chuyển ngoại tuyến', exact: true })
  const onDuty = driver.getByRole('button', { name: 'Sẵn sàng nhận đơn', exact: true })
  await offline.waitFor()
  const driverWidths = await responsive(driver, 'driver-availability', offline)
  await browserWrite(driver, offline, 'POST', driverEndpoint, 200)
  await onDuty.waitFor()
  await driver.reload({ waitUntil: 'domcontentloaded' })
  await onDuty.waitFor()
  const invalidStatus = await request('DRIVER', driverEndpoint, 'POST', JSON.stringify({ status: 'INVALID' }))
  assert.equal(invalidStatus.status, 422)
  await browserWrite(driver, onDuty, 'POST', driverEndpoint, 200)
  await offline.waitFor()
  await driver.getByRole('button', { name: 'Làm mới', exact: true }).click()
  await offline.waitFor()
  const me = await request('DRIVER', '/api/v1/drivers/me')
  assert.equal(me.status, 200)
  assert.equal((await me.json()).status, 'AVAILABLE')
  cases.push({ id: 'driver-available-offline-refresh-invalid-status', widths: driverWidths, status: 'PASS' })
}

let failure
try {
  if (process.env.FLOWER_TEST_ACTION_SCOPE === 'shop-admin') {
    await shopLocationStatus('ADMIN')
  } else if (process.env.FLOWER_TEST_ACTION_SCOPE === 'shop-incomplete') {
    await shopLocationStatus(null)
  } else {
    await sellerCatalogAndDriverAvailability()
  }
  assert.deepEqual(pageErrors, [])
} catch (error) {
  failure = { name: error.name, message: error.message.slice(0, 1500) }
  throw error
} finally {
  await writeFile(path.join(evidence, 'seller-driver-actions.json'), JSON.stringify({
    status: failure ? 'FAIL' : 'PASS', browser: fixture.browser, cases, calls, pageErrors, failure,
  }, null, 2) + '\n')
  await browser.close()
  await new Promise(resolve => server.close(resolve))
}
