import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'

const day = '2026-11-30'
const period = { from: day, to_exclusive: '2026-12-01', generated_at: day + 'T09:00:00+07:00' }
const report = {
  ...period, data_mode: 'TEST', timezone: 'Asia/Ho_Chi_Minh', summary: { sla_counts: {}, orders: 1, parcels: 2, gmv_vnd: '150000' },
  trends: [{ date: day, profit_after_refunds_vnd: null, platform_revenue_vnd: 0, delivery_cost_vnd: -5000 }],
  rows: [], alerts: [], shops: [], cod_evidence: [], obligations: null, top_shops: [], top_products: [],
  previous_summary: {}, payment_methods: [], balances: {},
}

function deferred() {
  let release
  const wait = new Promise(resolve => { release = resolve })
  return { wait, release }
}

export async function verifyQa09(browser, origin) {
  const directory = process.env.QA09_SCREENSHOTS
  if (directory) await mkdir(directory, { recursive: true })
  for (const width of [390, 1440]) {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width, height: 900 } })
    try {
      const page = await context.newPage()
      page.setDefaultTimeout(12000)
      let role = 'ADMIN'
      let accountId = 7
      let aiCalls = 0
      const oldFilter = deferred()
      const oldAI = deferred()
      await page.route('**/api/v1/**', async route => {
        const url = new URL(route.request().url())
        const path = url.pathname.slice(7)
        const ok = data => route.fulfill({ json: data })
        if (path === '/auth/me') return ok({ id: accountId, role, full_name: 'Tài khoản TEST' })
        if (path === '/admin/summary') return ok({ total_orders: 1, top_products: [] })
        if (path === '/admin/mis/finance') return ok(report)
        if (path === '/admin/crm/tickets') return route.fulfill({ status: 503, json: { detail: 'Fixture lỗi API' } })
        if (path === '/admin/crm/policies') return ok({ policies: [] })
        if (path === '/admin/crm/campaigns') return ok({ campaigns: [] })
        if (path === '/admin/crm/customers') {
          const search = url.searchParams.get('search') || ''
          if (search === 'old') await oldFilter.wait
          const suffix = search || 'initial'
          const row = { customer_id: 21, customer_name: 'Khách QA09 ' + suffix, transaction_count: 1,
            gross_purchase_vnd: '100000', net_purchase_vnd: null, rfm_status: 'CUSTOMER_REFUND_UNKNOWN' }
          return ok({ ...period, rfm_evaluated_at: period.generated_at, total: 1, segmentation_status: 'ACTIVE',
            segmentation_version: 1, customers: [row], summary: { customers: 1, qualifying_transactions: 1,
              customer_refunded_vnd: null, unknown_refund_allocations: 1 } })
        }
        if (path === '/ai/search') {
          if (++aiCalls === 1) {
            await oldAI.wait
            return ok({ reply: 'Phản hồi phiên cũ QA09', products: [] })
          }
          return ok({ reply: 'Không tìm được hoa đủ điều kiện QA09', products: [], intent: 'NO_MATCH',
            retrieval_mode: 'deterministic_fallback', semantic_enabled: false })
        }
        if (path === '/cart') return ok({ items: [] })
        return ok([])
      })
      const snap = async name => {
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' overflows at ' + width)
        if (directory) await page.screenshot({ animations: 'disabled', path: join(directory, name + '-' + width + '.png') })
      }
      await page.goto(origin + '/admin?tab=crm')
      await page.getByText('Khách QA09 initial', { exact: true }).waitFor()
      await page.getByText('Chưa tải được yêu cầu hỗ trợ. Vui lòng thử lại.').waitFor()
      const search = page.getByRole('textbox', { name: 'Tìm khách hàng' })
      await search.fill('old')
      const old = page.waitForRequest(r => new URL(r.url()).searchParams.get('search') === 'old')
      await search.press('Enter')
      await old
      assert.equal(await page.getByText('Khách QA09 initial', { exact: true }).count(), 0)
      await search.fill('new')
      await search.press('Enter')
      await page.getByText('Khách QA09 new', { exact: true }).waitFor()
      const late = page.waitForResponse(r => new URL(r.url()).searchParams.get('search') === 'old')
      oldFilter.release()
      await late
      assert.equal(await page.getByText('Khách QA09 old', { exact: true }).count(), 0)
      await page.getByText(/Thiếu phân bổ hoàn tiền của 1 khách/).waitFor()
      assert(await page.locator('.crmWorkspace').evaluate(section => {
        const header = section.querySelector('.crmHeader')
        const filters = section.querySelector('.crmFilters').getBoundingClientRect()
        return getComputedStyle(header).position === 'static' &&
          header.querySelector('button').getBoundingClientRect().bottom <= filters.top
      }), 'CRM actions must remain above the filters')
      await search.scrollIntoViewIfNeeded()
      await snap('crm-filter')

      await page.goto(origin + '/admin?tab=mis')
      const mis = page.getByRole('region', { name: 'MIS tài chính Admin' })
      await mis.getByText('Cần xử lý trong phạm vi báo cáo').waitFor()
      await mis.getByRole('button', { name: 'Lợi nhuận', exact: true }).click()
      await mis.getByText('Dấu ? biểu thị chưa có số liệu.').waitFor()
      assert.equal(await mis.locator('rect[aria-label*="Chi phí"]').count(), 1)
      assert.equal(await mis.locator('rect[aria-label*="Doanh thu quyết toán"]').count(), 0)
      await mis.getByText('Dấu ? biểu thị chưa có số liệu.').scrollIntoViewIfNeeded()
      await snap('mis-unknown')

      role = 'CUSTOMER'
      await page.goto(origin + '/ai')
      const first = page.waitForRequest(r => r.url().endsWith('/ai/search'))
      await page.getByRole('button', { name: /Hoa tặng mẹ.*Dưới 500\.000 ₫/ }).click()
      await first
      await page.getByRole('button', { name: 'Cuộc trò chuyện mới', exact: true }).click()
      await page.getByText(/Cuộc trò chuyện mới đã sẵn sàng/).waitFor()
      const second = page.waitForResponse(r => r.url().endsWith('/ai/search'))
      await page.getByRole('button', { name: /Hoa tặng mẹ.*Dưới 500\.000 ₫/ }).click()
      await second
      await page.getByText('Không tìm được hoa đủ điều kiện QA09').waitFor()
      oldAI.release()
      await page.getByText('Tìm kiếm theo từ khóa và bộ lọc').waitFor()
      assert.equal(await page.getByText('Phản hồi phiên cũ QA09').count(), 0)
      await snap('ai-fallback')
      const history = page.locator('.recentOpen')
      const title = 'Hoa tặng mẹ dưới 500.000 ₫'
      await history.filter({ hasText: title }).waitFor({ state: 'attached' })

      // Keep the same browser storage and switch the authenticated customer.
      accountId = 8
      await page.reload()
      await page.getByText('Các cuộc trò chuyện gần đây sẽ được lưu ở đây.').waitFor({ state: 'attached' })
      assert.equal(await history.filter({ hasText: title }).count(), 0)
      assert.equal(await page.getByText('Không tìm được hoa đủ điều kiện QA09').count(), 0)

      accountId = 7
      await page.reload()
      await history.filter({ hasText: title }).waitFor({ state: 'attached' })
      if (width === 1440) {
        await history.filter({ hasText: title }).click()
        await page.getByText('Không tìm được hoa đủ điều kiện QA09').waitFor()
      }
      assert.equal(aiCalls, 2, 'Opening history must stay local to the browser')
      console.log('PASS QA-09 split CRM errors, response ordering, missing/negative MIS, AI abort and fallback at ' + width)
    } finally { await context.close() }
  }
}
