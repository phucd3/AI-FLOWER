import test from 'node:test'
import assert from 'node:assert/strict'
import { summarizeSellerOrders } from '../src/utils/sellerOrderSummary.js'

test('an unavailable order request does not produce zero KPIs', () => {
  assert.equal(summarizeSellerOrders([], false), null)
})

test('a successfully loaded empty list produces legitimate zero KPIs', () => {
  assert.deepEqual(summarizeSellerOrders([], true), {
    total: 0,
    active: 0,
    overdue: 0,
    revenue: 0,
    settled: 0,
  })
})

test('loaded seller orders calculate active, overdue, and revenue totals', () => {
  const now = new Date('2026-11-18T12:00:00')
  const orders = [
    { status: 'READY', requested_delivery_date: '2026-11-17', requested_time_slot: '10:00-11:00', seller_payout: '100000' },
    { status: 'FAILED', requested_delivery_date: '2026-11-17', requested_time_slot: '08:00-09:00', seller_payout: '70000' },
    { status: 'CANCELLED', requested_delivery_date: '2026-11-18', requested_time_slot: '13:00-14:00', seller_payout: '50000' },
    { status: 'DELIVERED', requested_delivery_date: '2026-11-17', requested_time_slot: '09:00-10:00', seller_payout: '25000', settled_revenue: '24000' },
  ]

  assert.deepEqual(summarizeSellerOrders(orders, true, now), {
    total: 4,
    active: 1,
    overdue: 1,
    revenue: 100000,
    settled: 24000,
  })
})
