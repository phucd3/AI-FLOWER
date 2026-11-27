import test from 'node:test'
import assert from 'node:assert/strict'
import { getAIEligibility } from '../src/utils/aiEligibility.js'

const apiVerified = {
  id: 17,
  eligible_to_order: true,
  eligibility_status: 'IN_STOCK',
  eligibility_reason: null,
  eligibility_message: 'Đã kiểm tra variant và số lượng theo tồn kho.',
  requested_quantity: 3,
  requested_unit: 'bouquets',
  requested_unit_was_explicit: true,
  selected_variant_id: 72,
  selected_variant_name: 'Bó 10 bông',
  selected_variant_order_quantity: 3,
}

const unchangedSelection = product => ({
  variantId: product.selected_variant_id ?? '',
  quantity: product.requested_quantity ?? '',
  unit: product.requested_unit ?? '',
})

test('eligible API result requires and preserves its verified variant and order quantity', () => {
  const result = getAIEligibility(apiVerified, unchangedSelection(apiVerified))
  assert.equal(result.status, 'IN_STOCK')
  assert.equal(result.eligible, true)
  assert.equal(result.canAddToCart, true)
})

test('insufficient stock is explicit and cannot be added from the AI card', () => {
  const product = { ...apiVerified, eligible_to_order: false, eligibility_status: 'INSUFFICIENT_STOCK', eligibility_reason: 'INSUFFICIENT_STOCK' }
  const result = getAIEligibility(product, unchangedSelection(product))
  assert.equal(result.label, 'Không đủ tồn kho')
  assert.equal(result.eligible, false)
  assert.equal(result.canAddToCart, false)
})

test('no matching variant is explicit and cannot be added', () => {
  const product = { ...apiVerified, eligible_to_order: false, eligibility_status: 'NO_MATCHING_VARIANT', eligibility_reason: 'NO_MATCHING_VARIANT', selected_variant_id: null, selected_variant_name: null, selected_variant_order_quantity: null }
  const result = getAIEligibility(product, unchangedSelection(product))
  assert.equal(result.status, 'NO_MATCHING_VARIANT')
  assert.match(result.label, /Không có variant phù hợp/)
  assert.equal(result.canAddToCart, false)
})

test('NOT_VERIFIED is neutral and cannot be added', () => {
  const product = { ...apiVerified, eligible_to_order: null, eligibility_status: 'NOT_VERIFIED', eligibility_reason: 'QUANTITY_NOT_SPECIFIED', requested_quantity: null, requested_unit: null, selected_variant_id: null, selected_variant_order_quantity: null }
  const result = getAIEligibility(product, unchangedSelection(product))
  assert.equal(result.status, 'NOT_VERIFIED')
  assert.equal(result.eligible, null)
  assert.equal(result.canAddToCart, false)
})

test('null eligibility never becomes eligible', () => {
  const product = { ...apiVerified, eligible_to_order: null }
  const result = getAIEligibility(product, unchangedSelection(product))
  assert.notEqual(result.eligible, true)
  assert.equal(result.canAddToCart, false)
})

test('legacy response without new fields remains neutral even with stock and variants', () => {
  const legacy = { id: 17, stock_quantity: 100, variants: [{ id: 72, name: 'Bó 10 bông', stock_quantity: 100 }] }
  const result = getAIEligibility(legacy, { variantId: '', quantity: '', unit: '' })
  assert.equal(result.status, 'NOT_VERIFIED')
  assert.equal(result.eligible, null)
  assert.equal(result.canAddToCart, false)
})

test('preorder is shown only when the API confirms the full request', () => {
  const product = { ...apiVerified, eligibility_status: 'PRE_ORDER', eligibility_message: 'Lịch đặt trước đã được xác nhận.' }
  const result = getAIEligibility(product, unchangedSelection(product))
  assert.equal(result.status, 'PRE_ORDER')
  assert.match(result.label, /Đặt trước/)
  assert.equal(result.canAddToCart, true)
})

test('changing variant, quantity, or unit invalidates the old API confirmation', () => {
  for (const selection of [
    { ...unchangedSelection(apiVerified), variantId: 73 },
    { ...unchangedSelection(apiVerified), quantity: 4 },
    { ...unchangedSelection(apiVerified), unit: 'stems' },
  ]) {
    const result = getAIEligibility(apiVerified, selection)
    assert.equal(result.status, 'NOT_VERIFIED')
    assert.equal(result.eligible, null)
    assert.equal(result.canAddToCart, false)
  }
})

test('incomplete positive API response is not presented as confirmed orderability', () => {
  const malformed = { eligible_to_order: true, eligibility_message: 'Lịch đã được xác nhận.' }
  const result = getAIEligibility(malformed, { variantId: '', quantity: '', unit: '' })
  assert.equal(result.status, 'NOT_VERIFIED')
  assert.equal(result.canAddToCart, false)
  assert.match(result.message, /không trả đủ/)
})
