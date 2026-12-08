import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'

// Synthetic TEST fixtures only: exercises the rendered UI, never a LIVE write.
const product = { id: 101, name: 'Bó hồng TEST', shop_id: 51, shop_name: 'Vườn TEST',
  description: 'Fixture kiểm thử giao diện', occasion: 'Sinh nhật', base_price: 300000,
  sold_quantity: 17, review_count: 0, options: [], image_urls: [], variants: [
    { id: 1, name: 'Mẫu lớn', price: 400000, stock_quantity: 3, is_active: true, availability_type: 'IN_STOCK', sold_quantity: 12 },
    { id: 2, name: 'Mẫu nhỏ', price: 300000, stock_quantity: 3, is_active: true, availability_type: 'IN_STOCK', sold_quantity: 5 },
  ] }
const products = [product, { ...product, id: 102, name: 'Chưa bán TEST', sold_quantity: 0 },
  { ...product, id: 103, name: 'Chưa xác minh TEST', sold_quantity: undefined }]
const delay = ms => new Promise(resolve => setTimeout(resolve, ms))

export async function verifyCatalogSearch(browser, origin, directory) {
  if (directory) await mkdir(directory, { recursive: true })
  const proof = []
  for (const width of [390, 768, 1440]) {
    const context = await browser.newContext({ viewport: { width, height: 920 } })
    try {
      const page = await context.newPage()
      const errors = [], queries = [], sorts = []
      page.on('pageerror', error => errors.push(error.message))
      await page.route('**/api/v1/**', async route => {
        assert.equal(route.request().method(), 'GET', 'UI proof must not write')
        const url = new URL(route.request().url()), path = url.pathname
        if (path.endsWith('/auth/me')) return route.fulfill({ status: 401, json: { detail: 'Not authenticated' } })
        if (path.endsWith('/storefront-mode')) return route.fulfill({ json: { demo_read_only: false } })
        if (path.endsWith('/catalog/suggestions')) {
          const q = url.searchParams.get('q')
          assert.equal(url.searchParams.get('limit'), '8')
          queries.push(q)
          if (q === 'lỗi') return route.fulfill({ status: 503, json: {} })
          if (q === 'chậm') await delay(900)
          const items = q === 'khôngtìmthấy' ? [] : [
            { type: 'product', label: q + ' — sản phẩm TEST', query: q, product_id: 101 },
            { type: 'shop', label: q + ' — cửa hàng TEST', query: q, shop_id: 51 },
            { type: 'flower', label: q + ' — loại hoa TEST', query: q },
          ]
          return route.fulfill({ json: { query: q, items } }).catch(() => {})
        }
        if (path.endsWith('/products')) {
          if (url.searchParams.has('sort')) sorts.push(url.searchParams.get('sort'))
          return route.fulfill({ json: products, headers: { 'X-Catalog-Has-More': 'false' } })
        }
        if (path.endsWith('/products/101')) return route.fulfill({ json: product })
        if (path.endsWith('/shops/51')) return route.fulfill({ json: { shop: { id: 51, name: 'Vườn TEST', status: 'ACTIVE' }, products } })
        if (path.endsWith('/reviews/summary')) return route.fulfill({ json: { review_count: 0, average_rating: null } })
        return route.fulfill({ json: [] })
      })
      const capture = async name => {
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `${name} overflow at ${width}`)
        if (directory) await page.screenshot({ path: join(directory, `${name}-${width}.png`) })
      }
      const soldCards = async () => {
        for (const text of ['Đã bán 17', 'Đã bán 0', 'Đã bán: chưa xác định']) {
          await page.locator('.productCard .productSold').filter({ hasText: text }).first().waitFor()
        }
      }
      await page.goto(origin + '/')
      await soldCards()
      const input = page.getByRole('combobox', { name: 'Tìm kiếm sản phẩm', exact: true })
      await input.fill('h'); await input.fill('hồ'); await input.fill('hồng')
      await page.getByRole('option', { name: 'hồng — sản phẩm TEST Sản phẩm' }).waitFor()
      assert.deepEqual(queries, ['hồng'], 'rapid typing must debounce')
      await input.fill('hong')
      await page.getByRole('option', { name: 'hong — sản phẩm TEST Sản phẩm' }).waitFor()
      assert.equal(await page.getByRole('option').filter({ hasText: 'hồng —' }).count(), 0)
      await input.fill('chậm')
      await page.waitForRequest(request => new URL(request.url()).searchParams.get('q') === 'chậm')
      await input.fill('ly')
      await page.getByRole('option', { name: 'ly — sản phẩm TEST Sản phẩm' }).waitFor()
      await delay(1000)
      assert.equal(await page.getByRole('option').filter({ hasText: 'chậm —' }).count(), 0, 'late response must not replace current query')
      await capture('home-suggestions')
      await page.addScriptTag({ content: await readFile(new URL('../node_modules/axe-core/axe.min.js', import.meta.url), 'utf8') })
      const accessibility = await page.evaluate(async () => (await window.axe.run('.homeCatalogSearch')).violations.map(v => ({ id: v.id, impact: v.impact })))
      assert.deepEqual(accessibility, [], 'new search widget accessibility')
      await input.press('ArrowDown')
      assert(await input.getAttribute('aria-activedescendant'))
      await input.press('Escape')
      assert.equal(await input.getAttribute('aria-expanded'), 'false')
      await input.press('ArrowDown'); await input.press('Enter')
      await page.waitForURL('**/product/101')
      await page.getByRole('heading', { name: product.name, exact: true }).waitFor()
      assert.match(await page.locator('.productSoldDetail').innerText(), /Đã bán 17/)
      await page.getByRole('button', { name: /Mẫu lớn/ }).click()
      assert.match(await page.locator('.variantSold').innerText(), /Đã bán 12/)
      await page.getByRole('button', { name: /Mẫu nhỏ/ }).click()
      assert.match(await page.locator('.variantSold').innerText(), /Đã bán 5/)
      await capture('detail-sold-variant')
      await page.goto(origin + '/shop/51')
      await soldCards(); await capture('shop-sold')
      await page.goto(origin + '/search?q=hồng&category=Sinh+nhật&max=500000')
      await soldCards()
      const search = page.getByRole('combobox', { name: 'Từ khóa tìm kiếm', exact: true })
      await search.fill('khôngtìmthấy')
      await page.getByRole('status').filter({ hasText: 'Không có gợi ý phù hợp' }).waitFor()
      await search.fill('lỗi')
      await page.getByRole('status').filter({ hasText: 'Chưa tải được gợi ý' }).waitFor()
      await search.press('Enter')
      await page.waitForURL(url => url.searchParams.get('q') === 'lỗi')
      assert.equal(new URL(page.url()).searchParams.get('max'), '500000')
      assert.equal(new URL(page.url()).searchParams.get('category'), 'Sinh nhật')
      await search.fill('xóa')
      await page.getByRole('button', { name: 'Xóa từ khóa', exact: true }).click()
      assert.equal(await search.inputValue(), '')
      assert.equal(await search.getAttribute('aria-expanded'), 'false')
      assert.equal(new URL(page.url()).searchParams.get('q'), null)
      await page.getByRole('button', { name: 'Bộ lọc', exact: true }).click()
      await page.getByLabel('Sắp xếp').selectOption('best_selling')
      await page.waitForResponse(response => new URL(response.url()).searchParams.get('sort') === 'best_selling')
      assert(sorts.includes('best_selling'))
      await capture('search-sold-sort')
      for (const budget of ['từ 300k đến 500k', 'dưới 500.000đ']) {
        const response = page.waitForResponse(value => new URL(value.url()).pathname.endsWith('/products')
          && new URL(value.url()).searchParams.get('q') === budget)
        await search.fill(budget); await search.press('Enter'); await response
        assert.equal(new URL(page.url()).searchParams.get('max'), '500000')
      }
      if (width < 801) {
        await page.getByRole('button', { name: 'Mở menu', exact: true }).click()
        const drawer = page.getByRole('dialog', { name: 'Menu điều hướng' })
        await drawer.getByRole('button', { name: 'Đóng menu', exact: true }).waitFor()
        await page.waitForFunction(() => document.activeElement?.classList.contains('drawerClose'))
        const mobile = drawer.getByRole('combobox')
        await mobile.fill('lan')
        await drawer.getByRole('option').first().waitFor()
        await capture('mobile-menu-suggestions')
        await mobile.press('Escape')
        assert(await drawer.isVisible(), 'first Escape closes suggestions only')
        assert.equal(await mobile.getAttribute('aria-expanded'), 'false')
        await mobile.press('Escape')
        await drawer.waitFor({ state: 'hidden' })
        await page.getByRole('button', { name: 'Mở menu', exact: true }).click()
        await page.waitForFunction(() => document.activeElement?.classList.contains('drawerClose'))
        await drawer.getByRole('combobox').fill('shop')
        await drawer.getByRole('option').nth(1).click()
        await page.waitForURL('**/shop/51')
      }
      assert.deepEqual(errors, [], 'no browser runtime errors')
      proof.push({ width, suggestions: queries.length, verifiedSoldViews: ['home', 'search', 'shop', 'detail', 'variant'], accessibility, runtimeErrors: errors })
    } finally { await context.close() }
  }
  return proof
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { chromium } = await import('playwright')
  const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe' })
  try { console.log(JSON.stringify(await verifyCatalogSearch(browser, process.env.CATALOG_TEST_ORIGIN || 'http://127.0.0.1:18677', process.env.CATALOG_SCREENSHOTS), null, 2)) }
  finally { await browser.close() }
}
