import test from 'node:test'
import assert from 'node:assert/strict'
import { vehicleTypeLabel } from '../src/utils/vehicleType.js'

test('driver vehicle labels translate known codes and preserve custom descriptions', () => {
  for (const value of ['MOTORBIKE', 'motorcycle', ' MOTORBIKE ']) assert.equal(vehicleTypeLabel(value), 'Xe máy')
  assert.equal(vehicleTypeLabel('BICYCLE'), 'Xe đạp')
  assert.equal(vehicleTypeLabel('CAR'), 'Ô tô')
  assert.equal(vehicleTypeLabel('Xe máy Honda Wave'), 'Xe máy Honda Wave')
  for (const value of [null, undefined, ' ']) assert.equal(vehicleTypeLabel(value), 'Chưa cập nhật phương tiện')
})
