import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { observeBrowserStartup } from './browser-diagnostics.mjs'

const [, , port, executablePath, screenshotsDir] = process.argv
const fixture = JSON.parse(await new Promise(resolve => {
  let input = ''
  process.stdin.setEncoding('utf8').on('data', chunk => { input += chunk })
  process.stdin.on('end', () => resolve(input))
}))
const origin = 'https://www.academic.test'
const browser = await chromium.launch({
  executablePath,
  args: ['--no-proxy-server', `--host-resolver-rules=MAP www.academic.test 127.0.0.1:${port}`],
})
let startup

try {
  for (const width of [1440, 390]) {
    const context = await browser.newContext({
      ignoreHTTPSErrors: true, viewport: { width, height: width === 390 ? 844 : 980 },
    })
    const page = await context.newPage()
    startup = observeBrowserStartup(page, Object.values(fixture))
    await page.goto(origin + '/login')
    await page.locator('input[type=email]').fill('academic-customer@example.com')
    await page.locator('input[type=password]').fill(fixture.customer)
    const [login] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/auth/login') && response.request().method() === 'POST'),
      page.locator('form button.authSubmit').click(),
    ])
    assert.equal(login.status(), 204)
    await page.goto(origin + '/ai')
    await page.getByRole('heading', { name: 'Trợ lý chọn hoa' }).waitFor()
    const input = page.getByRole('textbox', { name: 'Mô tả hoa muốn tìm' })
    await input.fill('Tìm hoa hồng')
    const [search] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/v1/ai/search')),
      page.getByRole('button', { name: 'Gửi câu hỏi' }).click(),
    ])
    assert.equal(search.status(), 200)
    const result = await search.json()
    assert.equal(result.retrieval_mode, 'deterministic_fallback')
    assert.ok(result.products.length > 0)
    await page.getByText('Tìm kiếm theo từ khóa và bộ lọc').waitFor()
    await page.locator('.chatProduct img[src="/academic/catalog/rose.webp"]').first().waitFor()
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    assert.equal(await page.locator('.fullChat .chatBody').evaluate(body => getComputedStyle(body).maxHeight), 'none')
    await page.locator('.chatProduct').first().scrollIntoViewIfNeeded()
    await page.screenshot({ path: `${screenshotsDir}/AI_ASSISTANT_${width}.png`, fullPage: true })
    const redPng = await page.evaluate(() => {
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 32
      const ctx = canvas.getContext('2d')
      ctx.fillStyle = '#d52232'
      ctx.fillRect(0, 0, 32, 32)
      return canvas.toDataURL('image/png').split(',')[1]
    })
    await page.locator('input[type="file"]').setInputFiles({
      name: 'red-fixture.png', mimeType: 'image/png', buffer: Buffer.from(redPng, 'base64'),
    })
    const [palette] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/v1/ai/image-search')),
      page.getByRole('button', { name: 'Phân tích ảnh' }).click(),
    ])
    assert.equal(palette.status(), 200)
    const paletteResult = await palette.json()
    assert.equal(paletteResult.retrieval_mode, 'color_fallback')
    assert.deepEqual(paletteResult.products.map(product => product.name), ['Bó hồng Academic'])
    await page.getByText('Gợi ý theo tông màu ảnh').waitFor()
    await input.fill('Giao trước 17h được không?')
    await input.press('Enter')
    await page.getByText(/chưa thể xác nhận giao trước giờ/).waitFor()
    await context.close()
    console.log(`PASS AI Assistant at ${width}px with real local catalog, transparent fallback and delivery clarification`)
  }
} catch (error) {
  await startup?.save(screenshotsDir, 'academic-ai-startup-failure.json').catch(() => {})
  throw error
} finally {
  await browser.close()
}
