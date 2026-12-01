import assert from 'node:assert/strict'
import test from 'node:test'
import { purchaseLimit, productPrice, formatProductPrice } from '../src/utils/storefrontProduct.js'
import { maxVnd, parseSearchQuery, searchQuery } from '../src/utils/storefrontSearch.js'

test('offer price uses priced purchasable variants regardless of order', () => {
  const stock = (price, quantity, active = true) => ({ price, stock_quantity: quantity, is_active: active, availability_type: 'IN_STOCK' })
  assert.deepEqual(productPrice({ variants: [stock(600000, 2), stock(200000, 2), stock(10000, 5, false), stock(100000, 0)] }),
    { min: 200000, max: 600000 })
  assert.equal(productPrice({ base_price: 500000, variants: [stock(null, 8), stock(90000, 0)] }), null)
  assert.equal(formatProductPrice(null), 'Chưa có giá mua')
})

test('inventory limit applies to sellable stock, not future capacity', () => {
  assert.equal(purchaseLimit({ availability_type: 'IN_STOCK', stock_quantity: 2 }), 2)
  for (const kind of ['PRE_ORDER', 'MADE_TO_ORDER']) {
    assert.equal(purchaseLimit({ availability_type: kind, stock_quantity: 0 }), Infinity)
    assert.equal(purchaseLimit({ availability_type: kind, is_active: false }), 0)
  }
})

test('budget limits remain whole, nonnegative and conservative', () => {
  assert.equal(parseSearchQuery('hồng đỏ dưới 500.000đ tối đa 200k').queryMax, 200000)
  assert.equal(parseSearchQuery('dưới 1,5 triệu').queryMax, 1500000)
  assert.equal(parseSearchQuery('dưới -200k').invalidBudget, true)
  assert.deepEqual(parseSearchQuery('Bó hồng đỏ').tokens, ['hong', 'do'])
  for (const value of ['-1', '10.5', '1e9', 'NaN', 'Infinity', '1'.repeat(16)]) assert.equal(maxVnd(value), null)
  assert.equal(maxVnd(' 0 '), 0)
  assert.equal(searchQuery('  hồng  đỏ  '), 'hồng đỏ')
  assert.equal(searchQuery('a'.repeat(201)).length, 200)
})
