import test from 'node:test'
import assert from 'node:assert/strict'
import { groupCheckoutLines, mixedCheckoutAvailable, mixedMoney, mixedTotals } from '../src/utils/mixedCheckout.js'
import { readCheckoutAttempt, saveCheckoutAttempt } from '../src/utils/cartCheckout.js'

const line = (cartId,shopId,shipping_method) => ({
  cartId, shopId, shop: 'Shop '+shopId, selectedVariant: { shipping_method }
})

test('groups preserve same-Shop delivery differences and do not mix Shops', () => {
  const groups = groupCheckoutLines([line(4,2,'EXTERNAL'),line(3,1,'BOTH'),line(2,1,'EXTERNAL'),line(1,1,'INTERNAL')], {3:'EXTERNAL'})
  assert.deepEqual(groups.map(({key,ids}) => ({key,ids})), [
    {key:'1-external',ids:[2,3]}, {key:'1-internal',ids:[1]}, {key:'2-external',ids:[4]}
  ])
  assert.deepEqual(groupCheckoutLines([line(1,0,'EXTERNAL')]), [])
  assert.deepEqual(groupCheckoutLines([line(1,1,'UNSUPPORTED')]), [])
})

test('explicit TEST capability and guard readiness gate grouped UI', () => {
  const mode = { mixed_checkout_enabled:true, demo_read_only:false }
  assert.equal(mixedCheckoutAvailable(true, mode, 'ready'), true)
  assert.equal(mixedCheckoutAvailable(true, {...mode, demo_read_only:true}, 'ready'), false)
  assert.equal(mixedCheckoutAvailable(true, {...mode, operations:{operational_guard:true}}, 'ready'), false)
  assert.equal(mixedCheckoutAvailable(true, {...mode, mixed_checkout_enabled:undefined}, 'ready'), false)
  assert.equal(mixedCheckoutAvailable(true, mode, 'loading'), false)
  assert.equal(mixedCheckoutAvailable(false, mode, 'ready'), false)
})

test('grand totals separate COD and prepaid and count only confirmed monetary states', () => {
  const groups = [{key:'prepaid'},{key:'cod'},{key:'expired'},{key:'refunded'},{key:'unknown'}]
  const summaries = {
    prepaid: {orderId:4, amount:899999, method:'PAYOS', orderStatus:'PENDING_PAYMENT',paymentStatus:'UNPAID'},
    cod: {amount:'500001.00', method:'COD', expiresAt:101},
    expired: {amount:5, method:'WALLET', expiresAt:100},
    refunded: {orderId:3, amount:100000, method:'COD', paymentStatus:'PARTIALLY_REFUNDED'},
    unknown: {amount:1,method:'CUSTOM', expiresAt:101}
  }
  assert.deepEqual(mixedTotals(groups,summaries,100), {prepaid:899999,cod:500001,counted:2})
  assert.deepEqual(mixedTotals(groups,summaries,101), {prepaid:899999,cod:0,counted:1})
  for (const invalid of [null, '', '10.1', '1e2', Number.MAX_SAFE_INTEGER+1, -1]) assert.equal(mixedMoney(invalid), null)
})

test('group recovery uses only the account/selection key and cannot clear peer attempts', t => {
  const storage = new Map()
  t.mock.method(globalThis, 'String', String).mock.restore()
  const original = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  Object.defineProperty(globalThis, 'sessionStorage', {
    configurable:true, value:{
      getItem: key => storage.get(key) ?? null,
      setItem: (key,value) => storage.set(key,value),
      removeItem: key => storage.delete(key)
    }
  })
  t.after(() => original ? Object.defineProperty(globalThis,'sessionStorage',original) : delete globalThis.sessionStorage)
  const external = {key:'external',accountId:2,fingerprintHash:'digest-one'}
  const internal = {key:'internal',accountId:2,fingerprintHash:'digest-two'}
  saveCheckoutAttempt({key:'regular',accountId:2},2)
  assert.equal(readCheckoutAttempt(2,'mixed-external'),null)
  saveCheckoutAttempt(external,2,'mixed-external')
  saveCheckoutAttempt(internal,2,'mixed-internal')
  assert.deepEqual(readCheckoutAttempt(2,'mixed-external'),external)
  assert.equal(readCheckoutAttempt(3,'mixed-external'),null)
  saveCheckoutAttempt(null,2,'mixed-external')
  assert.equal(readCheckoutAttempt(2,'mixed-external'),null)
  assert.deepEqual(readCheckoutAttempt(2,'mixed-internal'),internal)
  assert.equal(readCheckoutAttempt(2).key,'regular')
})
