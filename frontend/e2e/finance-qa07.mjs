import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'

export async function verifyAdminFinance(browser, origin) {
  const directory = process.env.QA07_SCREENSHOTS
  if (directory) await mkdir(directory, { recursive: true })
  for (const width of [390, 1440]) {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width, height: 900 } })
    try {
      const page = await context.newPage()
      page.on('pageerror', error => console.error(error.name, error.message))
      const bank = { id: 1, verified: true, bank_code: 'VCB', masked_number: '••••4321' }
      const rows = ['seller', 'driver'].map((kind, i) => ({
        id: kind + '-07', [kind + '_id']: i + 7, status: 'PROCESSING', amount: 500000,
        bank, can_view_beneficiary: true, can_finish_manual: true, history: [],
      }))
      const pages = []
      const confirmation = []
      await page.route('**/api/v1/**', async route => {
        const req = route.request()
        const url = new URL(req.url())
        const path = url.pathname.slice(7)
        const ok = json => route.fulfill({ json })
        if (path === '/storefront-mode') return ok({ demo_read_only: false })
        if (path === '/admin/mis/finance') return route.fulfill({ status: 503, json: { detail: 'MIS TEST' } })
        if (path === '/admin/summary') return ok({ total_orders: 0 })
        if (path === '/auth/me') return ok({ id: 7, role: 'ADMIN', full_name: 'Admin TEST' })
        if (path === '/admin/finance/approval-policy') return ok({ single_admin: true, limit_vnd: 10000000 })
        if (path === '/admin/finance/confirmation') {
          confirmation.push(req.postDataJSON().path)
          return ok({ confirmation: 'fixture-only' })
        }
        if (path === '/admin/finance/withdrawals') return ok([rows[0]])
        if (path === '/admin/finance/drivers') return ok({ banks: [], withdrawals: [rows[1]] })
        if (path === '/admin/finance/settlements/history') {
          const offset = Number(url.searchParams.get('offset') || 0)
          pages.push(offset)
          return ok(Array.from({ length: offset === 0 ? 100 : 1 }, (_, i) => ({
            seller_order_id: offset + i + 1, credit: 1000, evidence_ref: 'TEST-' + (offset + i + 1),
          })))
        }
        if (path.endsWith('/beneficiary')) {
          assert.equal(req.headers()['x-finance-confirmation'], 'fixture-only')
          return ok({ bank_code: 'VCB', account_number: '000000004321', account_holder: 'TEST' })
        }
        if (path.endsWith('/review')) {
          const row = rows.find(item => path.includes(item.id))
          assert.equal(req.headers()['x-finance-confirmation'], 'fixture-only')
          assert.equal(req.postDataJSON().amount, row.amount)
          row.status = 'PAID'
          row.can_view_beneficiary = false
          return ok(row)
        }
        if (path === '/admin/cod-collection/reports') return ok([{ report_id: 7, status: 'PENDING',
          kind: 'CUSTOMER_COLLECTION', amount: 65000, expected_amount: 65000, seller_order_id: 7 }])
        return ok([])
      })
      const snap = async (name, locator) => {
        await locator.scrollIntoViewIfNeeded()
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name)
        if (directory) await page.screenshot({ path: join(directory, name + '-' + width + '.png') })
      }
      const dialog = page.getByRole('dialog')
      const confirm = async () => {
        await dialog.locator('input[type=password]').fill('fixture-only')
        await dialog.getByRole('button', { name: 'Xác nhận thao tác' }).click()
        await dialog.waitFor({ state: 'hidden' })
      }
      await page.goto(origin + '/admin?tab=sellerFinance')
      const finance = page.getByRole('heading', { name: 'Đối soát doanh thu và rút tiền' })
      await page.getByRole('button', { name: 'Xem thông tin chuyển khoản' }).first().waitFor()
      await snap('admin-finance', finance)
      for (const row of rows) {
        const article = page.locator('article').filter({ has: page.getByRole('heading', {
          name: new RegExp(row.driver_id ? 'Tài xế #8' : 'Seller #7'),
        }) })
        await article.getByRole('button', { name: 'Xem thông tin chuyển khoản' }).click()
        await confirm()
        await article.getByText('000000004321').waitFor()
        await article.getByRole('button', { name: 'Ẩn thông tin chuyển khoản' }).click()
        await article.getByLabel('Thao tác').selectOption('PAID')
        await article.getByLabel('Mã chứng từ nội bộ').fill('test-proof-' + row.id)
        await article.getByLabel('Số tiền trên chứng từ').fill('500000')
        await article.getByLabel('4 số cuối').fill('4321')
        await snap('withdrawal-' + row.id, article.getByLabel('Thao tác'))
        await article.getByRole('button', { name: 'Ghi nhận xử lý' }).click()
        await snap('step-up-' + row.id, dialog)
        await confirm()
        await article.getByRole('heading', { name: /Đã chi/ }).waitFor()
      }
      assert.equal(confirmation.length, 4)
      await page.getByText('Kiện đã quyết toán', { exact: true }).click()
      await page.getByText(/TEST-101$/).waitFor()
      assert(pages.includes(100))
      await snap('settlement', page.getByText(/TEST-101$/))
      await page.locator('select[name=kind]').selectOption('REFUND')
      await snap('refund-form', page.locator('select[name=kind]'))
      await page.goto(origin + '/admin?tab=deliveries')
      await snap('cod', page.getByText(/Báo cáo #7/).first())
    } finally { await context.close() }
  }
}
