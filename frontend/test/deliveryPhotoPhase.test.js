import test from 'node:test'
import assert from 'node:assert/strict'
import { deliveryPhotoPhaseLabel } from '../src/utils/deliveryPhotoPhase.js'

test('pickup photos receive the shop handoff label', () => {
  assert.equal(deliveryPhotoPhaseLabel('PICKUP'), 'Ảnh nhận hàng tại shop')
})

test('delivery photos receive the customer handoff label', () => {
  assert.equal(deliveryPhotoPhaseLabel('DELIVERY'), 'Ảnh giao hàng')
})

test('missing or unsupported phase metadata is explicitly unknown', () => {
  for (const phase of [undefined, null, '', 'LEGACY', 'pickup', 'OTHER']) {
    assert.equal(deliveryPhotoPhaseLabel(phase), 'Không xác định loại ảnh')
  }
})
