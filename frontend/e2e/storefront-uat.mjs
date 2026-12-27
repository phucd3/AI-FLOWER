// Run against a loopback storefront served with VITE_COMMERCIAL_LIVE=true.
// All signed-in actions are synthetic browser fixtures, with no TEST writes.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright'

const origin = process.env.STOREFRONT_UAT_ORIGIN || 'http://localhost:4181'
const output = process.env.STOREFRONT_UAT_OUTPUT || 'output/storefront-uat'
const variant = (id, name, price, stock_quantity) => ({
  id, name, price, stock_quantity, availability_type: 'IN_STOCK', is_active: true,
})
const products = [
  { id: 1, name: 'Bó hồng thử nghiệm', flower_type: 'Hồng', color: 'Đỏ', material_type: 'FRESH',
    variants: [variant(11, 'Hồng đỏ 9 bông', 140000, 3), variant(12, 'Hồng đỏ 12 bông', 190000, 5), variant(13, 'Đã hết', 220000, 0)] },
  { id: 2, name: 'Bó hoa tulip thử nghiệm có tên dài', flower_type: 'Tulip', color: 'Hồng', material_type: 'WAX',
    variants: [variant(21, 'Tulip hồng', 84000, 3)] },
].map(p => ({ ...p, shop_name: 'Cửa hàng thử nghiệm', description: 'Mô tả fixture chung.', occasion: 'Sinh nhật', image_url: p.id === 1 ? '/academic/catalog/rose.webp' : '/academic/catalog/tulip.webp', shop_id: 1 }))
const results = []
let browser
try {
  await mkdir(output, { recursive: true })
  browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE_PATH || undefined })
  for (const [width, height] of [[360, 800], [390, 844], [768, 1024], [1280, 720], [1440, 900], [1920, 1080]]) {
    const context = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce' })
    const page = await context.newPage()
    page.setDefaultTimeout(12000)
    const writes = []
    const pageErrors = []
    let cartItems = []
    let readOnly = false
    let rejectCart = false
    page.on('pageerror', error => pageErrors.push(error.name))
    await context.route('**/*', async route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) return route.abort()
      const path = url.pathname.replace(/^\/api\/v1/, '')
      if (path === url.pathname) return route.continue()
      if (path === '/auth/me') return route.fulfill({ json: { id: 9001, full_name: 'Customer TEST', role: 'CUSTOMER' } })
      if (path === '/storefront-mode') return route.fulfill({ json: {
        demo_read_only: readOnly, academic_test: true, operations: { operational_guard: true, cod_checkout: false },
      } })
      if (path === '/products') return route.fulfill({ json: products })
      if (path === '/cart') return route.fulfill({ json: { items: cartItems } })
      if (path === '/cart/items' && route.request().method() === 'POST') {
        const payload = route.request().postDataJSON()
        writes.push(payload)
        if (rejectCart) return route.fulfill({ status: 409, json: { detail: 'TEST stock changed' } })
        assert.equal(payload.product_id, 1)
        assert.equal(payload.variant_id, 11)
        cartItems = [{ id: 101, product_id: 1, variant_id: 11, variant_name: 'Hồng đỏ 9 bông', name: products[0].name,
          quantity: payload.quantity + (cartItems[0]?.quantity || 0), unit_price: 140000, stock_quantity: 3, options: [], availability_type: 'IN_STOCK' }]
        return route.fulfill({ json: { cart_item_id: 101 } })
      }
      if (path === '/notifications/delivery-incidents') return route.fulfill({ json: [{
        id: 'fixture-1', title: 'Thông báo dài '.repeat(17), detail: 'NoBreakTEST'.repeat(18),
        to: '/profile', status: 'DELIVERED', kind: 'order', at: '2026-12-27T05:00:00Z',
      }] })
      return route.fulfill({ json: [] })
    })

    await page.goto(origin)
    const first = page.locator('.productCard').filter({ has: page.getByText(products[0].name, { exact: true }) })
    const second = page.locator('.productCard').filter({ has: page.getByText(products[1].name, { exact: true }) })
    await page.getByText('Học thuật · COD chưa mở', { exact: true }).waitFor()
    await first.getByText('Hồng · Đỏ', { exact: true }).waitFor()
    assert.equal(await page.getByText('Mô tả fixture chung.', { exact: true }).count(), 0)
    const add = first.getByRole('button', { name: 'Thêm vào giỏ' })
    const size = first.getByRole('textbox', { name: /Số lượng/ })
    const selection = first.getByRole('combobox', { name: /Chọn mẫu/ })
    const layout = await page.evaluate(() => {
      const cards = [...document.querySelectorAll('.productCard')].slice(0, 2)
      const top = (selector, parent) => parent.querySelector(selector).getBoundingClientRect().top
      return {
        overflow: document.documentElement.scrollWidth > innerWidth,
        heightDifference: Math.abs(cards[0].clientHeight - cards[1].clientHeight),
        priceOffset: Math.abs((top('.cardBottom strong', cards[0]) - cards[0].getBoundingClientRect().top) -
          (top('.cardBottom strong', cards[1]) - cards[1].getBoundingClientRect().top)),
        ctaOffset: Math.abs((top('.productQuickButton', cards[0]) - cards[0].getBoundingClientRect().top) -
          (top('.productQuickButton', cards[1]) - cards[1].getBoundingClientRect().top)),
      }
    })
    assert.equal(layout.overflow, false)
    assert(layout.heightDifference <= 2 && layout.priceOffset <= 2 && layout.ctaOffset <= 2, JSON.stringify(layout))
    await first.getByRole('link', { name: 'Xem chi tiết và chọn mẫu ' + products[0].name }).waitFor()
    assert.equal(await selection.getByRole('option', { name: /Đã hết/ }).count(), 0)
    await add.click()
    await first.getByRole('alert').filter({ hasText: 'Hãy chọn một mẫu còn có thể đặt.' }).waitFor()
    await selection.selectOption('11')
    for (const invalid of ['0', '1e1', '1,2', ' 2', '2147483648']) {
      await size.fill(invalid)
      await add.click()
      await first.getByRole('alert').filter({ hasText: /Số lượng phải là số nguyên dương/ }).waitFor()
    }
    await size.fill('4')
    await add.click()
    await first.getByRole('alert').filter({ hasText: /Số lượng vượt mức/ }).waitFor()
    assert.equal(writes.length, 0)

    await size.fill('2')
    await add.dblclick()
    await first.locator('.productQuickFeedback').filter({ hasText: 'Đã thêm vào giỏ.' }).waitFor()
    assert.equal(writes.length, 1)
    assert.deepEqual(writes[0], { product_id: 1, variant_id: 11, quantity: 2, option_ids: [] })
    await page.locator('.cartAction').getByText('2', { exact: true }).waitFor()
    await add.click()
    await first.getByRole('alert').filter({ hasText: /Số lượng vượt mức/ }).waitFor()
    assert.equal(writes.length, 1)
    rejectCart = true
    await size.fill('1')
    await add.click()
    await first.getByRole('alert').filter({ hasText: /Mẫu hoặc số lượng vừa thay đổi/ }).waitFor()
    assert.equal(writes.length, 2)
    await page.locator('.cartAction').getByText('2', { exact: true }).waitFor()
    await second.locator('.productQuickButton').waitFor()
    const toast = page.getByRole('button', { name: 'Đóng thông báo' })
    if (await toast.count()) await toast.first().click()
    await toast.first().waitFor({ state: 'detached' })
    await first.scrollIntoViewIfNeeded()
    await page.screenshot({ path: join(output, `catalog-${width}.png`) })

    const bell = page.getByRole('button', { name: /^Thông báo,/ })
    await bell.click()
    const panel = page.locator('#notification-panel')
    const clear = panel.getByRole('button', { name: 'Đánh dấu tất cả đã xem' })
    const refresh = panel.getByRole('button', { name: 'Làm mới thông báo' })
    await clear.waitFor()
    const bounds = await panel.evaluate(element => {
      const box = element.getBoundingClientRect()
      const header = element.querySelector('.notificationHead')
      const mark = header.querySelector('.notificationMarkAll').getBoundingClientRect()
      const icon = header.querySelector('.notificationGhost').getBoundingClientRect()
      return { left: box.left, right: box.right, top: box.top, bottom: box.bottom, markBelow: mark.top >= icon.bottom,
        overflow: element.scrollWidth > element.clientWidth + 1, viewportWidth: innerWidth, viewportHeight: innerHeight }
    })
    assert(bounds.left >= 0 && bounds.right <= width && bounds.top >= 0 && bounds.bottom <= height, JSON.stringify(bounds))
    assert(bounds.markBelow && !bounds.overflow, JSON.stringify(bounds))
    await refresh.waitFor()
    await page.screenshot({ path: join(output, `notification-${width}.png`) })
    await clear.click()
    await panel.getByText('Bạn đã xem hết thông báo').waitFor()
    assert.equal(await panel.locator('.isNew').count(), 0)
    await page.keyboard.press('Escape')
    await panel.waitFor({ state: 'hidden' })
    assert.equal(await page.locator('.notificationTrigger').evaluate(node => document.activeElement === node), true)

    await page.goto(origin + '/ai')
    const heading = page.getByRole('heading', { name: 'Bạn đang tìm hoa gì?' })
    const composer = page.getByRole('textbox', { name: 'Mô tả hoa muốn tìm' })
    await heading.waitFor()
    await composer.waitFor()
    const assistant = await page.evaluate(() => {
      const pick = selector => document.querySelector(selector)
      const head = pick('.assistantWelcome h2').getBoundingClientRect()
      const body = pick('.chatBody')
      const area = body.getBoundingClientRect()
      const input = pick('.chatInput').getBoundingClientRect()
      return { visible: head.top >= area.top && head.bottom < area.bottom && input.bottom <= innerHeight,
        separate: input.top >= area.bottom && getComputedStyle(body).overflowY === 'auto',
        overflow: document.documentElement.scrollWidth > innerWidth }
    })
    assert(assistant.visible && assistant.separate && !assistant.overflow, JSON.stringify(assistant))
    await page.screenshot({ path: join(output, `assistant-${width}.png`) })

    readOnly = true
    await page.goto(origin)
    await page.getByText('Trình diễn · Chỉ xem', { exact: true }).waitFor()
    assert.equal(await page.locator('.productQuickButton').count(), 0)
    assert.deepEqual(pageErrors, [])
    results.push({ width, height, layout, bounds, assistant, mockCartAttempts: writes.length, mockCartSuccessfulWrites: 1 })
    await context.close()
  }
  await writeFile(join(output, 'results.json'), JSON.stringify({ scope: 'SYNTHETIC_BROWSER_FIXTURES', status: 'PASS', results }, null, 2))
  console.log('Storefront UAT browser regression PASS at 360, 390, 768, 1280, 1440 and 1920px.')
} finally {
  await browser?.close()
}
