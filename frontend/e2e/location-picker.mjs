import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const executablePath = process.argv[2]
if (!executablePath) throw new Error('Pass a local Chromium or Chrome executable path')
const origin = 'http://127.0.0.1:5174'
const browser = await chromium.launch({ executablePath, args: ['--no-proxy-server'] })
try {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
  await page.route('https://tile.openstreetmap.org/**', route => route.abort())
  await page.route('https://tiles.openfreemap.org/**', route => route.abort())
  await page.route('**/api/v1/locations/address-search', route => route.fulfill({
    json: [{ ref_id: 'auto:fixture', label: '48 Ngọc Trục, Đại Mỗ, Hà Nội' }],
  }))
  await page.route('**/api/v1/locations/address-place', route => route.fulfill({
    json: { address: 'phường Đại Mỗ', street_detail: '', ward: 'phường Đại Mỗ', city: 'Hà Nội', district: 'Nam Từ Liêm', latitude: 21.0, longitude: 105.8,
      location_verification_token: null },
  }))
  await page.route('**/api/v1/locations/address-reverse', route => route.fulfill({
    json: { address: '50 Ngọc Trục, phường Đại Mỗ', street_detail: '50 Ngọc Trục', ward: 'phường Đại Mỗ', city: 'Hà Nội', district: 'Nam Từ Liêm',
      ...route.request().postDataJSON(),
      location_verification_token: 'fixture-reverse-proof' },
  }))
  await page.goto(origin + '/e2e/location-picker-harness.html')
  const input = page.getByLabel('Địa chỉ chi tiết')
  await input.fill('48 Ngọc Trục, Đại Mỗ, Hà Nội, Phường Đại Mỗ, Thành phố Hà Nội')
  await page.getByRole('button', { name: 'Tìm địa chỉ' }).click()
  await page.getByRole('button', { name: /48 Ngọc Trục, Đại Mỗ, Hà Nội/ }).click()
  await page.getByRole('region', { name: 'Bản đồ chọn vị trí' }).waitFor()
  await page.getByRole('alert').filter({ hasText: 'Không tải được lớp bản đồ' }).waitFor()
  const output = page.getByLabel('Kết quả địa chỉ')
  assert.equal(await input.inputValue(), '48 Ngọc Trục')
  assert.equal(await page.getByLabel('Phường / xã').inputValue(), 'phường Đại Mỗ')
  const confirmPin = page.getByRole('checkbox', { name: /Tôi đã kiểm tra bản đồ và xác nhận ghim này đúng điểm nhận\/giao hàng/ })
  await confirmPin.waitFor()
  assert.equal(await confirmPin.isChecked(), false)
  assert.doesNotMatch(await output.textContent(), /fixture-reverse-proof/)
  const map = page.locator('.commercialLocationMap')
  for (const width of [360, 390, 768, 1024, 1440, 1920]) {
    await page.setViewportSize({ width, height: 900 })
    const dimensions = await map.evaluate(element => ({ width: element.clientWidth, height: element.getBoundingClientRect().height,
      scrollWidth: document.documentElement.scrollWidth, viewport: innerWidth,
      offenders: [...document.querySelectorAll('body *')].filter(node => {
        const rect = node.getBoundingClientRect()
        return rect.width > 0 && (rect.left < -1 || rect.right > innerWidth + 1)
      }).slice(0, 8).map(node => ({ tag: node.tagName, className: String(node.className || ''),
        width: Math.round(node.getBoundingClientRect().width), left: Math.round(node.getBoundingClientRect().left),
        right: Math.round(node.getBoundingClientRect().right) })) }))
    assert(dimensions.width > 0 && dimensions.height >= 230, `map layout collapsed at ${width}px`)
    assert(dimensions.scrollWidth <= dimensions.viewport + 1,
      `map overflows viewport at ${width}px: ${JSON.stringify(dimensions.offenders)}`)
  }
  await page.getByRole('button', { name: 'Đặt ghim tại tâm bản đồ' }).click()
  await page.getByText(/VIETMAP tìm thấy địa chỉ gần ghim/).waitFor()
  assert.match(await output.textContent(), /fixture-reverse-proof/,
    'moving the map pin should reverse-geocode and refresh the proof')
  assert.equal(await confirmPin.isChecked(), false,
    'a moved pin requires the user to confirm the new address')
  await page.context().grantPermissions(['geolocation'], { origin })
  await page.context().setGeolocation({ latitude: 21.0001, longitude: 105.8001, accuracy: 15 })
  await page.getByRole('button', { name: 'Dùng vị trí hiện tại' }).click()
  await page.getByText(/VIETMAP tìm thấy địa chỉ gần ghim/).waitFor()
  assert.match(await output.textContent(), /fixture-reverse-proof/)
  assert.equal(await confirmPin.isChecked(), false)
  assert.equal(await input.inputValue(), '50 Ngọc Trục')
  await input.fill('48 Ngọc Trục')
  assert.doesNotMatch(await output.textContent(), /fixture-reverse-proof/)
  await confirmPin.check()
  await page.getByRole('button', { name: 'Lưu fixture' }).click()
  await page.reload()
  await page.locator('.commercialLocationStatus').getByText('48 Ngọc Trục, phường Đại Mỗ, Hà Nội', { exact: true }).waitFor()
  assert.equal(await input.inputValue(), '48 Ngọc Trục')
  await page.getByRole('button', { name: 'Tra địa chỉ từ ghim' }).click()
  await page.getByText(/VIETMAP tìm thấy địa chỉ gần ghim/).waitFor()
  await confirmPin.check()
  await input.fill('48 Ngọc Trục, ngách 3')
  assert.doesNotMatch(await output.textContent(), /fixture-reverse-proof/)
  assert.equal(await confirmPin.isChecked(), false)
  await confirmPin.check()
  await page.getByRole('button', { name: 'Lưu fixture' }).click()
  await page.reload()
  await page.locator('.commercialLocationStatus').getByText('48 Ngọc Trục, ngách 3, phường Đại Mỗ, Hà Nội', { exact: true }).waitFor()
  console.log('PASS ward-only autocomplete, map pin and GPS, delivery detail edit, save/reload, tile recovery and responsive layout')
} finally {
  await browser.close()
}
