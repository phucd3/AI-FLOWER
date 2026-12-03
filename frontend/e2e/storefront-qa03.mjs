import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'

const variant = (id, name, price, stock_quantity, availability_type = 'IN_STOCK', is_active = true) =>
  ({ id, name, price, stock_quantity, availability_type, is_active, image_urls: [] })
const product = {
  id: 101, name: 'Bó hồng đỏ', shop_id: 51, shop_name: 'Vườn hoa TEST',
  occasion: 'Sinh nhật', description: 'Mẫu kiểm thử', review_count: 2, rating: 4.5,
  base_price: 600000, options: [],
  variants: [
    variant(1, 'Mẫu lớn', 600000, 2), variant(2, 'Mẫu nhỏ', 200000, 2),
    variant(3, 'Mẫu ngừng bán', 10000, 5, 'IN_STOCK', false),
    variant(4, 'Mẫu đã hết', 100000, 0), variant(5, 'Mẫu đặt trước', 250000, 0, 'PRE_ORDER'),
  ],
}
const cartItem = { id: 80, product_id: 101, variant_id: 1, name: product.name, variant_name: 'Mẫu lớn',
  quantity: 2, unit_price: 600000, line_total: 1200000, option_ids: [], options: [] }

export async function verifyStorefront(browser, origin) {
  const directory = process.env.QA03_SCREENSHOTS
  if (directory) await mkdir(directory, { recursive: true })
  for (const width of [390, 1440]) {
    const ctx = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width, height: 920 } })
    try {
      const page = await ctx.newPage()
      const errors = []
      page.on('pageerror', error => errors.push(error.name))
      let writes = 0, aiRequests = 0
      let catalogFailure = true, detailFailure = true, cartFailure = false
      const rows = [{ ...cartItem, id: 81, shop_id: 52, product_id: 102 }]
      await page.route('**/api/v1/**', async route => {
        const path = new URL(route.request().url()).pathname
        if (path.endsWith('/auth/me')) return route.fulfill({ json: { id: 100, role: 'CUSTOMER', full_name: 'Fixture QA', email: 'qa03@example.org' } })
        if (path.endsWith('/products')) {
          const failed = catalogFailure
          catalogFailure = false
          const query = new URL(route.request().url()).searchParams
          if (query.has('page')) {
            assert.equal(query.get('q'), 'hong')
            assert.equal(query.get('category'), 'Sinh nhật')
            assert.equal(query.get('max_vnd'), '250000')
            assert.equal(query.get('min_rating'), '4')
          }
          if (query.get('page') === '2') return route.fulfill({ json: [{ ...product, id: 102, name: 'Bó hồng đỏ trang sau' }], headers: { 'X-Catalog-Has-More': 'false' } })
          return route.fulfill(failed ? { status: 503, json: { detail: 'Fixture outage' } }
            : { json: [product], headers: { 'X-Catalog-Has-More': String(query.has('page')) } })
        }
        if (path.endsWith('/products/101')) {
          const failed = detailFailure
          detailFailure = false
          return route.fulfill(failed ? { status: 503, json: { detail: 'Fixture outage' } } : { json: product })
        }
        if (path.endsWith('/products/404') || path.endsWith('/shops/52')) return route.fulfill({ status: 404, json: {} })
        if (path.endsWith('/shops/51')) return route.fulfill({ json: { shop: { id: 51, name: 'Vườn hoa TEST', status: 'ACTIVE' }, products: [product] } })
        if (path.endsWith('/reviews/summary')) return route.fulfill({ json: { review_count: 2, average_rating: 4.5, summary: 'Tổng hợp 2 đánh giá đã xác minh.' } })
        if (path.endsWith('/ai/search')) {
          aiRequests += 1
          return route.fulfill({ status: 503, json: {} })
        }
        if (path.endsWith('/cart/items') && route.request().method() === 'POST') {
          const body = route.request().postDataJSON()
          assert.equal(body.variant_id, 1)
          assert.equal(body.quantity, 2)
          writes += 1
          rows.push(cartItem)
          cartFailure = true
          return route.fulfill({ json: { cart_item_id: 80 } })
        }
        if (path.endsWith('/cart')) return route.fulfill(cartFailure ? { status: 503, json: {} } : { json: { items: rows } })
        return route.fulfill({ json: [] })
      })
      const capture = async (name) => {
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' overflows')
        if (directory) await page.screenshot({ path: join(directory, name + '-' + width + '.png') })
      }
      await page.goto(origin + '/')
      await page.getByText('Không thể tải danh mục sản phẩm.').waitFor()
      await capture('catalog-error')
      await page.getByRole('button', { name: 'Thử lại', exact: true }).click()
      await page.getByRole('link', { name: 'Xem chi tiết Bó hồng đỏ' }).waitFor()
      await page.getByText('Từ 200.000đ', { exact: true }).scrollIntoViewIfNeeded()
      await capture('home')

      const search = '/search?q=hong&category=Sinh+nh%E1%BA%ADt&rating=4&max=250000&sort=priceAsc'
      await page.goto(origin + search)
      const result = page.getByRole('link', { name: 'Xem chi tiết Bó hồng đỏ' })
      await result.waitFor()
      await page.getByRole('button', { name: 'Trang sau' }).click()
      await page.getByRole('link', { name: 'Xem chi tiết Bó hồng đỏ trang sau' }).waitFor()
      assert.equal(new URL(page.url()).searchParams.get('page'), '2')
      assert(await page.getByRole('button', { name: 'Trang sau' }).isDisabled())
      await page.goBack()
      await result.waitFor()
      await page.getByRole('button', { name: 'Bộ lọc' }).click()
      const sort = page.getByLabel('Sắp xếp')
      await sort.selectOption('rating')
      const params = new URL(page.url()).searchParams
      assert.deepEqual(['rating', 'max', 'category', 'q'].map(key => params.get(key)), ['4', '250000', 'Sinh nhật', 'hong'])
      await page.goBack()
      assert.equal(new URL(page.url()).searchParams.get('sort'), 'priceAsc')
      await page.goForward()
      await page.reload()
      await result.waitFor()
      assert.equal(aiRequests, 0)
      await page.getByRole('button', { name: 'Tìm theo ngữ nghĩa' }).click()
      await page.getByText(/Đang hiển thị kết quả theo từ khóa/).waitFor()
      assert.equal(aiRequests, 1)
      await result.waitFor()
      await capture('search')

      await result.click()
      await page.getByRole('heading', { name: 'Không thể tải sản phẩm' }).waitFor()
      await capture('product-error')
      await page.getByRole('button', { name: 'Thử lại', exact: true }).click()
      await page.getByRole('heading', { name: product.name, exact: true }).waitFor()
      assert.equal(await page.getByRole('button', { name: /Mẫu ngừng bán/ }).count(), 0)
      await capture('product')
      await page.getByRole('button', { name: /Mẫu đã hết/ }).click()
      const buy = page.getByRole('button', { name: 'Mua ngay', exact: true })
      assert(await buy.isDisabled())
      await page.getByText('Mẫu đã hết hàng', { exact: true }).waitFor()
      await buy.scrollIntoViewIfNeeded()
      await capture('out-of-stock')
      await page.getByRole('button', { name: /Mẫu đặt trước/ }).click()
      assert(!(await buy.isDisabled()))
      await page.getByRole('button', { name: /Mẫu lớn/ }).click()
      const increase = page.getByRole('button', { name: 'Tăng số lượng' })
      await increase.click()
      assert(await increase.isDisabled())
      await buy.click()
      const resume = page.getByRole('button', { name: 'Tải lại giỏ' })
      await resume.waitFor()
      assert.equal(writes, 1)
      assert(!page.url().includes('/checkout'))
      cartFailure = false
      await resume.click()
      await page.waitForURL('**/checkout?items=80')
      assert.equal(writes, 1)

      await page.goto(origin + '/shop/51')
      await page.getByRole('heading', { name: 'Vườn hoa TEST', exact: true }).waitFor()
      await capture('shop')
      await page.goto(origin + '/shop/52')
      await page.getByRole('heading', { name: 'Không tìm thấy cửa hàng' }).waitFor()
      await capture('shop-404')
      assert.deepEqual(errors, [])
    } finally {
      await ctx.close()
    }
  }
  console.log('PASS QA-03 storefront, URL filters, semantic fallback, stock and cart at 390px/1440px')
}
