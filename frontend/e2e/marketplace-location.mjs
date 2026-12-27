import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { chromium } from 'playwright'

const [executablePath, origin = 'http://127.0.0.1:5239', outputDirectory = 'output/location-ui'] = process.argv.slice(2)
assert(executablePath && /^http:\/\/127\.0\.0\.1:\d+$/u.test(origin), 'Use local Chrome and loopback TEST Vite origin')
await fs.mkdir(outputDirectory, { recursive: true })
const browser = await chromium.launch({ executablePath, args: ['--no-proxy-server'] })
const records = []
const pixel = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4cOIMAAUwAoVf9Uo9AAAAAElFTkSuQmCC', 'base64')
try {
  for (const role of ['CUSTOMER', 'SELLER']) {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
    const pageErrors = [], writes = [], reverseRequests = [], ownerRequests = []
    let reverseStatus = 200, ownerStatus = 200, searchResult = []
    let delayedReverse = null
    const address = { address: '48 Địa chỉ cũ', ward: 'phường Cũ', city: 'Hà Nội', district: 'Nam Từ Liêm',
      latitude: 21.01, longitude: 105.81, proof: 'old-fixture-proof', location_verification_confirmed: true }
    await page.addInitScript(address => {
      sessionStorage.setItem('address-fixture', JSON.stringify({...address,proof:new URLSearchParams(location.search).has('guarded')?'':address.proof}))
      window.fixtureGps = []
      navigator.geolocation.getCurrentPosition = (ok, deny, options) => window.fixtureGps.push({ ok, deny, options })
      window.deliverNewestFixtureGps = (latitude, longitude, accuracy = 15, age = 0) => window.fixtureGps.at(-1).ok({
        coords: { latitude, longitude, accuracy }, timestamp: Date.now() - age,
      })
    }, address)
    page.on('pageerror', error => pageErrors.push(error.message))
    await page.route('**/*', async route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) {
        if (url.hostname === 'tile.openstreetmap.org') return route.fulfill({ contentType: 'image/png', body: pixel })
        return route.abort()
      }
      if (!url.pathname.startsWith('/api/')) return route.continue()
      const body = route.request().postDataJSON()
      if (url.pathname.endsWith('/address-reverse')) {
        reverseRequests.push(body)
        if (delayedReverse) {
          const wait = delayedReverse
          delayedReverse = null
          await wait
        }
        if (reverseStatus !== 200) return route.fulfill({ status: reverseStatus, json: { detail: 'Synthetic provider failure' } })
        return route.fulfill({ json: { ...body, address: '50 Địa chỉ mới, phường Mới', street_detail: '50 Địa chỉ mới',
          city: 'Hà Nội', district: 'Nam Từ Liêm', ward: 'phường Mới', location_verification_token: 'new-provider-fixture-proof' } })
      }
      if (url.pathname.endsWith('/address-search')) return route.fulfill({ json: searchResult })
      if (url.pathname.endsWith('/owner-confirmation')) {
        ownerRequests.push(body)
        if (ownerStatus !== 200) return route.fulfill({ status: ownerStatus, json: { detail: 'Synthetic owner confirmation refusal' } })
        return route.fulfill({ json: { latitude: body.latitude, longitude: body.longitude,
          location_verification_token: 'owner-confirmation-fixture-proof', verification_source: 'OWNER_CONFIRMED' } })
      }
      writes.push(route.request().method() + ' ' + url.pathname)
      return route.abort()
    })
    await page.goto(`${origin}/e2e/location-picker-harness.html?role=${role}`)
    const input = page.getByLabel('Địa chỉ chi tiết', { exact: true })
    const output = page.getByLabel('Kết quả địa chỉ')
    const gps = page.getByRole('button', { name: 'Dùng vị trí hiện tại' })
    const confirm = page.getByRole('checkbox', { name: /Tôi đã kiểm tra bản đồ/ })
    const value = async () => JSON.parse(await output.textContent())
    assert.equal(await page.evaluate(() => fixtureGps.length), 0, 'GPS must not run on mount')
    await gps.click()
    await page.evaluate(() => deliverNewestFixtureGps(21.0001, 105.8001))
    await page.getByText(/VIETMAP tìm thấy địa chỉ gần ghim/).waitFor()
    assert.equal(await input.inputValue(), '50 Địa chỉ mới')
    assert.equal((await value()).ward, 'phường Mới')
    assert.equal((await value()).latitude, 21.0001)
    assert.equal((await value()).longitude, 105.8001)
    assert.deepEqual(await page.evaluate(() => fixtureGps[0].options), { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 })
    await page.getByText(/Sai số ước tính ±15 m/).waitFor()
    const map = page.getByRole('region', { name: 'Bản đồ chọn vị trí' })
    const marker = map.locator('.commercialLocationMarker')
    await marker.waitFor()
    const [bounds, pinBounds] = await Promise.all([map.boundingBox(), marker.boundingBox()])
    assert(Math.abs(bounds.x + bounds.width / 2 - (pinBounds.x + pinBounds.width / 2)) < 4)
    assert(Math.abs(bounds.y + bounds.height / 2 - (pinBounds.y + pinBounds.height)) < 4)
    assert.equal(await confirm.isChecked(), false)
    await confirm.check()
    await input.fill('50 Địa chỉ mới, ngõ 2')
    assert.equal((await value()).proof, '', 'Address edit invalidates exact-location proof')
    assert.equal(await confirm.isChecked(), false)

    reverseStatus = 500
    await gps.click()
    await page.evaluate(() => deliverNewestFixtureGps(21.0002, 105.8002))
    await page.getByText(/Chưa tra được địa chỉ gần ghim/).waitFor()
    await page.getByText(/Địa chỉ chưa đồng bộ với ghim/).waitFor()
    assert.equal((await value()).latitude, 21.0002)
    assert.equal((await value()).longitude, 105.8002)
    assert.equal((await value()).proof, '')
    assert.equal(await input.inputValue(), '50 Địa chỉ mới, ngõ 2')
    await confirm.check()
    ownerStatus = 409
    await page.getByRole('button', { name: 'Xác nhận vị trí của tôi', exact: true }).click()
    await page.getByText(/Chưa xác nhận được vị trí. Hãy kiểm tra địa chỉ/).waitFor()
    assert.equal((await value()).proof, '')
    ownerStatus = 200
    await page.getByRole('button', { name: 'Xác nhận vị trí của tôi', exact: true }).click()
    await page.getByText(/Nguồn xác nhận vị trí: chính bạn/).waitFor()
    assert.equal((await value()).proof, 'owner-confirmation-fixture-proof')
    assert.equal((await value()).location_verification_confirmed, true)
    assert.equal(ownerRequests.at(-1).address, '50 Địa chỉ mới, ngõ 2, phường Mới')

    await gps.click()
    await page.evaluate(() => fixtureGps[2].deny({ code: 1 }))
    await page.getByText(/Bạn chưa cấp quyền vị trí/).waitFor()
    assert.equal(reverseRequests.length, 2, 'Denied GPS must not transmit coordinates')
    await gps.click()
    await page.evaluate(() => fixtureGps[3].deny({ code: 3 }))
    await page.getByText(/Đã hết thời gian chờ vị trí/).waitFor()
    assert.equal(reverseRequests.length, 2, 'Timed-out GPS must not transmit coordinates')

    // A result from an aborted older GPS request must not replace newer input.
    await gps.click()
    await input.fill('60 Địa chỉ do người dùng sửa')
    await gps.click()
    reverseStatus = 200
    await page.evaluate(() => deliverNewestFixtureGps(21.0003, 105.8003))
    await page.getByText(/VIETMAP tìm thấy địa chỉ gần ghim/).waitFor()
    await page.evaluate(() => fixtureGps[4].ok({ coords: { latitude: 22, longitude: 106, accuracy: 10 }, timestamp: Date.now() }))
    assert.equal((await value()).latitude, 21.0003)
    assert.equal(await input.inputValue(), '50 Địa chỉ mới')

    reverseStatus = 429
    await gps.click()
    await page.evaluate(() => deliverNewestFixtureGps(21.0004, 105.8004))
    await page.getByText(/Đã đạt giới hạn tìm kiếm/).waitFor()
    assert.equal((await value()).latitude, 21.0004)
    assert.equal((await value()).proof, '')

    const reverseCount = reverseRequests.length
    await gps.click()
    await page.evaluate(() => deliverNewestFixtureGps(21.0005, 105.8005, 15, 30000))
    await page.getByText(/thiết bị trả về vị trí cũ/i).waitFor()
    assert.equal((await value()).latitude, 21.0004)
    await gps.click()
    await page.evaluate(() => deliverNewestFixtureGps(21.0006, 105.8006, 200))
    await page.getByText(/Độ chính xác thiết bị chưa đủ/).waitFor()
    assert.equal((await value()).latitude, 21.0006)
    assert.equal(reverseRequests.length, reverseCount, 'Stale and low-accuracy GPS must not send a reverse request')
    assert(await confirm.isDisabled())
    assert(await page.getByRole('button', { name: 'Tra địa chỉ từ ghim' }).isDisabled())

    reverseStatus = 200
    let releaseReverse
    delayedReverse = new Promise(resolve => { releaseReverse = resolve })
    const staleReverse = page.waitForRequest(request => request.url().endsWith('/address-reverse'))
    await gps.click()
    await page.evaluate(() => deliverNewestFixtureGps(21.0007, 105.8007))
    await staleReverse
    await input.fill('60 Địa chỉ sửa trong khi đang tra')
    releaseReverse()
    assert.equal(await input.inputValue(), '60 Địa chỉ sửa trong khi đang tra')
    assert.equal((await value()).proof, '')
    await page.getByRole('button', { name: 'Tra địa chỉ từ ghim' }).click()
    await page.getByText(/VIETMAP tìm thấy địa chỉ gần ghim/).waitFor()
    assert.equal((await value()).latitude, 21.0007)

    searchResult = null
    await page.getByRole('button', { name: 'Tìm địa chỉ', exact: true }).click()
    await page.getByText(/Không xác định được địa chỉ lúc này/).waitFor()
    assert.equal(await input.count(), 1, 'Malformed provider data must not blank the form')
    for (const width of [360, 390, 768, 1024, 1440, 1920]) {
      await page.setViewportSize({ width, height: 900 })
      const bounds = await confirm.evaluate(node => ({ width: node.getBoundingClientRect().width,
        height: node.getBoundingClientRect().height, viewport: innerWidth, scrollWidth: document.documentElement.scrollWidth }))
      assert(bounds.width >= 15 && bounds.width <= 30 && bounds.height >= 15 && bounds.height <= 30,
        `Checkbox must remain a checkbox at ${width}px: ${JSON.stringify(bounds)}`)
      assert(bounds.scrollWidth <= width + 1, `Location picker overflow at ${width}px`)
    }
    await page.setViewportSize({ width: 390, height: 844 })
    await page.screenshot({ path: path.join(outputDirectory, `${role.toLowerCase()}-location-mobile.png`), fullPage: true })
    assert.deepEqual(writes, [])
    assert.deepEqual(pageErrors, [])
    records.push({ role, status: 'PASS_SCOPED_MOCK_UI', reverseRequests: reverseRequests.length,
      ownerRequests: ownerRequests.length, noAutomaticGps: true, staleGpsIgnored: true,
      deniedAndTimedOutGpsDoNotTransmit: true, pinRetainedOnProviderFailure: true,
      malformedSearchKeepsForm: true, responsive: [360, 390, 768, 1024, 1440, 1920], pageErrors, unintendedWrites: writes })
    const ownerCount=ownerRequests.length
    await page.goto(`${origin}/e2e/location-picker-harness.html?role=${role}&guarded=1`)
    await page.getByText(/Môi trường hiện tại chưa mở xác nhận vị trí tự phục vụ/).waitFor()
    assert(await page.getByRole('button',{name:'Xác nhận vị trí của tôi',exact:true}).isDisabled())
    assert.equal(ownerRequests.length,ownerCount,'Guarded profile must not attempt the new owner writer')
    await page.close()
  }
  await fs.writeFile(path.join(outputDirectory, 'location-ui-results.json'), JSON.stringify({
    environment: 'Loopback Vite TEST with synthetic provider/GPS/owner-proof routes; no real Backend/provider', records,
    limitations: ['UI fixture only; server ownership, signed-proof replay, PostgreSQL and real device permissions need separate evidence.'],
  }, null, 2))
  console.log('PASS Customer/Seller GPS address replacement, proof invalidation, manual confirmation, faults/race and responsive checkbox')
} finally {
  await browser.close()
}
