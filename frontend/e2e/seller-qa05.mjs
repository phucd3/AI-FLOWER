import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'

const product = {
  id: 321, shop_id: 42, name: 'Bó hoa QA-05', status: 'ACTIVE', base_price: 200000,
  category_id: 1, description: 'Mô tả fixture', image_urls: [], video_urls: [],
  variants: [{ id: 322, name: 'Đặt trước QA-05', sku: 'QA05-UI', price: 200000, stock_quantity: 0,
    sellable_stock_quantity: 0, availability_type: 'PRE_ORDER', daily_capacity: 3, has_batches: true,
    costing_managed: true, is_active: true, image_urls: [] }],
  options: [{ id: 323, name: 'Thiệp QA-05', price: 0 }],
}
const shop = { id: 42, name: 'Cửa hàng QA-05', city: 'Hồ Chí Minh', district: 'Quận 1',
  address: '12 Nguyễn Huệ', status: 'INACTIVE', routing_verified: false }
const lot = { id: 12, sku: 'QA05-UI', batch_code: 'QA05-FIXTURE', quantity: 5, available_quantity: 5,
  product: product.name, variant: product.variants[0].name, wasted_quantity: 0, status: 'ACTIVE',
  received_at: '2026-01-01T08:00:00', expires_at: '9999-12-31', unit_cost: '12.50' }

export async function verifySellerInventory(browser, origin) {
  const directory = process.env.QA05_SCREENSHOTS
  if (directory) await mkdir(directory, { recursive: true })
  for (const width of [390, 1440]) {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width, height: 950 } })
    try {
      const page = await context.newPage()
      let productError = true, availabilityError = true, reloadError = false, receiptKey
      let receiptCalls = 0, committed = 0
      const errors = []
      page.on('pageerror', error => errors.push(error.name))
      await page.route('**/api/v1/**', async route => {
        const req = route.request()
        const path = new URL(req.url()).pathname.slice('/api/v1'.length)
        const ok = json => route.fulfill({ json })
        const outage = () => route.fulfill({ status: 503, json: { detail: 'Fixture outage' } })
        if (path === '/auth/me') return ok({ id: 80, role: 'SELLER', full_name: 'Người bán QA', email: 'qa05@example.org' })
        if (path === '/seller/shop') return ok(shop)
        if (path === '/seller/products') return productError ? outage() : ok([product])
        if (path === '/seller/orders') return ok([])
        if (path === '/seller/categories') return ok([{ id: 1, name: 'Hoa TEST' }])
        if (path === '/seller/products/321' && req.method() === 'PUT') {
          const body = req.postDataJSON()
          assert(!Object.hasOwn(body.variants[0], 'stock_quantity'))
          assert.deepEqual(body.options, [{ id: 323, name: 'Thiệp QA-05', price: 0 }])
          return ok(product)
        }
        if (path === '/seller/variants/322/batches') return ok([lot])
        if (path.endsWith('/availability')) return availabilityError ? outage() : ok({ enabled: true })
        if (path.endsWith('/suppliers')) return ok([{ id: 19, code: 'QA05', name: 'Nhà cung cấp QA', active: true }])
        if (path.endsWith('/lots') && req.method() === 'POST') {
          receiptCalls += 1
          const key = req.headers()['idempotency-key']
          if (!receiptKey) {
            receiptKey = key
            committed += 1
            return route.abort('failed')
          }
          assert.equal(key, receiptKey)
          reloadError = true
          return ok({ id: 77 })
        }
        if (path.endsWith('/lots')) return reloadError ? outage() : ok([lot])
        return ok([])
      })
      const snap = async (name, selector) => {
        if (selector) await selector.scrollIntoViewIfNeeded()
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' overflows')
        if (directory) await page.screenshot({ path: join(directory, name + '-' + width + '.png') })
      }
      await page.goto(origin + '/seller?tab=shop')
      await page.getByText('Cửa hàng chưa công khai', { exact: true }).waitFor()
      await snap('seller-shop')
      const productsTab = page.getByRole('tab', { name: 'Sản phẩm', exact: true })
      await productsTab.click()
      await page.getByText('Chưa tải được danh mục mới nhất.', { exact: false }).waitFor()
      await snap('seller-products-error')
      productError = false
      await page.getByRole('button', { name: 'Thử lại danh mục' }).click()
      const edit = page.getByRole('button', { name: 'Sửa', exact: true })
      await edit.waitFor()
      await snap('seller-products')
      await edit.click()
      await page.getByText('Điều chỉnh số lượng trong mục Tồn kho.', { exact: true }).waitFor()
      assert.equal(await page.getByRole('button', { name: 'Xoá phụ kiện' }).count(), 0)
      await snap('seller-product-editor', page.getByText('Điều chỉnh số lượng trong mục Tồn kho.', { exact: true }))
      const [saved] = await Promise.all([
        page.waitForResponse(response => response.url().endsWith('/seller/products/321') && response.request().method() === 'PUT'),
        page.getByRole('button', { name: 'Lưu thay đổi', exact: true }).click(),
      ])
      assert.equal(saved.status(), 200)
      await page.getByRole('tab', { name: 'Tồn kho', exact: true }).click()
      await page.getByText('Chưa kiểm tra được kho giá vốn.', { exact: false }).waitFor()
      await snap('seller-costing-error', page.getByText('Chưa kiểm tra được kho giá vốn.', { exact: false }))
      const inventory = page.getByRole('region', { name: 'Quản lý lô hàng', exact: true })
      await inventory.getByLabel('Biến thể').selectOption('322')
      await inventory.getByText(/SKU này cần phiếu nhập/).waitFor()
      assert(await inventory.getByRole('button', { name: 'Nhập lô', exact: true }).isDisabled())
      await snap('seller-batch-manager', inventory)
      availabilityError = false
      const costing = page.getByRole('region', { name: 'Nhà cung cấp và giá vốn' })
      await costing.getByRole('button', { name: 'Thử lại', exact: true }).click()
      const receipt = costing.locator('details').filter({ has: page.getByText('Nhập lô có giá vốn', { exact: true }) })
      await receipt.getByText('Nhập lô có giá vốn', { exact: true }).click()
      await receipt.locator('select[name="variant_id"]').selectOption('322')
      await receipt.getByLabel('Nhà cung cấp').selectOption('19')
      await receipt.getByLabel('Mã lô').fill('QA05-RECEIPT')
      await receipt.getByLabel('Số lượng').fill('4')
      await receipt.getByLabel('Giá vốn một đơn vị (VND)').fill('12.50')
      await receipt.getByLabel('Ngày nhập').fill('2026-01-01')
      await receipt.getByLabel('Chính sách').selectOption('LONG_LIFE')
      await receipt.getByLabel('Mã chứng từ').fill('QA05 RECEIPT')
      await snap('seller-costing', receipt.getByLabel('Mã lô'))
      const submit = receipt.getByRole('button', { name: 'Ghi phiếu nhập' })
      await submit.click()
      await costing.getByText(/Chưa xác nhận được kết quả ghi kho/).waitFor()
      await receipt.getByLabel('Mã lô').fill('DIFFERENT')
      await submit.click()
      await costing.getByText(/Một yêu cầu kho cùng loại chưa rõ kết quả/).waitFor()
      assert.equal(receiptCalls, 1)
      await receipt.getByLabel('Mã lô').fill('QA05-RECEIPT')
      await submit.click()
      const retry = costing.getByRole('button', { name: 'Tải lại kho' })
      await retry.waitFor()
      await snap('seller-costing-refresh-error', retry)
      reloadError = false
      await retry.click()
      await retry.waitFor({ state: 'hidden' })
      assert.equal(receiptCalls, 2)
      assert.equal(committed, 1)
      assert.deepEqual(errors, [])
    } finally {
      await context.close()
    }
  }
  console.log('PASS QA-05 Seller shop, product, stock and costing at 390px/1440px')
}
