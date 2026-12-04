import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'

const item = { id: 100, sender_id: 2, message_type: 'PRODUCT', product_id: 7, variant_id: 4,
  product_name: 'Hoa hồng TEST '.repeat(8), variant_name: 'Hồng phấn', option_summary: 'Thiệp',
  quantity: 2, unit_price: 120000, option_ids: [6] }
const threads = [
  { id: 10, shop_id: 1, customer_name: 'Khách A', shop_name: 'Shop A' },
  { id: 20, shop_id: 2, customer_name: 'Khách B', shop_name: 'Shop B', unread_count: 1 },
]
const fundingId = '00000000-0000-0000-0000-000000000041'
const barrier = () => {
  let release
  const wait = new Promise(resolve => { release = resolve })
  return { wait, release }
}

export async function verifyQa08(browser, origin) {
  const directory = process.env.QA08_SCREENSHOTS
  if (directory) await mkdir(directory, { recursive: true })
  for (const width of [320, 390, 1440]) {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width, height: 900 } })
    try {
      const page = await context.newPage()
      let role = 'SELLER', posts = 0, orderTries = 0
      let firstA, slowSend
      await page.route('**/api/v1/**', async route => {
        const url = new URL(route.request().url())
        const path = url.pathname.slice(7)
        const method = route.request().method()
        const ok = json => route.fulfill({ json })
        if (path === '/auth/me') return ok({ id: 7, role, full_name: 'Tài khoản TEST' })
        if (path === '/admin/summary') return ok({ gmv: 0, total_orders: 0, delivered_orders: 0, top_products: [] })
        if (path === '/admin/mis/finance') return route.fulfill({ status: 503, json: { detail: 'Fixture offline' } })
        if (path === '/admin/finance/drivers') return ok({ banks: [], withdrawals: [] })
        if (path === '/admin/wallet/fundings') return ok([{ id: fundingId, user_id: 41, role: 'CUSTOMER', amount_vnd: 125000, status: 'PAID' }])
        if (path === '/admin/payments/payos/lookup') {
          assert.deepEqual(route.request().postDataJSON(), { kind: 'code', value: 'AFV000003' })
          return ok({ truncated: false, rows: [{ kind: 'AFV', transaction_code: 'AFV000003', transfer_description: 'AI FLOWER',
            flower_account: { id: 41, display_name: 'Khách thử', role: 'CUSTOMER' }, funding_id: fundingId, status: 'PAID',
            verified: true, amount_vnd: 125000, created_at: '2026-12-04T01:00:00Z', account_tail: '6789' }] })
        }
        if (path === '/conversations') return ok(threads)
        if (path === '/conversations/10/messages' && method === 'GET') {
          if (firstA) { const pending = firstA; firstA = null; await pending.wait }
          return ok(role === 'SELLER' ? [item] : [
            { ...item, id: 101, message_type: 'QUOTE', quote_status: 'PENDING', conversation_id: 10 },
          ])
        }
        if (path === '/conversations/10/messages' && method === 'POST') {
          const { content } = route.request().postDataJSON()
          if (content === 'Nội dung TEST bị từ chối') return route.fulfill({ status: 400, json: {
            detail: { code: 'CHAT_OFF_PLATFORM', message: 'Hãy bỏ thông tin liên hệ hoặc thanh toán ngoài hệ thống.' },
          } })
          await slowSend?.wait
          return ok({ id: 102, conversation_id: 10, message_type: 'TEXT', content, sender_id: 7 })
        }
        if (path === '/conversations/20/messages') return ok([
          { id: 103, conversation_id: 20, message_type: 'TEXT', content: 'Tin riêng B', sender_id: 7 },
        ])
        if (path === '/conversations/10/quote') {
          posts++
          assert.equal(route.request().postDataJSON().unit_price, 500000)
          return ok({ ...item, id: 105, message_type: 'QUOTE', quote_status: 'PENDING', conversation_id: 10 })
        }
        if (path.endsWith('/101/accept-quote')) return ok({ cart_item_id: 17 })
        if (path === '/cart') return ok({ items: [
          { id: 17, name: 'Hoa đã báo giá', quantity: 2, unit_price: 120000, line_total: 240000 },
          { id: 18, name: 'Dòng khác', quantity: 1, unit_price: 100000, line_total: 100000 },
        ] })
        if (path === '/orders') return ok([{ id: 7, status: 'DELIVERED' }, { id: 8, status: 'CANCELLED' }])
        if (path === '/orders/7') return ok({ id: 7, order_code: 'FIXTURE-7', total_amount: 125000, payment: { method: 'PAYOS' } })
        if (path === '/orders/7/payments/payos') return ok({ status: 'PENDING', can_create: false, transaction_code: 'AFD000001',
          transfer_description: 'VIETQR FIXTURE', checkout_url: 'https://pay.payos.vn/web/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa' })
        if (path === '/orders/8') {
          if (++orderTries === 1) return route.fulfill({ status: 503, json: { detail: 'Fixture offline' } })
          return ok({ id: 8, status: 'CANCELLED', seller_orders: [], items: [], total_amount: 100000, delivery_fee: 0 })
        }
        if (path === '/notifications/delivery-incidents') return route.fulfill({ status: 503, json: { detail: 'Fixture offline' } })
        if (path === '/auth/social/providers') return ok({ providers: [] })
        return ok([])
      })
      const screenshot = async name => {
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' overflows at ' + width)
        if (directory) await page.screenshot({ animations: 'disabled', path: join(directory, name + '-' + width + '.png') })
      }
      await page.goto(origin + '/messages?conversation=10')
      const price = page.getByRole('textbox', { name: 'Đơn giá VND gồm phụ kiện' })
      await page.getByRole('button', { name: 'Báo giá mẫu này' }).click()
      await price.waitFor()
      assert(await price.evaluate(el => el === document.activeElement))
      for (const value of ['-500000', '12.5', '1e6', 'abc123']) {
        await price.fill(value)
        await page.getByRole('button', { name: 'Gửi báo giá' }).click()
        await page.getByText('Nhập số nguyên VND từ 1 đến 9.999.999.999.').waitFor()
      }
      assert.equal(posts, 0)
      await screenshot('quote-validation')
      await price.fill('500000')
      await page.getByText(/Thành tiền/).waitFor()
      await page.getByRole('button', { name: 'Gửi báo giá' }).click()
      await page.getByText('Báo giá từ shop').waitFor()
      assert.equal(posts, 1)

      const composer = page.getByRole('textbox', { name: 'Nội dung tin nhắn' })
      await composer.fill('Nội dung TEST bị từ chối')
      await page.getByRole('button', { name: 'Gửi tin nhắn' }).click()
      await page.getByText('Hãy bỏ thông tin liên hệ hoặc thanh toán ngoài hệ thống.', { exact: true }).waitFor()
      assert.equal(await composer.inputValue(), 'Nội dung TEST bị từ chối')
      await composer.fill('Hoa ngọc lan còn hàng không?')
      await page.getByRole('button', { name: 'Gửi tin nhắn' }).click()
      await page.getByText('Hoa ngọc lan còn hàng không?', { exact: true }).waitFor()
      assert.equal(await composer.inputValue(), '')
      slowSend = barrier()
      await composer.fill('Tin gửi ở A')
      const sending = page.waitForRequest(r => r.method() === 'POST' && r.url().endsWith('/10/messages'))
      await page.getByRole('button', { name: 'Gửi tin nhắn' }).click()
      await sending
      await page.getByRole('button', { name: /Khách B/ }).click()
      await page.getByText('Tin riêng B').waitFor()
      await composer.fill('Nháp riêng B')
      const sent = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/10/messages'))
      slowSend.release()
      await sent
      assert.equal(await page.getByText('Tin gửi ở A').count(), 0)
      assert.equal(await composer.inputValue(), 'Nháp riêng B')
      firstA = barrier()
      const delayed = firstA
      const oldRead = page.waitForRequest(r => r.method() === 'GET' && r.url().endsWith('/10/messages'))
      await page.getByRole('button', { name: /Khách A/ }).click()
      await oldRead
      await page.getByRole('button', { name: /Khách B/ }).click()
      delayed.release()
      await page.getByText('Tin riêng B').waitFor()
      assert.equal(await page.getByText(item.product_name.trim()).count(), 0)
      await screenshot('conversation')

      role = 'CUSTOMER'
      await page.goto(origin + '/messages?conversation=10')
      await page.getByRole('button', { name: 'Xác nhận và thêm vào giỏ' }).click()
      await page.waitForURL(url => url.pathname === '/checkout' && url.search === '?items=17')

      await page.goto(origin + '/orders/7/payment')
      await page.getByText('AFD000001', { exact: true }).waitFor()
      await page.getByText('VIETQR FIXTURE', { exact: true }).waitFor()
      await page.getByText('Dùng đúng VietQR đã cấp và giữ nguyên nội dung chuyển khoản.').waitFor()
      await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: {
        writeText: async text => { window.copiedPaymentCode = text },
      } }))
      await page.getByRole('button', { name: 'Sao chép mã' }).click()
      await page.getByText('Đã sao chép mã giao dịch.').waitFor()
      assert.equal(await page.evaluate(() => window.copiedPaymentCode), 'AFD000001')
      await screenshot('payos-transaction-code')

      await page.goto(origin + '/orders/8')
      await page.getByRole('button', { name: 'Thử tải lại đơn hàng' }).click()
      await page.getByRole('heading', { name: 'Chi tiết đơn hàng #8' }).waitFor()
      const bell = page.getByRole('button', { name: /^Thông báo/ }).first()
      await bell.focus()
      await page.keyboard.press('Enter')
      await page.getByRole('link', { name: /Đơn #7.*Giao thành công/ }).waitFor()
      await page.getByRole('link', { name: /Đơn #8.*Đã hủy/ }).waitFor()
      await page.getByRole('link', { name: /tin nhắn mới từ Shop B/ }).waitFor()
      await page.getByText('Một số nguồn thông báo chưa cập nhật. Hãy thử lại.').waitFor()
      assert(await page.getByRole('button', { name: 'Làm mới thông báo' }).isVisible())
      assert.equal(await page.getByRole('link', { name: /Đơn #7.*0đ/ }).count(), 0)
      await screenshot('notification-partial-error')
      await page.keyboard.press('Escape')
      assert(await bell.evaluate(el => el === document.activeElement))

      role = 'ADMIN'
      await page.goto(origin + '/admin?tab=sellerFinance')
      await page.getByLabel('Nội dung tra cứu').fill('AFV000003')
      await page.getByRole('button', { name: 'Tra cứu', exact: true }).click()
      await page.getByText('Tài khoản AI FLOWER · Khách hàng #41 · Khách thử').waitFor()
      await page.getByText('Mã tra cứu nội bộ · AFV000003').waitFor()
      await page.getByText('Nội dung VietQR đã cấp · AI FLOWER', { exact: true }).waitFor()
      await page.getByText(/Danh tính người chuyển khoản ngân hàng chưa được xác minh/).waitFor()
      await page.getByRole('link', { name: 'Mở hồ sơ đối soát nạp ví' }).click()
      assert.equal(new URL(page.url()).hash, '#payos-funding-' + fundingId)
      await screenshot('payos-admin-traceability')

      for (const [userRole, home] of [['CUSTOMER', '/'], ['SELLER', '/seller'], ['DRIVER', '/driver'], ['ADMIN', '/admin']]) {
        role = userRole
        await page.goto(origin + '/qa08-missing-page')
        await page.getByRole('heading', { name: 'Không tìm thấy trang' }).waitFor()
        const back = page.getByRole('link', { name: 'Về trang chính' })
        assert.equal(await back.getAttribute('href'), home)
      }
      console.log('PASS QA-08 quote, scoped checkout, conversation switch, order recovery, partial notifications and four role exits at ' + width)
    } finally { await context.close() }
  }
}
