import assert from 'node:assert/strict'
import test from 'node:test'
import { reconciliationAmounts, reconciliationMoney } from '../src/services/reconciliationAmounts.js'

test('missing/nonfinite/malformed money is explicit unknown; a real zero remains zero', () => {
  for (const value of [undefined,null,'',' ',NaN,Infinity,-Infinity,'NaN','Infinity',true,false,[],{},'0x10']) {
    assert.equal(reconciliationMoney(value),'Chưa xác định')
  }
  for (const value of [0,'0','0.00']) assert.match(reconciliationMoney(value),/^0\s/)
  assert.match(reconciliationMoney('1234.56'),/1\.234,56/)
  assert.match(reconciliationMoney('9007199254740993'),/9\.007\.199\.254\.740\.993/)
})
test('a refund total needs both known components, never NaN or a fabricated zero', () => {
  for (const details of [undefined,{}, {goods:0}, {freight:0}, {goods:null,freight:0},
    {goods:0,freight:undefined}, {goods:Infinity,freight:0}, {goods:'',freight:0}]) {
    assert.deepEqual(reconciliationAmounts({kind:'REFUND',details}),{amount:null,fundingTotal:null,complete:false})
  }
  assert.equal(reconciliationAmounts({kind:'REFUND',details:{goods:0,freight:0}}).amount,0)
  assert.equal(reconciliationAmounts({kind:'REFUND',details:{goods:'1.25',freight:'0.75'}}).amount,2)
  assert.equal(reconciliationAmounts({kind:'REFUND',details:{goods:12.345,freight:0.001}}).amount,Math.round((12.345+0.001)*100)/100)
})
test('non-refund fallback and historical fractions preserve the existing known-value contract', () => {
  assert.equal(reconciliationAmounts({kind:'SHIPPING',details:{actual:'12.34'}}).amount,12.34)
  assert.equal(reconciliationAmounts({kind:'REFUND_DEBT',details:{amount:0,actual:10}}).amount,0)
  assert.equal(reconciliationAmounts({kind:'SHIPPING',details:{amount:null,actual:2.5}}).amount,2.5)
  for (const value of [null,undefined,NaN,'Infinity','']) assert.equal(reconciliationAmounts({kind:'SHIPPING',details:{actual:value}}).complete,false)
})
test('a partial funding-return projection cannot authorize a monetary decision', () => {
  const row={kind:'REFUND',details:{goods:0,freight:0}}
  for (const funding_return of [{},{seller_vnd:0},{seller_vnd:null,platform_vnd:0},{seller_vnd:0,platform_vnd:Infinity}]) {
    assert.equal(reconciliationAmounts({...row,funding_return}).complete,false)
  }
  assert.deepEqual(reconciliationAmounts({...row,funding_return:{seller_vnd:'0',platform_vnd:'100.25'}}),{amount:0,fundingTotal:100.25,complete:true})
  assert.equal(reconciliationAmounts({kind:'REFUND',details:{goods:Number.MAX_VALUE,freight:Number.MAX_VALUE}}).complete,false)
})
