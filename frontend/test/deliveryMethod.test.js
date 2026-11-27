import test from 'node:test'
import assert from 'node:assert/strict'
import { deliveryMethodLabel } from '../src/utils/deliveryMethod.js'

test('delivery methods display the same two names for current and historical orders', () => {
  for (const code of ['STANDARD', 'SCHEDULED']) assert.equal(deliveryMethodLabel(code), 'Giao tiêu chuẩn')
  for (const code of ['FAST', 'EXPRESS']) assert.equal(deliveryMethodLabel(code), 'Giao nhanh')
  for (const code of [undefined, null, '', 'OTHER']) assert.equal(deliveryMethodLabel(code), 'Chưa xác định phương thức giao')
})
