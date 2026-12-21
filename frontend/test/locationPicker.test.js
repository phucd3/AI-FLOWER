import assert from 'node:assert/strict'
import test from 'node:test'
import { deliveryAddressForStorage, formatDeliveryAddress, hasLocationPin, locationSearchMatches, mergeProviderLocation } from '../src/utils/deliveryAddress.js'

const draft = { address: '48 Ngọc Trục, ngách 3', ward: 'phường Đại Mỗ', city: 'Hà Nội', district: 'Nam Từ Liêm' }
const nearby = { address: '50 Ngọc Trục, phường Đại Mỗ', street_detail: '50 Ngọc Trục',
  ward: 'phường Đại Mỗ', city: 'Hà Nội', district: 'Nam Từ Liêm', latitude: 21.0001, longitude: 105.8001,
  location_verification_token: 'synthetic-fixture-token' }

test('GPS/reverse lookup replaces old street detail instead of silently retaining the Seller address', () => {
  const result = mergeProviderLocation(draft, nearby, { preferProvider: true })
  assert.equal(result.address, '50 Ngọc Trục')
  assert.equal(result.ward, nearby.ward)
  assert.equal(result.latitude, nearby.latitude)
  assert.equal(result.longitude, nearby.longitude)
  assert.equal(result.location_verification_confirmed, false)
  assert.equal(result.location_verification_token, nearby.location_verification_token)
})

test('search selection retains manually typed house/lane detail while ward-only suggestions remain usable', () => {
  const result = mergeProviderLocation(draft, { ...nearby, address: 'phường Đại Mỗ', street_detail: '', location_verification_token: null })
  assert.equal(result.address, draft.address)
  assert.equal(result.ward, draft.ward)
  assert.equal(result.location_verification_token, '')
  assert.equal(deliveryAddressForStorage(result), '48 Ngọc Trục, ngách 3, phường Đại Mỗ')
})

test('ward-only place removes the matching unlabeled ward from typed street detail', () => {
  const typed = { ...draft, address: '48 Ngọc Trục, ngách 3, Đại Mỗ, Hà Nội', ward: '' }
  const place = { ...nearby, address: 'phường Đại Mỗ', street_detail: '', location_verification_token: null }
  const result = mergeProviderLocation(typed, place)
  assert.equal(result.address, '48 Ngọc Trục, ngách 3')
  assert.equal(result.ward, 'phường Đại Mỗ')
  assert.equal(result.location_verification_confirmed, false)
})

test('reverse lookup with only a new ward clears stale street and ward and requires manual detail', () => {
  const result = mergeProviderLocation(draft, { ...nearby, street_detail: '', address: 'phường Yên Hòa', ward: 'phường Yên Hòa', district: 'Cầu Giấy' }, { preferProvider: true })
  assert.equal(result.address, '')
  assert.equal(result.ward, 'phường Yên Hòa')
  assert.equal(result.district, 'Cầu Giấy')
  assert.equal(result.location_verification_confirmed, false)
})

test('new provider region never retains the old selected ward', () => {
  const result = mergeProviderLocation(draft, { ...nearby, city: 'Đà Nẵng', district: 'Hải Châu', ward: 'phường Hải Châu', street_detail: '12 Bạch Đằng' })
  assert.equal(result.city, 'Đà Nẵng')
  assert.equal(result.district, 'Hải Châu')
  assert.equal(result.ward, 'phường Hải Châu')
  assert.doesNotMatch(formatDeliveryAddress(result.address, result.district, result.city, result.ward), /Đại Mỗ/)
})

test('owner-confirmation proof preserves exact manual address and reports its distinct source', () => {
  const result = mergeProviderLocation(draft, { latitude: nearby.latitude, longitude: nearby.longitude,
    location_verification_token: 'owner-fixture', verification_source: 'OWNER_CONFIRMED' })
  assert.equal(result.address, draft.address)
  assert.equal(result.ward, draft.ward)
  assert.equal(result.location_verification_source, 'OWNER_CONFIRMED')
  assert.equal(result.location_verification_confirmed, false)
})

test('coordinate validation rejects coerced null/boolean/array/blank values and nonfinite or out-of-range points', () => {
  for (const invalid of [null, undefined, true, false, '', ' ', [], {}, NaN, Infinity, -Infinity, '0x10', '1e2']) {
    assert.equal(hasLocationPin(invalid, 105.8), false, String(invalid))
    assert.equal(hasLocationPin(21, invalid), false, String(invalid))
  }
  assert.equal(hasLocationPin(90.0001, 105), false)
  assert.equal(hasLocationPin(21, -180.0001), false)
  for (const pair of [[0, 0], [-90, -180], [90, 180], ['21.0001', '105.8001']]) assert.equal(hasLocationPin(...pair), true)
})

test('malformed provider place cannot put invalid coordinates or token types into form state', () => {
  for (const value of [null, [], {}, { ...nearby, latitude: null }, { ...nearby, longitude: Infinity },
    { ...nearby, city: 1 }, { ...nearby, location_verification_token: {} }]) {
    assert.throws(() => mergeProviderLocation(draft, value), TypeError)
  }
})

test('search response is validated before setting render state and duplicate references are removed', () => {
  assert.deepEqual(locationSearchMatches([]), [])
  assert.deepEqual(locationSearchMatches([{ ref_id: ' a ', label: ' Địa chỉ A ' }, { ref_id: 'a', label: 'A' }]),
    [{ ref_id: 'a', label: 'Địa chỉ A' }])
  for (const bad of [null, {}, 1, 'items', [null], [{ ref_id: 1, label: 'A' }], [{ ref_id: 'a', label: '' }]]) {
    assert.throws(() => locationSearchMatches(bad), TypeError)
  }
})
