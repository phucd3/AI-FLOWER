import test from 'node:test'
import assert from 'node:assert/strict'
import { driverCashStep } from '../src/utils/codHandoff.js'
import { roleHome, loginDestination } from '../src/utils/roleHome.js'
import { evidenceURL, absoluteMedia } from '../src/services/media.js'

const amounts = { goods_amount:'90.00', delivery_fee:'10.00', total:'100.00' }
const job = (status, details) => ({status, cod:{...amounts, ...details}})

test('pickup offers only goods and collection offers goods plus freight only after delivery', () => {
  assert.equal(driverCashStep(job('ARRIVED_AT_SHOP'), true).amount, '90.00')
  assert.equal(driverCashStep(job('ARRIVED_AT_SHOP'), false), null)
  assert.equal(driverCashStep(job('DELIVERED'), false).amount, '100.00')
  assert.equal(driverCashStep(job('DELIVERED'), true), null)
  assert.equal(driverCashStep({status:'DELIVERED'}, false), null)
})

test('driver can replace rejected advance evidence after pickup and cannot repeat pending or approved evidence', () => {
  assert.equal(driverCashStep(job('DRIVER_TO_CUSTOMER', {advance_state:'REJECTED'}), true).canSubmit, true)
  for (const state of ['PENDING','APPROVED']) {
    assert.equal(driverCashStep(job('ARRIVED_AT_SHOP', {advance_state:state}), true).canSubmit, false)
    assert.equal(driverCashStep(job('DELIVERED', {collection_state:state}), false).canSubmit, false)
  }
  assert.equal(driverCashStep(job('FAILED', {advance_state:'REJECTED'}), true).canSubmit, false)
})

test('role landing and guarded-route redirects return drivers to their workspace', () => {
  assert.equal(roleHome('DRIVER'), '/driver')
  assert.equal(loginDestination('DRIVER', '/admin'), '/driver')
  assert.equal(loginDestination('CUSTOMER', '/driver'), '/')
  assert.equal(loginDestination('CUSTOMER', '/checkout'), '/checkout')
})

test('protected image URLs resolve only to the configured API evidence endpoints', () => {
  const origin = 'https://store.example.com'
  const base = 'https://api.example.com/api/v1'
  assert.equal(evidenceURL('/api/v1/delivery-photos/13/content', base, origin), base + '/delivery-photos/13/content')
  assert.equal(evidenceURL('/admin/cod-collection/reports/2/evidence', '/api/v1', origin), origin + '/api/v1/admin/cod-collection/reports/2/evidence')
  assert.throws(() => evidenceURL('https://media.example.com/api/v1/delivery-photos/13/content', base, origin))
  const claim='/orders/external/parcels/12/claims/documents/'+'a'.repeat(32)
  assert.equal(evidenceURL('/api/v1'+claim,base,origin),base+claim)
  for(const bad of [claim.replace('/12/','/0/'),claim+'/public',claim.replace('a'.repeat(32),'../secret'), 'https://other.example.com/api/v1'+claim])assert.throws(()=>evidenceURL(bad,base,origin))
  assert.equal(absoluteMedia('/media/products/1.png'), '/media/products/1.png')
})
