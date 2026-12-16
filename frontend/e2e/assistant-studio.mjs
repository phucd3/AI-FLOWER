import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { chromium } from 'playwright'

const [origin = 'http://127.0.0.1:5239', out = '../output/marketplace-upgrade/assistant-studio'] = process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/u.test(origin), 'Loopback TEST only')
await fs.mkdir(out, { recursive: true })
const catalog = JSON.parse(await fs.readFile('C:/AI-FLOWER.tmp/live-ux-ai-upgrade/catalog-image-manifest.json', 'utf8'))
const names = ['Sắc hồng dịu dàng', 'Một thoáng Sofia', 'Lời thương gửi nắng']
const products = names.map((name, i) => ({ id: i + 1, name: name + ' · mẫu tổng hợp TEST', shop_name: 'Vườn hoa TEST',
  base_price: 390000 + i * 60000, price: 390000 + i * 60000, image_url: `/fixture-photo-${i}.jpg`, variants: [],
  eligible_to_order: false, eligibility_status: 'UNVERIFIED', eligibility_message: 'Chọn biến thể và ngày giao tại trang chi tiết.',
  review_count: 0, sold_quantity_status: 'UNKNOWN' }))
products[0].variants = [{ id: 11, name: 'Biến thể đã rõ tồn', price: 390000, stock_quantity: 0, availability_type: 'IN_STOCK' },
  { id: 12, name: 'Biến thể chưa rõ tồn', price: 390000, stock_quantity: null, availability_type: 'IN_STOCK' }]
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' })
const cases = []
try {
  for (const mode of ['full', 'widget']) for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 1000 }, reducedMotion: 'reduce' })
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin !== origin) return route.abort()
      if (url.pathname.startsWith('/fixture-photo-')) {
        const i = Number(url.pathname.match(/\d+/u)[0])
        return route.fulfill({ path: path.join('C:/AI-FLOWER.tmp/live-ux-ai-upgrade/catalog-images', catalog[i].file) })
      }
      if (!url.pathname.startsWith('/api/')) return route.continue()
      const p = url.pathname
      if (p.endsWith('/auth/me')) return route.fulfill({ json: { id: 3, role: 'CUSTOMER', full_name: 'Khách TEST' } })
      if (p.endsWith('/cart')) return route.fulfill({ json: { items: [] } })
      if (p.endsWith('/storefront-mode')) return route.fulfill({ json: { demo_read_only: false, operations: {} } })
      if (p.endsWith('/ai/capabilities')) return route.fulfill({ json: { local_visual_search: { enabled: false } } })
      if (p.endsWith('/ai/search')) return route.fulfill({ json: { reply: 'Mình chọn vài mẫu có tông màu nhẹ nhàng để bạn tham khảo. Hãy mở chi tiết để chọn biến thể và kiểm tra ngày giao nhé.', products, retrieval_mode: 'deterministic_fallback', suggestions: [] } })
      return route.fulfill({ json: [] })
    })
    await page.goto(origin + '/e2e/assistant-layout-harness.html?mode=' + mode)
    if (mode === 'widget') await page.getByRole('button', { name: 'Mở trợ lý AI', exact: true }).click()
    await page.getByRole('heading', { name: /Hoa đẹp cho/u }).waitFor()
    assert.equal(await page.locator('.assistantPromptGrid button').count(), 4)
    const typography = await page.locator('.assistantWelcomeAccent').evaluate(element => ({ font: getComputedStyle(element).fontFamily, style: getComputedStyle(element).fontStyle, spacing: getComputedStyle(element).letterSpacing, text: element.textContent }))
    assert(typography.font.includes('Segoe UI') && typography.style === 'normal' && typography.spacing === 'normal')
    assert.equal(typography.text, 'điều bạn muốn nói.')
    assert.equal(typography.text.normalize('NFC'), typography.text)
    await page.locator('.assistantWelcome h2').screenshot({ path: path.join(out, `${mode}-vietnamese-title-${width}.png`) })
    await page.screenshot({ path: path.join(out, `${mode}-welcome-${width}.png`), fullPage: true })
    const textarea = page.getByRole('textbox', { name: 'Mô tả hoa muốn tìm' })
    await textarea.fill('Tặng mẹ một bó hoa thật dịu dàng.\nNgân sách khoảng 500.000 đồng.\nMình thích tông hồng và trắng.')
    assert((await textarea.boundingBox()).height > 45, 'Textarea grows for multiple lines')
    await page.getByRole('button', { name: 'Gửi câu hỏi', exact: true }).click()
    await page.locator('.chatProduct').first().waitFor()
    assert.equal(await page.locator('.chatProduct').getByText(/Hết hàng/u).count(), 0, 'Unknown stock cannot be labelled out of stock')
    assert.equal(await page.locator('.chatProduct').getByText(/theo API/u).count(), 0, 'Customer copy avoids implementation labels')
    const geometry = await page.locator('.assistant-ui').evaluate(node => {
      const body = node.querySelector('.chatBody').getBoundingClientRect(), composer = node.querySelector('.assistantComposer').getBoundingClientRect()
      return { bodyBottom: body.bottom, composerTop: composer.top, overflow: document.documentElement.scrollWidth > innerWidth + 1,
        bodyFont: getComputedStyle(node).fontFamily, inputHeight: node.querySelector('textarea').getBoundingClientRect().height }
    })
    assert(geometry.bodyBottom <= geometry.composerTop + 1 && !geometry.overflow)
    assert(geometry.bodyFont.includes('Segoe UI'))
    await page.screenshot({ path: path.join(out, `${mode}-products-${width}.png`), fullPage: true })
    assert.deepEqual(errors, [])
    cases.push({ mode, width, geometry, pageErrors: errors })
    await page.close()
  }
  await fs.writeFile(path.join(out, 'results.json'), JSON.stringify({ scope: 'Actual shared UI, synthetic intercepted API responses and licensed public catalogue photos. Visual/layout qualification only; actual model/API tests are separate.', status: 'PASS', cases }, null, 2))
  console.log('PASS studio welcome, prompts, growing composer and product layouts at mobile/desktop')
} finally { await browser.close() }
