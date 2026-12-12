import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { build } from 'vite'
import { exerciseReceipts } from './receipts.mjs'
import { exerciseReviewLifecycle } from './review-lifecycle.mjs'

const root = fileURLToPath(new URL('../', import.meta.url))
const require = createRequire(import.meta.url)
const [, , action, target] = process.argv

async function exerciseBrowser() {
  const origin = new URL(target)
  assert.equal(origin.hostname, '127.0.0.1')
  const { password } = JSON.parse(readFileSync(0, 'utf8'))
  const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
  const browser = await chromium.launch({
    executablePath: process.env.BROWSER_EXECUTABLE || undefined,
    headless: true,
  })
  const unexpectedErrors = []
  const reportPath = '/api/v1/seller/orders/72/cod-collection/report'
  const queuePath = '/api/v1/admin/cod-collection/reports'
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAEElEQVR4nGP8zwACTGCSAQANHQEDgslx/wAAAABJRU5ErkJggg==', 'base64')
  const ok = label => console.log('PASS ' + label)
  const open = async (page, path) => page.goto(new URL(path, origin).href, { waitUntil: 'domcontentloaded' })
  async function signIn(account, destination) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 },
      ...(account.includes('driver') ? { permissions: ['geolocation'], geolocation: { latitude: 10.81, longitude: 106.71 } } : {}) })
    await ctx.route('**/*', route => {
      const url = new URL(route.request().url())
      return url.origin === origin.origin || !['http:', 'https:'].includes(url.protocol) ? route.continue() : route.abort()
    })
    const page = await ctx.newPage()
    page.setDefaultTimeout(10000)
    page.on('pageerror', err => unexpectedErrors.push(err.name))
    await open(page, '/login')
    assert.equal(await page.locator('input[type=password]').inputValue(), '')
    await page.locator('input[type=email]').fill(account + '@example.com')
    await page.locator('input[type=password]').fill(password)
    await page.locator('form button.authSubmit').click()
    await page.waitForURL(origin.origin + destination)
    return page
  }
  const sellerParcel = (page, id) => page.locator('.premiumOrderCard').filter({has: page.getByText('ĐƠN #' + id, {exact:true})})
  async function submitUpload(page, name, mimeType, buffer, expectedStatus) {
    const card = sellerParcel(page, 72).locator('.codReportCard')
    await card.locator('input[type=file]').setInputFiles({ name, mimeType, buffer })
    const [response] = await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === reportPath && r.request().method() === 'POST'),
      card.locator('button[type=submit]').click(),
    ])
    assert.equal(response.status(), expectedStatus)
    return response.json()
  }
  async function checkLayout(page, panel) {
    for (const width of [390, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 })
      await panel.scrollIntoViewIfNeeded()
      const rect = await panel.boundingBox()
      assert.ok(rect && rect.width > 200 && rect.x >= -1 && rect.x + rect.width <= width + 1, 'COD panel fits at ' + width)
    }
  }
  async function navigateToQueue(page) {
    await page.getByRole('tab', { name: /Vận đơn & Tuyến giao/ }).click()
    return page.locator('section').filter({ has: page.getByRole('heading', { name: 'Đối soát COD' }) }).last()
  }
  try {
    const seller = await signIn('seller', '/seller')
    await seller.getByRole('tab', {name:/Cửa hàng/}).click()
    const shopProfile = seller.locator('form').filter({has: seller.getByRole('heading', {name:'Hồ sơ cửa hàng'})})
    await shopProfile.getByRole('checkbox', {name:'Giao tiêu chuẩn', exact:true}).waitFor()
    await shopProfile.getByRole('checkbox', {name:'Giao nhanh', exact:true}).waitFor()
    assert.equal(await shopProfile.getByRole('checkbox').count(), 2)
    assert.equal(await shopProfile.getByRole('spinbutton', {name:/phí|cước/i}).count(), 0)
    await seller.getByRole('tab', { name: /Đơn hàng/ }).click()
    assert.equal(await seller.getByRole('button', { name: 'Gọi giao hàng', exact: true }).count(), 0)
    assert.equal(await seller.getByRole('button', { name: 'Mô phỏng bước tiếp', exact: true }).count(), 0)
    const card = sellerParcel(seller, 72).locator('.codReportCard')
    await card.getByText('Biên nhận tiền hoa từ tài xế', { exact: true }).waitFor()
    await checkLayout(seller, card)
    await submitUpload(seller, 'bad.txt', 'text/plain', Buffer.from('text'), 422)
    await card.getByRole('alert').filter({ hasText: /ảnh hợp lệ/ }).waitFor()
    await submitUpload(seller, 'large.png', 'image/png', Buffer.alloc(10 * 1024 * 1024 + 1), 422)
    await card.getByRole('alert').filter({ hasText: /10 MB/ }).waitFor()
    ok('seller order, three viewport widths, invalid and oversized multipart rejected')

    assert.equal(Number(await card.locator('input[type=number]').inputValue()), 90)
    const first = await submitUpload(seller, 'proof.png', 'image/png', png, 201)
    await card.getByText(/Chờ Admin duyệt/).waitFor()
    await seller.reload()
    await card.getByText(/Chờ Admin duyệt/).waitFor()
    ok('seller real upload and pending state after refresh')

    const admin = await signIn('admin', '/admin')
    let release, entered
    const held = new Promise(resolve => { release = resolve })
    const pending = new Promise(resolve => { entered = resolve })
    await admin.route('**' + queuePath, async route => { entered(); await held; await route.continue() }, { times: 1 })
    const panel = await navigateToQueue(admin)
    const standardParcel = admin.getByRole('group', { name: 'Cuốc giao 75', exact: true })
    await standardParcel.getByText('Giao tiêu chuẩn', { exact: true }).waitFor()
    await standardParcel.getByText(/ETA toàn tuyến 38 phút/).waitFor()
    await standardParcel.getByText(/Bắt đầu/).waitFor()
    await standardParcel.getByText(/Hạn/).waitFor()
    ok('admin browser shows Standard route ETA and immutable SLA start/deadline')
    await pending
    await panel.getByText('Đang tải báo cáo…').waitFor()
    release()
    const firstReport = panel.locator('article').filter({ hasText: 'Báo cáo #' + first.report_id + ' ·' })
    await firstReport.getByRole('button', { name: 'Xem chứng từ' }).waitFor()
    assert.equal(await panel.locator('img').count(), 0)
    await firstReport.getByRole('button', { name: 'Xem chứng từ' }).click()
    const evidence = admin.getByRole('dialog', { name: 'Chứng từ báo cáo #' + first.report_id })
    await evidence.getByRole('img', { name: 'Chứng từ gốc #' + first.report_id }).waitFor()
    await admin.waitForFunction(() => [...document.querySelectorAll('dialog[open] img')].some(img => img.complete && img.naturalWidth > 0))
    await evidence.getByRole('button', { name: 'Đóng chứng từ' }).click()
    await evidence.waitFor({ state: 'hidden' })
    await checkLayout(admin, panel)
    await admin.context().setOffline(true)
    await panel.getByRole('button', { name: 'Làm mới' }).click()
    await panel.getByRole('alert').first().waitFor()
    assert.equal(await firstReport.getByRole('button', { name: 'Duyệt', exact: true }).isDisabled(), true)
    await admin.context().setOffline(false)
    await panel.getByRole('button', { name: 'Làm mới' }).click()
    await firstReport.getByRole('button', { name: 'Từ chối' }).click()
    await panel.getByText(/Nhập lý do ít nhất/).waitFor()
    const why = 'Evidence needs a clearer image'
    await firstReport.getByRole('textbox').fill(why)
    await firstReport.getByRole('button', { name: 'Từ chối' }).click()
    await firstReport.getByText(/Trạng thái: Bị từ chối/).waitFor()
    ok('admin list loading, authorized decoded evidence, three viewport widths, offline and retry, rejection with reason')

    await seller.reload()
    await card.getByText('Lý do Admin: ' + why).waitFor()
    const second = await submitUpload(seller, 'proof.png', 'image/png', png, 201)
    await panel.getByRole('button', { name: 'Làm mới' }).click()
    const secondReport = panel.locator('article').filter({ hasText: 'Báo cáo #' + second.report_id + ' ·' })
    await secondReport.getByRole('textbox').fill('Collection and evidence verified')
    const [receiptReview] = await Promise.all([
      admin.waitForResponse(r => r.url().endsWith('/' + second.report_id + '/review')),
      secondReport.getByRole('button', { name: 'Duyệt', exact: true }).click(),
    ])
    assert.equal((await receiptReview.json()).payment_status, 'PENDING')
    await secondReport.getByText(/Trạng thái: Đã duyệt/).waitFor()
    assert.equal(await secondReport.getByRole('button', { name: 'Duyệt', exact: true }).count(), 0)
    await seller.reload()
    await card.getByText(/Trạng thái: Đã duyệt/).waitFor()
    assert.equal(await card.locator('form').count(), 0)
    ok('seller sees reason, resubmits, admin approves once, both views become read-only')

    const driver = await signIn('driver', '/driver')
    async function driverReport(panelName, suffix, page = driver) {
      const form = page.getByRole('region', {name: panelName})
      await form.locator('input[type=file]').setInputFiles({name:'handoff.png', mimeType:'image/png', buffer:png})
      const [resp] = await Promise.all([
        page.waitForResponse(r => r.url().endsWith('/' + suffix) && r.request().method() === 'POST'),
        form.getByRole('button', {name:/^Gửi( lại)? chứng từ$/}).click(),
      ])
      assert.equal(resp.status(), 201)
      return (await resp.json()).report_id
    }
    async function review(id, kind, approve, paymentState) {
      await panel.getByRole('button', {name:'Làm mới'}).click()
      const report = panel.locator('article').filter({hasText: 'Báo cáo #' + id + ' ·'})
      await report.getByText(kind, {exact:true}).waitFor()
      await report.getByRole('textbox').fill(approve ? 'Evidence verified' : 'Please attach a clearer receipt')
      const [response] = await Promise.all([
        admin.waitForResponse(r => r.url().endsWith('/' + id + '/review')),
        report.getByRole('button', {name:approve ? 'Duyệt' : 'Từ chối', exact:true}).click(),
      ])
      assert.equal(response.status(), 200)
      assert.equal((await response.json()).payment_status, paymentState)
      await report.getByText(approve ? 'Trạng thái: Đã duyệt' : 'Trạng thái: Bị từ chối', {exact:true}).waitFor()
    }
    const driverAdvance = await driverReport('Ứng tiền hoa', 'cod-advance')
    await review(driverAdvance, 'Tài xế ứng tiền hoa cho shop', false, 'PENDING')
    await driver.reload()
    await driver.getByRole('region', {name:'Ứng tiền hoa'}).getByText('Bị từ chối').waitFor()
    const replacement = await driverReport('Ứng tiền hoa', 'cod-advance')
    await review(replacement, 'Tài xế ứng tiền hoa cho shop', true, 'PENDING')
    async function pickPhotos(panel, files) {
      const [chooser] = await Promise.all([
        panel.page().waitForEvent('filechooser'),
        panel.getByRole('button', {name:/Chụp \/ Chọn ảnh/}).click(),
      ])
      const upload = panel.page().waitForResponse(r => r.url().endsWith('/photos') && r.request().method() === 'POST')
      await chooser.setFiles(files)
      const response = await upload
      assert.ok(response.ok(), 'delivery proof upload returned ' + response.status())
      await panel.locator('.photoCount.ready').waitFor()
    }
    async function uploadPair(panel) {
      const files = ['one.png', 'two.png'].map(name => ({name, mimeType:'image/png', buffer:png}))
      await pickPhotos(panel, files)
    }
    const pickup = driver.locator('.photoUploadPanel').filter({hasText:'Ảnh hàng hóa tại shop'})
    await uploadPair(pickup)
    await pickup.getByRole('button', {name:/Xác nhận đã lấy hàng/}).click()
    await driver.getByRole('button', {name:'Đã đến nơi'}).click()
    const delivery = driver.locator('.photoUploadPanel').filter({hasText:'Bằng chứng giao hàng'})
    await uploadPair(delivery)
    await delivery.getByRole('button', {name:/Xác nhận đã giao hàng/}).click()
    await driver.getByRole('button', {name:/Bổ sung chứng từ COD/}).click()
    const cash = driver.getByRole('region', {name:'Thu tiền khách'})
    await cash.getByText(/Tiền hoa 90đ \+ phí giao 10đ = 100đ/).waitFor()
    const collected = await driverReport('Thu tiền khách', 'cod-collection')
    await review(collected, 'Tài xế thu tiền khách', true, 'PAID')
    ok('driver advance rejection and replacement, pickup, delivery with photos and simulated GPS, collection of goods and freight once')
    const returnDriver = await signIn('return-driver', '/driver')
    const secondAdvance = await driverReport('Ứng tiền hoa', 'cod-advance', returnDriver)
    await review(secondAdvance, 'Tài xế ứng tiền hoa cho shop', true, 'PENDING')
    const pickup2 = returnDriver.locator('.photoUploadPanel').filter({hasText:'Ảnh hàng hóa tại shop'})
    await uploadPair(pickup2)
    await pickup2.getByRole('button', {name:/Xác nhận đã lấy hàng/}).click()
    await returnDriver.getByRole('button', {name:'Đã đến nơi'}).click()
    const call = returnDriver.locator('.photoUploadPanel').filter({hasText:'Bằng chứng đã liên hệ người nhận'})
    const onePhoto = {name:'return.png', mimeType:'image/png', buffer:png}
    await pickPhotos(call, onePhoto)
    await call.getByRole('button', {name:'Báo giao thất bại và bắt đầu trả hoa'}).click()
    const physical = returnDriver.locator('.photoUploadPanel').filter({hasText:'Bằng chứng trả hoa về shop'})
    await pickPhotos(physical, onePhoto)
    await seller.reload()
    const repayment = sellerParcel(seller, 73).getByRole('region', {name:'Hoàn tiền ứng cho tài xế'})
    await repayment.getByText(/90đ/).waitFor()
    async function returnMoney(page, form, buttonName, suffix) {
      await form.locator('input[type=file]').setInputFiles(onePhoto)
      const [response] = await Promise.all([
        page.waitForResponse(r => r.url().endsWith('/' + suffix) && r.request().method() === 'POST'),
        form.getByRole('button', {name:buttonName, exact:true}).click(),
      ])
      assert.equal(response.status(), 201)
    }
    await returnMoney(seller, repayment, 'Ghi nhận đã hoàn tiền ứng', 'cod-advance-return')
    await repayment.getByText(/Chờ tài xế xác nhận/).waitFor()
    await returnDriver.reload()
    const receipt = returnDriver.getByRole('region', {name:'Hoàn tiền ứng cho tài xế'})
    await returnMoney(returnDriver, receipt, 'Xác nhận đã nhận lại tiền ứng', 'cod-advance-return-confirm')
    await receipt.getByText('Tài xế đã xác nhận nhận lại tiền ứng.').waitFor()
    await physical.getByRole('button', {name:'Hoàn tất trả hoa về shop'}).click()
    await seller.reload()
    await repayment.getByText('Tài xế đã xác nhận nhận lại tiền ứng.').waitFor()
    assert.equal(await repayment.locator('form').count(), 0)
    ok('failed delivery, contact and return proof, shop returns 90 and driver confirms once')
    await admin.reload()
    await navigateToQueue(admin)
    const unpaid = admin.getByRole('group', {name:'Cuốc giao 73', exact:true})
    await unpaid.getByText('Chưa đủ điều kiện hoàn tiền cho khách.').waitFor()
    assert.equal(await unpaid.getByRole('button', {name:'Hoàn tiền về ví khách'}).count(), 0)
    const prepaid = admin.getByRole('group', {name:'Cuốc giao 74', exact:true})
    await prepaid.getByRole('button', {name:/Xem bằng chứng giao hàng/}).click()
    await prepaid.getByRole('img', {name:'Bằng chứng trả hoa về shop'}).waitFor()
    const refund = prepaid.getByRole('form', {name:'Hoàn tiền chuyến 74'})
    await refund.getByRole('textbox').fill('Verified payment and physical return')
    admin.once('dialog', dialog => dialog.dismiss())
    await refund.getByRole('button', {name:'Hoàn tiền về ví khách'}).click()
    await refund.waitFor()
    admin.once('dialog', dialog => dialog.accept())
    const [credit] = await Promise.all([
      admin.waitForResponse(r => r.url().endsWith('/74/failed-return/refund')),
      refund.getByRole('button', {name:'Hoàn tiền về ví khách'}).click(),
    ])
    assert.equal(credit.status(), 200)
    assert.equal(Number((await credit.json()).amount), 100)
    await prepaid.getByText('Đã hoàn 100đ về ví khách.').waitFor()
    await admin.reload()
    await navigateToQueue(admin)
    await prepaid.getByText('Đã hoàn 100đ về ví khách.').waitFor()
    assert.equal(await prepaid.getByRole('form').count(), 0)
    ok('admin sees returned-goods evidence, no refund action for unpaid COD, confirmed prepaid wallet refund once')
    const other = await signIn('other', '/seller')
    await other.getByRole('tab', { name: /Đơn hàng/ }).click()
    await other.getByText('Không có đơn nào').waitFor()
    assert.equal(await other.locator('.codReportCard').count(), 0)
    const customer = await signIn('customer', '/')
    for (const [page, home] of [[customer, '/'], [driver, '/driver'], [other, '/seller']]) {
      const paths = home === '/seller' ? ['/admin'] : ['/admin', '/seller']
      for (const path of paths) { await open(page, path); await page.waitForURL(origin.origin + home) }
    }
    await driver.getByRole('heading', { name: /Xin chào/ }).waitFor()
    await open(customer, '/product/1')
    const add = customer.getByRole('button', { name: /Thêm vào giỏ/ })
    const [added] = await Promise.all([customer.waitForResponse(r => r.request().method() === 'POST' && r.url().includes('/cart')), add.click()])
    assert.ok(added.ok())
    await open(customer, '/cart')
    await customer.getByRole('heading', { name: 'Hoa trong giỏ' }).waitFor()
    ok('other shop isolated, customer and driver redirected, driver workspace, product and persisted cart')
    await open(customer, '/checkout')
    await customer.getByText('Chưa thể báo phí giao cho địa chỉ và khung giờ đã chọn.').waitFor()
    assert.equal(await customer.getByRole('button', {name:/Xác nhận đặt hàng/}).isDisabled(), true)
    const nextQuote = customer.waitForResponse(r => new URL(r.url()).pathname.endsWith('/delivery-quote') && r.status() === 200)
    await customer.getByRole('button', {name:'Tính lại phí giao'}).click()
    assert.equal((await (await nextQuote).json()).eligible, false)
    ok('checkout stays blocked when a road quote is unavailable, retry contacts the API')
    await exerciseReceipts({driver, customer, admin, signIn, open, ok})
    await exerciseReviewLifecycle(customer, admin, origin, 72)
    assert.deepEqual(unexpectedErrors, [], 'uncaught application exceptions')
  } finally {
    await Promise.all(browser.contexts().map(context => context.close()))
    await browser.close()
  }
}

if (action === 'build') {
  await build({ root, envDir: false, build: { outDir: target, emptyOutDir: false } })
} else if (action === 'check') {
  await exerciseBrowser()
} else {
  throw new Error('Use run_cod.py to create a disposable environment')
}
