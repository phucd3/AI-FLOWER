import assert from 'node:assert/strict'
import test from 'node:test'
import { maskEmail, maskPhone } from '../src/utils/privacy.js'

test('email masking exposes only a short prefix and the domain', () => {
  assert.equal(maskEmail('nguyen@gmail.com'), 'ng****@gmail.com')
  assert.equal(maskEmail('a@example.com'), 'a**@example.com')
  assert.equal(maskEmail('name@invalid@example.com'), '***')
  assert.equal(maskEmail(' First Last @example.com '), '***')
  assert.equal(maskEmail(null), '')
})

test('phone masking keeps the prefix and last two digits without returning the original number', () => {
  assert.equal(maskPhone('09 0000 0034'), '09******34')
  assert.equal(maskPhone('+84 912 345 678'), '84*******78')
  assert.equal(maskPhone('123456'), '***')
  assert.equal(maskPhone(''), '')
})
