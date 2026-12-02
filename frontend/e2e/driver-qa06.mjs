import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'

const fixturePhoto = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWZkAAAAASUVORK5CYII=', 'base64')

export async function verifyDriverDelivery(browser, origin) {
  const directory = process.env.QA06_SCREENSHOTS
  if (directory) await mkdir(directory, { recursive: true })
  for (const width of [390, 1440]) {
    const context = await browser.newContext({
      ignoreHTTPSErrors: true, viewport: { width, height: 950 },
      geolocation: { latitude: 10.78, longitude: 106.70 }, permissions: ['geolocation'],
    })
    try {
      const page = await context.newPage()
      const errors = []
      page.on('pageerror', error => errors.push(error.message))
      let status = 'DRIVER_ASSIGNED'
      let earningUnavailable = true
      let completionCalls = 0
      let uploadCalls = 0
      const pictures = phase => [1, 2].map(n => ({
        id: n, url: '/api/v1/delivery-photos/' + n + '/content', available: true, phase,
      }))
      const trip = () => ({
        id: 601, status, attempt: 1, order_code: 'TEST-DRIVER-06',
        delivery: { type: 'STANDARD', address: 'Địa chỉ giao thử', recipient_name: 'Khách fixture',
          latitude: 10.77, longitude: 106.70, photo_radius_meters: 200, fee: 30000,
          date: '2026-12-02', slot: '10:00-11:00', shop: { name: 'Cửa hàng QA-06' } },
      })
      await page.route('**/api/v1/**', async route => {
        const request = route.request()
        const url = new URL(request.url())
        const path = url.pathname.slice('/api/v1'.length)
        const ok = json => route.fulfill({ json })
        if (path === '/auth/me') return ok({ id: 86, role: 'DRIVER', full_name: 'Tài xế QA-06' })
        if (path === '/drivers/me') return ok({ id: 86, status: status === 'DELIVERED' ? 'AVAILABLE' : 'BUSY',
          full_name: 'Tài xế QA-06', total_deliveries: Number(status === 'DELIVERED'), total_earnings: 0 })
        if (path === '/drivers/earnings') return earningUnavailable
          ? route.fulfill({ status: 503, json: { detail: 'Fixture outage' } })
          : ok({ entries: [], total_earnings: 0 })
        if (path === '/drivers/location') return ok({ location_updated_at: '2026-12-02T03:00:00Z' })
        if (path === '/drivers/jobs') return ok(url.searchParams.has('history')
          ? status === 'DELIVERED' ? [{ ...trip(), delivery: { date: '2026-12-02', fee: 30000 } }] : []
          : status === 'DELIVERED' ? [] : [trip()])
        if (path.endsWith('/accept')) { status = 'DRIVER_TO_SHOP'; return ok(trip()) }
        if (path.endsWith('/arrived-shop')) { status = 'ARRIVED_AT_SHOP'; return ok(trip()) }
        if (path.endsWith('/picked-up')) { status = 'DRIVER_TO_CUSTOMER'; return ok(trip()) }
        if (path.endsWith('/arrived-customer')) { status = 'ARRIVED_AT_CUSTOMER'; return ok(trip()) }
        if (path.endsWith('/photos') && request.method() === 'POST') { uploadCalls += 1; return ok({ id: 3 }) }
        if (path.endsWith('/photos')) return ok({
          photos: pictures(status === 'ARRIVED_AT_SHOP' ? 'PICKUP' : 'DELIVERY'), max_per_phase: 5,
        })
        if (path.endsWith('/content')) return route.fulfill({ contentType: 'image/png', body: fixturePhoto })
        if (path.endsWith('/complete')) {
          completionCalls += 1
          assert.equal(request.postDataJSON().otp, '123456')
          status = 'DELIVERED'
          return route.abort('failed')
        }
        if (path === '/drivers/wallet') return ok({ available: 0, credited: 0, withdrawn: 0, reserved: 0, banks: [], withdrawals: [] })
        return ok([])
      })
      const snap = async (name, locator) => {
        if (locator) await locator.scrollIntoViewIfNeeded()
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' overflows')
        if (directory) await page.screenshot({ path: join(directory, name + '-' + width + '.png') })
      }
      await page.goto(origin + '/driver')
      await page.getByRole('heading', { name: 'Xin chào, Tài xế QA-06' }).waitFor()
      const accept = page.getByRole('button', { name: 'Nhận đơn', exact: true })
      await accept.waitFor()
      await snap('driver-dashboard')
      await page.getByRole('button', { name: 'Thu nhập', exact: true }).click()
      await page.getByText('Chưa tải được thu nhập.', { exact: false }).waitFor()
      assert.equal(await page.getByText('Chưa có khoản thu nhập nào.').count(), 0)
      await snap('driver-earnings-error')
      await page.getByRole('button', { name: 'Tổng quan', exact: true }).click()
      await accept.click()
      const shop = page.getByRole('button', { name: 'Đã đến cửa hàng', exact: true })
      await shop.waitFor()
      await snap('driver-accepted', shop)
      await shop.click()
      const pickup = page.getByRole('button', { name: /Xác nhận đã lấy hàng/ })
      await pickup.waitFor()
      await page.locator('.photoUploadPanel input[type=file]').setInputFiles(Array.from({ length: 4 }, (_, i) => ({
        name: 'fixture-' + i + '.png', mimeType: 'image/png', buffer: fixturePhoto,
      })))
      await page.getByText('Mỗi bước được gửi tối đa 5 ảnh.', { exact: false }).waitFor()
      assert.equal(uploadCalls, 0)
      await snap('driver-pickup', pickup)
      await pickup.click()
      await page.getByRole('button', { name: 'Đã đến nơi', exact: true }).click()
      const otp = page.getByLabel('Mã giao hàng từ người nhận')
      await otp.fill('123456')
      const finish = page.getByRole('button', { name: /Xác nhận đã giao hàng/ })
      await page.getByText(/GPS cách điểm giao/).waitFor()
      assert.equal(await finish.isDisabled(), true)
      await snap('driver-delivery-gps-blocked', finish)
      await page.getByRole('button', { name: 'Hồ sơ', exact: true }).click()
      await context.setGeolocation({ latitude: 10.77, longitude: 106.70 })
      await page.getByRole('button', { name: 'Tổng quan', exact: true }).click()
      await otp.fill('123456')
      await page.getByText(/Đã xác nhận GPS tại điểm giao/).waitFor()
      await snap('driver-delivery', finish)
      await finish.click()
      const review = page.getByRole('button', { name: 'Kiểm tra lại', exact: true })
      await review.waitFor()
      assert.equal(await finish.isDisabled(), true)
      await snap('driver-lost-response', review)
      await review.click()
      await page.getByText('Chưa có chuyến được giao.', { exact: true }).waitFor()
      assert.equal(completionCalls, 1)
      await page.getByRole('button', { name: 'Lịch sử', exact: true }).click()
      await page.getByText('Chuyến #601 · lần 1', { exact: true }).waitFor()
      assert.equal(await page.getByText('Khách fixture', { exact: false }).count(), 0)
      await snap('driver-history')
      earningUnavailable = false
      assert.deepEqual(errors, [])
    } finally {
      await context.close()
    }
  }
  console.log('PASS QA-06 Driver GPS and photo guard, isolated earnings, recover once, 390px/1440px')
}
