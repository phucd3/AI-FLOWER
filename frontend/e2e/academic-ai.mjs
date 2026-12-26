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
    const imageFixture = async detailed => page.evaluate(detailed => {
      const canvas = document.createElement('canvas')
      const size = detailed ? 96 : 32
      canvas.width = canvas.height = size
      const ctx = canvas.getContext('2d')
      ctx.fillStyle = '#d52232'
      ctx.fillRect(0, 0, size, size)
      if (detailed) {
        ctx.fillStyle = '#a21828'
        for (let x = 8; x < size; x += 16) ctx.fillRect(x, 0, 7, size)
      }
      return canvas.toDataURL('image/png').split(',')[1]
    }, detailed)
    const analyzeImage = async detailed => {
      await page.locator('input[type="file"]').setInputFiles({
        name: 'red-fixture.png', mimeType: 'image/png', buffer: Buffer.from(await imageFixture(detailed), 'base64'),
      })
      const [response] = await Promise.all([
        page.waitForResponse(item => item.url().endsWith('/api/v1/ai/image-search')),
        page.getByRole('button', { name: 'Phân tích ảnh' }).click(),
      ])
      assert.equal(response.status(), 200)
      return response.json()
    }
    const lowQuality = await analyzeImage(false)
    assert.equal(lowQuality.retrieval_mode, 'image_quality')
    assert.deepEqual(lowQuality.products, [])
    // An unreviewed image must not produce catalog matches based on color alone.
    const unreviewed = await analyzeImage(true)
    assert.equal(unreviewed.retrieval_mode, 'image_domain_unavailable')
    assert.equal(unreviewed.vision_status, 'AMBIGUOUS')
    assert.equal(unreviewed.vision_reason, 'domain_classifier_unavailable')
    assert.deepEqual(unreviewed.products, [])
    await page.getByText(/Chưa đủ bằng chứng để xác định sản phẩm từ ảnh này/).waitFor()
    await input.fill('Giao trước 17h được không?')
    await input.press('Enter')
    await page.getByText(/chưa thể xác nhận giao trước giờ/).waitFor()
    await context.close()
    console.log(`PASS AI Assistant at ${width}px with text fallback, image rejection and delivery clarification`)
  }
} catch (error) {
  await startup?.save(screenshotsDir, 'academic-ai-startup-failure.json').catch(() => {})
  throw error
} finally {
  await browser.close()
}
