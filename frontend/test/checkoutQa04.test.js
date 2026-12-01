import assert from 'node:assert/strict'
import test from 'node:test'
import { checkoutSelection, cartLineStatus, cartSelectionSignature, readCheckoutAttempt, saveCheckoutAttempt, checkoutFingerprint } from '../src/utils/cartCheckout.js'

test('selection distinguishes missing parameter from malformed explicit sets', () => {
  assert.deepEqual(checkoutSelection(new URLSearchParams()), { ids: null, error: false })
  for (const query of ['items=', 'items=0', 'items=1,', 'items=1&items=2', 'items=1e2', 'items=2147483648']) {
    assert.deepEqual(checkoutSelection(new URLSearchParams(query)), { ids: [], error: true })
  }
  assert.deepEqual(checkoutSelection(new URLSearchParams('items=3,2,3')), { ids: [3, 2], error: false })
})

test('line availability and cart confirmation reflect actual quantity', () => {
  const item = { cartId: 1, quantity: 2, lineTotal: 200000, selectedVariant: { availability_type: 'IN_STOCK', stock_quantity: 1 } }
  assert.equal(cartLineStatus(item).canCheckout, false)
  assert.equal(cartLineStatus({ ...item, quantity: 1 }).canCheckout, true)
  assert.equal(cartLineStatus({ ...item, commerceIssue: 'SHOP_INACTIVE' }).canCheckout, false)
  for (const kind of ['PRE_ORDER', 'MADE_TO_ORDER']) {
    assert.equal(cartLineStatus({ ...item, selectedVariant: { availability_type: kind, stock_quantity: 0 } }).canCheckout, true)
  }
  assert.notEqual(cartSelectionSignature([item]), cartSelectionSignature([{ ...item, quantity: 3 }]))
})

test('pending attempts retain only fingerprint and key and are scoped per account', async () => {
  const storage = new Map()
  globalThis.sessionStorage = { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value), removeItem: key => storage.delete(key) }
  const fingerprintHash = await checkoutFingerprint({ recipient_name: 'Fixture Person', cart_item_ids: [3], payment_method: 'COD' })
  const attempt = { accountId: 1, key: 'fixture', fingerprintHash }
  saveCheckoutAttempt(attempt, 1)
  assert.deepEqual(readCheckoutAttempt(1), attempt)
  assert.equal(readCheckoutAttempt(2), null)
  assert(![...storage.values()].join('').includes('Fixture Person'))
  saveCheckoutAttempt(null, 1)
  assert.equal(readCheckoutAttempt(1), null)
})
