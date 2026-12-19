import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'

const row = (id, name, availability_type, stock_quantity, shop_id) => ({
  id, product_id: id, variant_id: id, name, variant_name: 'Mẫu TEST', quantity: 1, shop_id,
  shop_name: 'Shop TEST ' + shop_id, availability_type, stock_quantity, unit_price: 140000,
  line_total: 140000, options: [], option_ids: [],
})
const address = {
  id: 901, recipient_name: 'Khách Kiểm Thử', recipient_phone: '0900000001',
  address: '12 Nguyễn Huệ', city: 'Hồ Chí Minh', district: 'Quận 1', note: '',
  latitude: 10.773, longitude: 106.7, is_default: true, routing_verified: true,
}

export async function verifyCheckoutExperience(browser, origin) {
  const screenshots = process.env.QA04_SCREENSHOTS
  if (screenshots) await mkdir(screenshots, { recursive: true })
  for (const width of [390, 1440]) {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width, height: 940 } })
    try {
      const page = await context.newPage()
      let authenticated = false
      let cartUnavailable = true
      let addressUnavailable = true
      let walletUnavailable = true
      let orderUnavailable = false
      let paymentStatus = 'UNKNOWN'
      let quoteTotal = 290000
      let rejectZero = true
      let created = false
      let updates = 0
      const submissions = []
      const errors = []
      const rows = [
        row(41, 'Bó hồng TEST', 'IN_STOCK', 3, 7),
        row(42, 'Hoa đặt trước TEST', 'PRE_ORDER', 0, 8),
        row(43, 'Hoa hết hàng TEST', 'IN_STOCK', 0, 8),
      ]
      page.on('pageerror', error => errors.push(error.name))
      await page.route('**/api/v1/**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname.slice('/api/v1'.length)
        const ok = json => route.fulfill({ json })
        const unavailable = () => route.fulfill({ status: 503, json: { detail: 'Fixture unavailable' } })
        if (path === '/auth/social/providers') return ok({ providers: [] })
        if (path === '/auth/login') {
          authenticated = true
          return route.fulfill({ status: 204 })
        }
        if (path === '/auth/me') return authenticated
          ? ok({ id: 71, role: 'CUSTOMER', full_name: 'Khách Kiểm Thử', email: 'qa04@example.org' })
          : route.fulfill({ status: 401, json: { detail: 'Fixture session required' } })
        if (path === '/cart') return cartUnavailable ? unavailable() : ok({ items: rows })
        if (path === '/cart/items/41' && request.method() === 'PUT') {
          assert.equal(request.postDataJSON().quantity, 2)
          updates += 1
          rows[0] = { ...rows[0], quantity: 2, line_total: 280000 }
          cartUnavailable = true
          return ok({ message: 'updated', quantity: 2 })
        }
        if (path === '/customer/addresses') return addressUnavailable ? unavailable() : ok([address])
        if (path === '/wallet/me') return walletUnavailable ? unavailable() : ok({ balance: 0 })
        if (path === '/payments/payos/availability') return ok({ available: true })
        if (path === '/delivery-slots') return ok({ checkout_allowed: true, server_time: new Date().toISOString(),
          slots: [{ slot: '19:00-20:00', available: true }] })
        if (path === '/delivery-estimate') return ok({ fees: { EXPRESS: 10000 } })
        if (path === '/vouchers/validate') return route.fulfill({ status: 409, json: { detail: 'Mã ưu đãi đã hết hạn.' } })
        if (path === '/delivery-quote' && rejectZero) return route.fulfill({ status: 409, json: { detail: 'CHECKOUT_TOTAL_INVALID' } })
        if (path === '/delivery-quote') return ok({
          eligible: true, fee: quoteTotal - 280000, subtotal: 280000, total_amount: quoteTotal,
          quote_expires_at: new Date(Date.now() + 300000).toISOString(), delivery_quote_token: 'fixture',
        })
        if (path === '/orders/checkout' && request.method() === 'POST') {
          const key = request.headers()['idempotency-key']
          const body = request.postDataJSON()
          assert.deepEqual(body.cart_item_ids, [41])
          assert.equal(body.payment_method, 'PAYOS')
          assert.equal(Number(body.expected_total), quoteTotal)
          submissions.push(key)
          if (submissions.length === 1) {
            quoteTotal = 300000
            return route.fulfill({ status: 409, json: { detail: 'CHECKOUT_TOTAL_CHANGED' } })
          }
          assert.notEqual(key, submissions[0])
          if (submissions.length === 2) return route.abort('failed')
          assert.equal(key, submissions[1])
          created = true
          rows.shift()
          return route.abort('failed')
        }
        if (path === '/orders/checkout/recovery') {
          assert.equal(request.headers()['idempotency-key'], submissions[1])
          return ok(created ? { order_id: 555, payment_method: 'PAYOS' } : { order_id: null })
        }
        if (path === '/orders/555') return orderUnavailable ? unavailable() : ok({
          id: 555, order_code: 'TEST-QA04', total_amount: quoteTotal,
          payment_status: 'PENDING', payment: { method: 'PAYOS' },
        })
        if (path === '/orders/555/payments/payos') return ok({
          status: paymentStatus, can_create: false,
          checkout_url: 'https://pay.payos.vn/web/0123456789abcdef0123456789abcdef',
        })
        return ok([])
      })
      const snap = async name => {
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' overflows')
        if (screenshots) await page.screenshot({ path: join(screenshots, name + '-' + width + '.png') })
      }
      await page.goto(origin + '/checkout?items=41,999')
      await page.waitForURL('**/login')
      await page.getByLabel('Email', { exact: true }).fill('qa04@example.org')
      await page.getByLabel('Mật khẩu', { exact: true }).fill('fixture-password-qa04')
      await page.locator('form.authForm').getByRole('button', { name: 'Đăng nhập', exact: true }).click()
      await page.waitForURL('**/checkout?items=41,999')
      await page.goto(origin + '/cart')
      await page.getByText(/Chưa tải được giỏ mới nhất/).waitFor()
      await snap('cart-error')
      cartUnavailable = false
      await page.getByRole('button', { name: 'Tải lại giỏ' }).click()
      await page.getByText('Hết hàng', { exact: true }).waitFor()
      await page.getByRole('checkbox', { name: 'Chọn Hoa đặt trước TEST', exact: true }).uncheck()
      assert(await page.getByRole('checkbox', { name: 'Chọn tất cả' }).evaluate(input => input.indeterminate))
      await snap('cart')
      await page.getByRole('button', { name: 'Tăng số lượng Bó hồng TEST' }).click()
      await page.getByText(/Chưa tải được giỏ mới nhất/).waitFor()
      assert.equal(updates, 1)
      const continueButton = page.getByRole('button', { name: /Tiến hành thanh toán/ })
      assert(await continueButton.isDisabled())
      cartUnavailable = false
      await page.getByRole('button', { name: 'Tải lại giỏ' }).click()
      await continueButton.waitFor()
      assert(!await page.getByRole('checkbox', { name: 'Chọn Hoa đặt trước TEST', exact: true }).isChecked())

      await page.goto(origin + '/checkout?items=41,999')
      await page.getByText('Danh sách thanh toán cần được chọn lại').waitFor()
      await snap('checkout-missing-line')
      await page.goto(origin + '/checkout?items=')
      await page.getByText('Danh sách thanh toán cần được chọn lại').waitFor()
      await page.goto(origin + '/checkout?items=41')
      await page.getByText(/Chưa tải được sổ địa chỉ/).waitFor()
      await page.getByText(/Chưa tải được thông tin ví/).waitFor()
      await snap('checkout-error')
      walletUnavailable = false
      addressUnavailable = false
      await page.getByRole('button', { name: 'Tải lại địa chỉ' }).click()
      await page.getByRole('button', { name: 'Tải lại số dư' }).click()
      await page.getByText('Số dư: 0đ', { exact: true }).waitFor()
      await page.locator('#checkout-date').fill(new Date(Date.now() + 2 * 86400000).toISOString().slice(0, 10))
      await page.getByRole('button', { name: /19:00-20:00/ }).click()
      await page.getByRole('radio', { name: /Chuyển khoản ngân hàng — payOS/ }).check()
      const submit = page.getByRole('button', { name: /Xác nhận đặt hàng/ })
      await page.getByText(/Đơn cần tổng thanh toán dương/).waitFor()
      assert(await submit.isDisabled())
      assert.equal(submissions.length, 0)
      rejectZero = false
      await page.getByRole('button', { name: 'Tính lại phí giao' }).click()
      const voucher = page.getByLabel('Mã ưu đãi')
      await voucher.fill('FIXTURE-EXPIRED')
      await page.getByText('Mã ưu đãi đã hết hạn.', { exact: true }).waitFor()
      assert(await submit.isDisabled())
      await voucher.clear()
      await snap('checkout')
      await submit.click()
      const confirmQuote = page.getByRole('button', { name: 'Xác nhận báo giá mới' })
      await confirmQuote.waitFor()
      assert(await submit.isDisabled())
      await confirmQuote.click()
      await page.waitForFunction(() => [...document.querySelectorAll('button')].some(button =>
        button.textContent.includes('Xác nhận đặt hàng') && !button.disabled))
      // Two submit events in one tick still produce just one request.
      await submit.evaluate(button => {
        button.dispatchEvent(new MouseEvent('click', { bubbles: true }))
        button.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      })
      const recover = page.getByRole('button', { name: 'Kiểm tra yêu cầu đặt hàng' })
      await recover.click()
      await page.getByText(/Chưa thấy đơn đã ghi/).waitFor()
      assert.equal(submissions.length, 2)
      await submit.click()
      await page.getByText(/Chưa xác nhận được phản hồi đặt hàng/).waitFor()
      assert.equal(submissions.length, 3)
      assert.equal(submissions[1], submissions[2])
      await page.reload()
      await page.getByText('Danh sách thanh toán cần được chọn lại').waitFor()
      await snap('checkout-recovery')
      orderUnavailable = true
      await recover.click()
      await page.waitForURL('**/orders/555/payment')
      await page.getByText(/Chưa tải được thông tin đơn hàng/).waitFor()
      await snap('payment-error')
      orderUnavailable = false
      const retryPayment = page.getByRole('button', { name: 'Kiểm tra lại', exact: true })
      await retryPayment.click()
      await page.getByText('Chưa xác định được kết quả', { exact: true }).waitFor()
      const paymentLink = page.getByRole('link', { name: 'Mở trang thanh toán payOS' })
      assert.equal(await paymentLink.count(), 0)
      await snap('payment-unknown')
      paymentStatus = 'PENDING'
      await retryPayment.click()
      await paymentLink.waitFor()
      await snap('payment-pending')
      paymentStatus = 'PAID'
      await retryPayment.click()
      await page.getByText('Đã thanh toán', { exact: true }).waitFor()
      assert.equal(await paymentLink.count(), 0)
      for (const [status, label] of [['FAILED','Thanh toán thất bại'], ['CANCELLED','Đã hủy thanh toán'], ['EXPIRED','Thanh toán hết hạn']]) {
        paymentStatus = status
        await retryPayment.click()
        await page.getByText(label, { exact: true }).waitFor()
        assert.equal(await paymentLink.count(), 0)
        assert.equal(await page.getByRole('button', { name: 'Tạo link VietQR' }).count(), 0)
      }
      assert.deepEqual(errors, [])
    } finally {
      await context.close()
    }
  }
  console.log('PASS QA-04 cart synchronization, checkout recovery and payment status at 390px/1440px')
}
