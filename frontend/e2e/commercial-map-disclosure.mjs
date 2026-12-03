import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const [executablePath, defaultOrigin, configuredOrigin] = process.argv.slice(2)
assert(executablePath && defaultOrigin && configuredOrigin, 'Pass Chromium and both local Vite origins')
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4cOIMAAUwAoVf9Uo9AAAAAElFTkSuQmCC', 'base64')
const fallbackHost = 'tiles.openfreemap.org'
const primaryHost = 'maps.vietmap.vn'
const osmHost = 'tile.openstreetmap.org'
// Deliberately omit source attribution. The application must always display the fallback credit.
const style = {
  version: 8,
  sources: { fixture: { type: 'raster', tiles: ['https://tiles.openfreemap.org/fixture/{z}/{x}/{y}.png'], tileSize: 256 } },
  layers: [{ id: 'fixture', type: 'raster', source: 'fixture' }],
}

const browser = await chromium.launch({ executablePath, args: ['--no-proxy-server', '--enable-unsafe-swiftshader'] })
try {
  for (const mode of ['default', 'configured', 'fallback']) {
    const origin = mode === 'default' ? defaultOrigin : configuredOrigin
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
    const providerRequests = new Set()
    let reverse = 0
    await page.addInitScript(() => {
      navigator.geolocation.getCurrentPosition = (_, deny) => deny({ code: 1 })
    })
    await page.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin === origin) {
        if (url.pathname.endsWith('/locations/address-reverse')) {
          reverse += 1
          return route.fulfill({ json: { address: 'Fixture, Hà Nội', city: 'Hà Nội', street_detail: 'Fixture',
            ...route.request().postDataJSON(), location_verification_token: 'mock-pin' } })
        }
        return route.continue()
      }
      if (![primaryHost, osmHost, fallbackHost].includes(url.hostname)) return route.abort()
      providerRequests.add(url.hostname)
      const headers = { 'Access-Control-Allow-Origin': '*' }
      if (mode === 'fallback' && url.hostname === primaryHost) return route.abort()
      if (url.hostname === fallbackHost && url.pathname === '/styles/liberty') return route.fulfill({ json: style, headers })
      return route.fulfill({ body: png, contentType: 'image/png', headers })
    })
    page.on('pageerror', error => console.error('Fixture browser error:', error.message))
    await page.goto(origin + '/e2e/location-picker-harness.html')
    await page.getByRole('button', { name: 'Chọn vị trí trên bản đồ' }).click()
    const map = page.locator('.commercialLocationMap')
    await page.locator('.commercialLocationMap[data-map-state="ready"]').waitFor({ timeout: 20000 })
      .catch(async error => {
        const mapState = await map.getAttribute('data-map-state', { timeout: 1500 }).catch(() => 'missing')
        throw new Error(`${mode}: map state ${mapState}, provider hosts ${[...providerRequests].join(', ')}`, { cause: error })
      })
    const attribution = map.locator('.leaflet-control-attribution')
    if (mode === 'fallback') {
      await attribution.getByRole('link', { name: 'OpenFreeMap' }).waitFor({ timeout: 5000 })
      assert.match(await attribution.textContent(), /OpenMapTiles/)
      assert.match(await attribution.textContent(), /OpenStreetMap/)
      assert.doesNotMatch(await attribution.textContent(), /VIETMAP/)
      assert.equal(await map.getAttribute('data-map-source'), 'openfreemap')
      assert.deepEqual(providerRequests, new Set([primaryHost, fallbackHost]))
    } else {
      assert.match(await attribution.textContent(), mode === 'default' ? /OpenStreetMap/ : /VIETMAP/)
      assert.equal(await map.getAttribute('data-map-source'), 'raster')
      assert.deepEqual(providerRequests, new Set([mode === 'default' ? osmHost : primaryHost]))
    }
    await page.getByRole('button', { name: 'Dùng vị trí hiện tại' }).click()
    await page.getByText(/Bạn chưa cấp quyền vị trí/).waitFor()
    assert.equal(reverse, 0, 'GPS refusal must not send coordinates')
    await page.getByRole('button', { name: 'Đặt ghim tại tâm bản đồ' }).click()
    await page.getByText(/VIETMAP tìm thấy địa chỉ gần ghim/).waitFor()
    assert.equal(reverse, 1)
    await page.close()
    console.log('PASS mock tiles, credit, optional GPS and manual pin:', mode)
  }
} finally {
  await browser.close()
}
