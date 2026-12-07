import test from 'node:test'
import assert from 'node:assert/strict'
import { walletSpendingAvailable, operationalNotice, financialActionsAvailable } from '../src/utils/operationalMode.js'

test('Commercial wallet fails closed while mode is unknown, failed or read-only', () => {
  for (const [mode,status] of [[null,'loading'],[null,'error'],[{},'ready'],[{demo_read_only:true},'ready'],[{demo_read_only:false,operations:{wallet_spending:false}},'ready']]) {
    assert.equal(walletSpendingAvailable(true,mode,status),false)
  }
})
test('Legacy Commercial and Academic contracts remain distinguishable', () => {
  assert.equal(walletSpendingAvailable(false,null,'not-applicable'),true)
  assert.equal(walletSpendingAvailable(true,{demo_read_only:false},'ready'),true)
})
test('Declared capabilities reject malformed and contradictory financial state', () => {
  for (const operations of [null, {}, [], {wallet_spending:true},
    {operational_guard:true,wallet_spending:true}, {operational_guard:false,wallet_spending:'true'}]) {
    assert.equal(walletSpendingAvailable(true,{demo_read_only:false,operations},'ready'),false)
  }
  assert.equal(walletSpendingAvailable(true,{demo_read_only:false,operations:{operational_guard:false,wallet_spending:true}},'ready'),true)
})
test('Operational notice does not claim checkout or financial release', () => {
  const message=operationalNotice({demo_read_only:false,operations:{operational_guard:true}},'ready')
  assert.match(message,/chưa được mở/);assert.doesNotMatch(message,/trình diễn/)
  assert.equal(operationalNotice({demo_read_only:true},'ready'),'')
  assert.match(operationalNotice(null,'error'),/Chưa kiểm tra/)
})
test('Financial actions fail closed on loading, error, Demo and invalid capabilities', () => {
  for (const [mode,status] of [[null,'loading'],[null,'error'],[{},'ready'],[{demo_read_only:true},'ready'],
    [{demo_read_only:false,operations:{}},'ready'],[{demo_read_only:false,operations:{operational_guard:true,financial_decisions:true}},'ready'],
    [{demo_read_only:false,operations:{operational_guard:false,financial_decisions:'true'}},'ready']]) {
    assert.equal(financialActionsAvailable(true,mode,status),false)
  }
  assert.equal(financialActionsAvailable(true,{demo_read_only:false},'ready'),true)
  assert.equal(financialActionsAvailable(false,null,'not-applicable'),true)
})
