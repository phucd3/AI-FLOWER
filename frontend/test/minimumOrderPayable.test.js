import assert from 'node:assert/strict'
import test from 'node:test'
import { checkoutErrorMessage, voucherMinimumNotice } from '../src/utils/checkoutSchedule.js'

test('checkout shows the order floor and a verified higher method floor', () => {
  assert.equal(checkoutErrorMessage({ message: 'CHECKOUT_MINIMUM_PAYABLE' }),
    'Giá trị thanh toán tối thiểu cho mỗi đơn hàng là 1.000 ₫. Vui lòng điều chỉnh giỏ hàng hoặc ưu đãi.')
  assert.match(checkoutErrorMessage({ message: 'CHECKOUT_MINIMUM_PAYABLE', minimumPayableVnd: 3000 }), /3\.000 ₫/)
  assert.match(checkoutErrorMessage({ message: 'CHECKOUT_VOUCHER_MINIMUM_CONFLICT' }), /chọn ưu đãi khác/)
})

test('checkout explains actual discount only when it was adjusted', () => {
  assert.equal(voucherMinimumNotice({ voucher_discount_adjusted: true, minimum_payable_vnd: 1000 }),
    'Mức giảm đã được điều chỉnh để bảo đảm giá trị thanh toán tối thiểu 1.000 ₫.')
  assert.equal(voucherMinimumNotice({ voucher_discount_adjusted: false, minimum_payable_vnd: 1000 }), '')
  assert.match(voucherMinimumNotice({ minimum_payable_vnd: 2000 }, 'PAYOS'), /payOS.*2\.000 ₫/)
})

test('the fixed pilot gives a payment-method choice without inflating the total', () => {
  const message = checkoutErrorMessage({ message: 'PAYOS_PILOT_EXACT_AMOUNT_REQUIRED', minimumPayableVnd: 2000 })
  assert.match(message, /payOS chỉ nhận đơn đúng 2\.000 ₫/)
  assert.match(message, /nếu được hỗ trợ hoặc quay về giỏ/)
})
