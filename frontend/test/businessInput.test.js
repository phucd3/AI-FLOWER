import test from 'node:test'
import assert from 'node:assert/strict'
import { deliveryInputError, validCatalogPrice, validInventory } from '../src/utils/businessInput.js'

test('address text guards preserve numbers and multiline notes', () => {
  for (const address of ['     ', '1234 ', '12345\u200b', '12345\0', 'x'.repeat(256)])
    assert.ok(deliveryInputError({ address }))
  assert.equal(deliveryInputError({ address: '123 Huế', district: 'Quận 1', note: 'A\nB' }), '')
  assert.ok(deliveryInputError({ address: '123 Huế', note: 'A\0B' }))
  assert.ok(deliveryInputError({ address: '123 Huế', city: 'x'.repeat(101) }))
})

test('plain decimal, free options and unchanged historical prices', () => {
  for (const value of ['', null, -1, 0, '1e3', '1,000', true, NaN, Infinity, '1.001', 1e10])
    assert.equal(validCatalogPrice(value, undefined, 0.01, false), false)
  assert.equal(validCatalogPrice(0, undefined, 0, true), true)
  assert.equal(validCatalogPrice('1.25', undefined, 0.01, true), false)
  assert.equal(validCatalogPrice('1.25', '1.25', 0.01, true), true)
  assert.equal(validCatalogPrice('1.25', undefined, 0.01, false), true)
})

test('inventory is an unsigned bounded integer before numeric conversion', () => {
  for (const v of ['', '-1', '1e3', true, '1.0', 1.5, 2147483648]) assert.equal(validInventory(v), false)
  assert.equal(validInventory('0'), true)
  assert.equal(validInventory('0', 1), false)
  assert.equal(validInventory('2147483647'), true)
})
