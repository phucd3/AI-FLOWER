import test from 'node:test'
import assert from 'node:assert/strict'
import { customerDeliveryJobLabel, getCustomerOrderProgress } from '../src/utils/customerOrderProgress.js'

const orderFor = (status, jobStatuses = []) => ({
  status,
  seller_orders: jobStatuses.map(jobStatus => ({ delivery: { job: jobStatus ? { status: jobStatus } : null } })),
})

test('customer tracking labels cover each DeliveryJob state', () => {
  const expected = {
    CREATED: 'Đang chờ xử lý, chưa phân công tài xế',
    SEARCHING_DRIVER: 'Đang tìm tài xế',
    DRIVER_ASSIGNED: 'Đã có tài xế',
    DRIVER_ACCEPTED: 'Đã có tài xế',
    DRIVER_TO_SHOP: 'Tài xế đang đến lấy hàng',
    ARRIVED_AT_SHOP: 'Tài xế đã đến shop',
    PICKED_UP: 'Tài xế đang giao hàng',
    DRIVER_TO_CUSTOMER: 'Tài xế đang giao hàng',
    ARRIVED_AT_CUSTOMER: 'Tài xế đã đến địa điểm giao',
    DELIVERED: 'Đã giao hàng',
    CANCELLED: 'Đã hủy giao hàng',
    FAILED: 'Giao hàng cần được hỗ trợ',
    EXPIRED: 'Chưa tìm được tài xế',
  }

  for (const [status, label] of Object.entries(expected)) {
    assert.equal(customerDeliveryJobLabel(status), label)
  }
})

test('driver progress supersedes a stale aggregate order status without changing payment data', () => {
  const order = { ...orderFor('CONFIRMED', ['ARRIVED_AT_CUSTOMER']), payment_status: 'PAID' }
  assert.deepEqual(getCustomerOrderProgress(order), {
    timelineStatus: 'DELIVERING',
    deliveryLabel: 'Tài xế đã đến địa điểm giao',
    isDelivered: false,
  })
  assert.equal(order.status, 'CONFIRMED')
  assert.equal(order.payment_status, 'PAID')
})

test('an unfinished DeliveryJob prevents a stale DELIVERED order from appearing delivered', () => {
  assert.deepEqual(getCustomerOrderProgress(orderFor('DELIVERED', ['DRIVER_TO_CUSTOMER'])), {
    timelineStatus: 'DELIVERING',
    deliveryLabel: 'Tài xế đang giao hàng',
    isDelivered: false,
  })
})

test('all package jobs must be delivered before the customer timeline is complete', () => {
  assert.equal(getCustomerOrderProgress(orderFor('DELIVERING', ['DELIVERED', 'ARRIVED_AT_SHOP'])).timelineStatus, 'DELIVERING')
  assert.equal(getCustomerOrderProgress(orderFor('DELIVERING', ['DELIVERED', 'DELIVERED'])).isDelivered, true)
  assert.equal(getCustomerOrderProgress(orderFor('DELIVERED', ['DELIVERED', null])).isDelivered, false)
})

test('order cancellation takes precedence over an active delivery job', () => {
  assert.deepEqual(getCustomerOrderProgress(orderFor('CANCELLED', ['DRIVER_TO_SHOP'])), {
    timelineStatus: 'CANCELLED',
    deliveryLabel: 'Đơn hàng đã hủy',
    isDelivered: false,
  })
})

test('orders without a delivery job continue to use their order workflow status', () => {
  assert.deepEqual(getCustomerOrderProgress({ status: 'PREPARING', seller_orders: [{ delivery: null }] }), {
    timelineStatus: 'PREPARING',
    deliveryLabel: null,
    isDelivered: false,
  })
})

test('legacy callbacks control tracking while a local job is unassigned', () => {
  const legacy = { provider: 'GRABEXPRESS', status: 'DELIVERING', job: { status: 'CREATED' } }
  const order = { status: 'DELIVERING', seller_orders: [{ delivery: legacy }] }
  assert.equal(getCustomerOrderProgress(order).deliveryLabel, 'Tài xế đang giao hàng')
  legacy.status = 'DELIVERED'
  assert.equal(getCustomerOrderProgress(order).isDelivered, true)
  legacy.job = { status: 'DRIVER_TO_CUSTOMER', driver: { id: 7 } }
  assert.equal(getCustomerOrderProgress(order).isDelivered, false)
})
