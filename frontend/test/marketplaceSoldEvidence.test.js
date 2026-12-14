import test from 'node:test'
import assert from 'node:assert/strict'
import { productSoldEvidence, soldQuantityLabel } from '../src/utils/storefrontProduct.js'

test('unknown or malformed partial sale proof never becomes verified zero', () => {
  for (const value of [null, undefined, '', false, NaN, 0, -1]) {
    assert.equal(soldQuantityLabel(value, 'PARTIAL'), 'Đã bán: chưa đủ dữ liệu xác minh')
  }
  assert.equal(soldQuantityLabel(1, 'PARTIAL'), 'Đã xác minh 1 đã bán')
  assert.equal(soldQuantityLabel(0, 'NONE'), 'Đã bán 0')
  assert.equal(soldQuantityLabel(3, 'NONE'), 'Đã bán: chưa xác định')
  assert.equal(soldQuantityLabel(0, 'UNKNOWN'), 'Đã bán: chưa xác định')
})

test('AI quantity and proof come from one observation without stale catalogue mixing', () => {
  const oldCatalogue = { sold_quantity: 12, sold_quantity_status: 'VERIFIED' }
  assert.deepEqual(productSoldEvidence({ sold_quantity: null, sold_quantity_status: 'UNAVAILABLE' }, oldCatalogue),
    { value: null, status: 'UNAVAILABLE' })
  assert.deepEqual(productSoldEvidence({ sold_quantity_status: 'PARTIAL' }, oldCatalogue),
    { value: null, status: 'PARTIAL' })
  assert.deepEqual(productSoldEvidence({}, oldCatalogue), { value: 12, status: 'VERIFIED' })
  assert.deepEqual(productSoldEvidence(null, null), { value: null, status: null })
})
