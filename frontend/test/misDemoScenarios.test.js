import test from 'node:test'
import assert from 'node:assert/strict'
import { DEMO_MIS_DATASET, summarizeMIS } from '../src/services/misAnalytics.js'
import { getMISDemoScenario, MIS_DEMO_SCENARIOS } from '../src/services/misDemoScenarios.js'

const byId = id => getMISDemoScenario(id)
const factValue = (item, label) => item.facts.find(fact => fact.label === label)?.value

test('offline MIS has all seven requested, display-only synthetic scenarios', () => {
  assert.equal(MIS_DEMO_SCENARIOS.length, 7)
  assert.deepEqual(MIS_DEMO_SCENARIOS.map(item => item.id), [
    'no-qualifying-orders',
    'cod-delivered-unreconciled',
    'order-payment-mismatch',
    'currency-unconfirmed',
    'top-products-empty-complete',
    'top-products-unavailable',
    'top-products-incomplete',
  ])
  assert.ok(Object.isFrozen(MIS_DEMO_SCENARIOS))
  assert.ok(MIS_DEMO_SCENARIOS.every(item => Object.isFrozen(item) && Object.isFrozen(item.facts)))
})

test('no qualifying orders does not turn unresolved money or completeness into zero/empty', () => {
  const item = byId('no-qualifying-orders')
  assert.match(factValue(item, 'GMV / AOV'), /UNAVAILABLE/)
  assert.match(factValue(item, 'Top-products'), /NOT DETERMINED/)
  assert.match(item.outcome, /Không tính GMV\/AOV/)
})

test('COD delivery is separate from collection and settlement evidence', () => {
  const item = byId('cod-delivered-unreconciled')
  assert.match(factValue(item, 'Fulfillment'), /DELIVERED/)
  assert.match(factValue(item, 'Collection'), /UNCONFIRMED/)
  assert.match(factValue(item, 'Settlement / reconciliation'), /UNCONFIRMED/)
  assert.match(factValue(item, 'Monetary metrics'), /UNAVAILABLE/)
})

test('order-payment mismatch stays in review without automatic synchronization', () => {
  const item = byId('order-payment-mismatch')
  assert.equal(factValue(item, 'Order.payment_status'), 'PAID')
  assert.equal(factValue(item, 'Payment.status'), 'PENDING')
  assert.match(item.outcome, /không tự đồng bộ/)
})

test('unconfirmed currency suppresses monetary display', () => {
  const item = byId('currency-unconfirmed')
  assert.equal(factValue(item, 'Currency code'), 'UNCONFIRMED')
  assert.equal(factValue(item, 'Displayed amount'), '—')
  assert.match(factValue(item, 'GMV'), /UNAVAILABLE/)
  assert.match(factValue(item, 'AOV'), /UNAVAILABLE/)
})

test('top-products EMPTY is limited to a complete synthetic source', () => {
  const item = byId('top-products-empty-complete')
  assert.equal(factValue(item, 'Source completeness'), 'CONFIRMED — synthetic fixture only')
  assert.equal(factValue(item, 'Top-products status'), 'EMPTY')
  assert.equal(factValue(item, 'Production/API support'), 'NOT ESTABLISHED')
})

test('top-products unavailable and incomplete remain distinct', () => {
  assert.equal(factValue(byId('top-products-unavailable'), 'Top-products status'), 'UNAVAILABLE')
  assert.equal(factValue(byId('top-products-incomplete'), 'Top-products status'), 'INCOMPLETE')
})

test('scenario explorer does not populate or summarize the real demo source', () => {
  const summary = summarizeMIS(DEMO_MIS_DATASET)
  assert.equal(DEMO_MIS_DATASET.sourceMode, 'DEMO')
  assert.equal(DEMO_MIS_DATASET.orders, null)
  assert.equal(DEMO_MIS_DATASET.orderItems, null)
  assert.equal(summary.orderCount, null)
  assert.equal(summary.completedPaidOrderValue, null)
  assert.equal(summary.averageCompletedPaidOrderValue, null)
  assert.equal(summary.topProducts, null)
})

test('unknown scenario selection falls back to a labeled synthetic example', () => {
  const item = getMISDemoScenario('not-a-scenario')
  assert.equal(item.id, MIS_DEMO_SCENARIOS[0].id)
  assert.match(item.summary, /synthetic/)
})
