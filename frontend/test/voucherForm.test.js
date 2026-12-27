import test from 'node:test'
import assert from 'node:assert/strict'
import { newVoucher, vietnamWallTime, voucherError, voucherPayload, voucherStatus } from '../src/utils/voucherForm.js'
import { voucherDateTime } from '../src/utils/vietnamTime.js'

const shops = [{ id: 4, name: 'TEST Shop' }]
const products = new Map([[7, { shop_id: 4 }], [8, { shop_id: 5 }]])
const variants = new Map([[11, { shop_id: 4 }], [12, { shop_id: 5 }]])
const seller = { role: 'SELLER', shops, products, variants }
const valid = { ...newVoucher('SELLER', shops[0]), code: ' test-fixed ', name: 'Hoa mùa hè', discount_type: 'FIXED', discount_value: '1000' }

test('voucher writes a whole VND fixed discount with exact shop and count values', () => {
  const result = voucherPayload({ ...valid, selection: 'SELECTED', product_ids: [7], variant_ids: [11],
    funded_by: 'SELLER', budget_vnd: '50000', usage_limit: '12', starts_at: '2026-12-29T09:20' }, seller)
  assert.deepEqual(result, {
    body: { code: 'TEST-FIXED', name: 'Hoa mùa hè', discount_type: 'FIXED', discount_value: '1000',
      scope: 'SHOP', shop_id: 4, is_active: true, funded_by: 'SELLER', budget_vnd: 50000, usage_limit: 12,
      per_customer_limit: 1, starts_at: '2026-12-29T09:20:00+07:00', product_ids: [7], variant_ids: [11] },
    errors: {},
  })
})

test('voucher rejects invalid decimal input, inactive selection and limits while preserving all-shop scope', () => {
  for (const discount_value of ['0', '-1', '10e2', '1000,75', 'Infinity', '1.001', '10000000000', '1000.75', '1000.00', ' 1000 ', '00000000001']) {
    assert.ok(voucherPayload({ ...valid, discount_value }, seller).errors.discount_value)
  }
  assert.ok(voucherPayload({ ...valid, discount_type: 'PERCENTAGE', discount_value: '100.01' }, seller).errors.discount_value)
  assert.ok(voucherPayload({ ...valid, usage_limit: '4', per_customer_limit: '5' }, seller).errors.per_customer_limit)
  assert.ok(voucherPayload({ ...valid, code: 'BAD\u200bCODE' }, seller).errors.code)
  assert.ok(voucherPayload({ ...valid, selection: 'SELECTED' }, seller).errors.product_ids)
  assert.deepEqual(voucherPayload(valid, seller).errors, {})
  assert.equal(voucherPayload(valid, seller).body.product_ids, undefined)
})

test('a Seller cannot submit outside their shops or request platform funding', () => {
  assert.ok(voucherPayload({ ...valid, shop_id: '5' }, seller).errors.shop_id)
  assert.ok(voucherPayload({ ...valid, scope: 'PLATFORM' }, seller).errors.shop_id)
  assert.ok(voucherPayload({ ...valid, funded_by: 'PLATFORM', budget_vnd: '5000' }, seller).errors.funded_by)
  assert.ok(voucherPayload({ ...valid, selection: 'SELECTED', product_ids: [8], variant_ids: [12],
    funded_by: 'SELLER', budget_vnd: '5000' }, seller).errors.variant_ids)
  assert.ok(voucherPayload({ ...valid, selection: 'SELECTED', product_ids: [7, 7], funded_by: 'SELLER', budget_vnd: '5000' }, seller).errors.product_ids)
})

test('Academic vouchers accept fractional percentages and require whole VND values', () => {
  const academy = { ...seller, academic: true }
  const funding = { funded_by: 'SELLER', budget_vnd: '10000' }
  const fixed = voucherPayload({ ...valid, ...funding, discount_value: '1000.75', min_subtotal: '6000.50', max_discount: '4000.20' }, academy)
  for (const name of ['discount_value', 'min_subtotal', 'max_discount']) assert.ok(fixed.errors[name])
  const percent = voucherPayload({ ...valid, ...funding, discount_type: 'PERCENTAGE', discount_value: '7.25',
    min_subtotal: '6000', max_discount: '4000' }, academy)
  assert.deepEqual(percent.errors, {})
})

test('real calendar boundaries and response field errors match the contract', () => {
  assert.equal(vietnamWallTime('2028-02-29T12:30'), '2028-02-29T12:30:00+07:00')
  assert.equal(vietnamWallTime('29/02/2028 12:30'), '2028-02-29T12:30:00+07:00')
  assert.equal(voucherDateTime('2028-02-29T17:00:00Z'), '01/03/2028 00:00')
  assert.equal(voucherDateTime('2028-02-29T17:00:00'), '01/03/2028 00:00')
  assert.equal(vietnamWallTime('2026-02-29T12:30'), null)
  assert.equal(vietnamWallTime('2026-12-29T25:30'), null)
  assert.equal(vietnamWallTime('31/12/1999 23:59'), null)
  assert.equal(vietnamWallTime('01/01/2101 00:00'), null)
  assert.equal(vietnamWallTime('01/01/2000 00:00'), '2000-01-01T00:00:00+07:00')
  assert.equal(vietnamWallTime('31/12/2100 23:59'), '2100-12-31T23:59:00+07:00')
  assert.ok(voucherPayload({ ...valid, starts_at: '2026-12-29T12:30', ends_at: '2026-12-28T12:30' }, seller).errors.ends_at)
  assert.deepEqual(voucherError({ status: 409, message: 'Mã voucher đã tồn tại' }), { code: 'Mã voucher đã tồn tại.' })
  assert.deepEqual(Object.keys(voucherError({ status: 422, validationIssues: [
    { loc: ['body', 'usage_limit'], type: 'int_type' }, { loc: ['body', '__proto__'], type: 'extra_forbidden' },
  ] })), ['usage_limit'])
})

test('voucher statuses distinguish schedule and quota from an effective voucher', () => {
  const now = Date.parse('2026-12-12T14:00:00Z')
  assert.equal(voucherStatus({ is_active: false }, now), 'Chưa hiệu lực')
  assert.equal(voucherStatus({ is_active: true, ends_at: '2026-12-12T13:30:00' }, now), 'Đã hết hạn')
  assert.equal(voucherStatus({ is_active: true, starts_at: '2026-12-12T15:30:00' }, now), 'Chưa bắt đầu')
  assert.equal(voucherStatus({ is_active: true, usage_limit: 2, used_count: 2 }, now), 'Đã hết lượt')
  assert.equal(voucherStatus({ is_active: true, usage_limit: 2, used_count: 1 }, now), 'Đang hiệu lực')
})
