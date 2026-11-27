import test from 'node:test'
import assert from 'node:assert/strict'
import { DEMO_MIS_DATASET, loadMISDataset, summarizeMIS } from '../src/services/misAnalytics.js'

test('demo source is explicitly labeled and contains no fabricated metrics input', () => {
  const dataset = loadMISDataset()
  const summary = summarizeMIS(dataset)

  assert.equal(dataset.sourceMode, 'DEMO')
  assert.equal(dataset.sourceStatus, 'NOT_CONFIGURED')
  assert.equal(dataset.orders, null)
  assert.equal(summary.orderCount, null)
  assert.equal(summary.completedPaidOrderValue, null)
  assert.equal(summary.averageCompletedPaidOrderValue, null)
  assert.equal(summary.productCount, null)
  assert.equal(summary.shopCount, null)
})

test('unknown data source is rejected instead of falling through to API or production', () => {
  assert.throws(() => loadMISDataset('PRODUCTION'), /MIS source is not configured/)
  assert.equal(DEMO_MIS_DATASET.orders, null)
})

test('only delivered and paid orders contribute to completed value and average', () => {
  const dataset = {
    sourceMode: 'SYNTHETIC_TEST_ONLY',
    sourceStatus: 'TEST_FIXTURE',
    currencyCode: 'VND',
    minorUnitScale: 0,
    orders: [
      { id: 1, status: 'DELIVERED', payment_status: 'PAID', total_amount: 100 },
      { id: 2, status: 'DELIVERED', payment_status: 'PAID', total_amount: 200 },
      { id: 3, status: 'CANCELLED', payment_status: 'PAID', total_amount: 900 },
      { id: 4, status: 'DELIVERED', payment_status: 'FAILED', total_amount: 700 },
      { id: 5, status: 'PREPARING', payment_status: 'PAID', total_amount: 600 },
    ],
    orderItems: [
      { order_id: 1, product_id: 10, product_name: 'Test flower', quantity: 2, line_total: 100 },
      { order_id: 2, product_id: 10, product_name: 'Test flower', quantity: 1, line_total: 200 },
      { order_id: 3, product_id: 10, product_name: 'Test flower', quantity: 90, line_total: 900 },
    ],
    products: [{ id: 10, status: 'ACTIVE' }, { id: 11, status: 'HIDDEN' }],
    shops: [{ id: 20, status: 'ACTIVE' }],
  }

  const summary = summarizeMIS(dataset)
  assert.equal(summary.orderCount, 5)
  assert.equal(summary.completedPaidOrderCount, 2)
  assert.equal(summary.completedPaidOrderValue, '300')
  assert.equal(summary.averageCompletedPaidOrderValue, '150')
  assert.equal(summary.productCount, 1)
  assert.equal(summary.shopCount, 1)
  assert.equal(summary.topProducts[0].quantity, 3)
  assert.equal(summary.topProducts[0].gross_line_value_before_order_adjustments, '300')
})

test('missing amount fields remain unavailable instead of being counted as zero', () => {
  const summary = summarizeMIS({
    sourceMode: 'SYNTHETIC_TEST_ONLY',
    currencyCode: 'VND',
    minorUnitScale: 0,
    orders: [{ id: 1, status: 'DELIVERED', payment_status: 'PAID' }],
    orderItems: [{ order_id: 1, product_id: 10, product_name: 'Test flower', quantity: 1 }],
  })

  assert.equal(summary.completedPaidOrderCount, 1)
  assert.equal(summary.completedPaidOrderValue, null)
  assert.equal(summary.averageCompletedPaidOrderValue, null)
  assert.equal(summary.topProducts, null)
})

test('money metrics stay unavailable without an explicit currency contract', () => {
  const summary = summarizeMIS({
    sourceMode: 'SYNTHETIC_TEST_ONLY',
    orders: [{ id: 1, status: 'DELIVERED', payment_status: 'PAID', total_amount: '125.00' }],
  })

  assert.equal(summary.completedPaidOrderCount, 1)
  assert.equal(summary.currencyCode, null)
  assert.equal(summary.completedPaidOrderValue, null)
  assert.equal(summary.averageCompletedPaidOrderValue, null)
})

test('duplicate or unidentified order IDs suppress order-level summaries', () => {
  const summary = summarizeMIS({
    sourceMode: 'SYNTHETIC_TEST_ONLY',
    currencyCode: 'VND',
    minorUnitScale: 0,
    orders: [
      { id: 1, status: 'DELIVERED', payment_status: 'PAID', total_amount: 100 },
      { id: 1, status: 'DELIVERED', payment_status: 'PAID', total_amount: 100 },
    ],
  })

  assert.equal(summary.orderCount, null)
  assert.equal(summary.statusCounts, null)
  assert.equal(summary.completedPaidOrderCount, null)
  assert.equal(summary.completedPaidOrderValue, null)
})

test('simulated dataset is explicitly labeled and calculates consistent KPIs', () => {
  const dataset = loadMISDataset('SIMULATED')
  const summary = summarizeMIS(dataset)

  assert.equal(dataset.sourceMode, 'SIMULATED')
  assert.equal(dataset.sourceStatus, 'DEMO_SIMULATED')
  assert.match(dataset.provenance, /SIMULATED DEMO DATA — NOT REAL TRANSACTIONS/)
  assert.equal(summary.orderCount, 12)
  assert.equal(summary.completedPaidOrderCount, 8)
  assert.equal(summary.completedPaidOrderValue, '4030000')
  assert.equal(summary.averageCompletedPaidOrderValue, '503750')
  assert.equal(summary.productCount, 8)
  assert.equal(summary.shopCount, 3)
  assert.equal(summary.statusCounts.DELIVERED, 8)
  assert.equal(summary.topProducts.length, 7)
  assert.equal(summary.topProducts[0].product_name, 'Bó Hoa Hồng Đỏ Romance')
})

