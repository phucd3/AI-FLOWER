import { parseApiTimestamp } from './vietnamTime.js'

const closed = new Set(['DELIVERED', 'CANCELLED', 'FAILED', 'EXPIRED', 'RETURNED', 'REFUNDED'])

export function isSellerOrderActive(order) {
  return !closed.has(order.status) && !closed.has(order.delivery?.job?.status)
}

export function isSellerOrderOverdue(order, now = new Date()) {
  if (!isSellerOrderActive(order) || order.delivery?.job?.status === "RETURN_PENDING") return false
  if (order.sla) {
    const end = parseApiTimestamp(order.sla.sla_end_at)
    return Boolean(end && end < now)
  }
  const slotEnd = order.requested_time_slot?.split('-').pop()?.trim()
  const deadline = order.requested_delivery_date && slotEnd
    ? parseApiTimestamp(order.requested_delivery_date + 'T' + slotEnd + ':00+07:00') : null
  return Boolean(deadline && deadline < now)
}

export function summarizeSellerOrders(orders, loaded, now = new Date()) {
  if (!loaded || !Array.isArray(orders)) return null
  const active = orders.filter(isSellerOrderActive)
  const overdue = active.filter(order => isSellerOrderOverdue(order, now))
  const estimated = orders.filter(order => order.settled_revenue == null
    && (isSellerOrderActive(order) || (order.status === 'DELIVERED' && order.payment_status !== 'REFUNDED')))
  const revenue = estimated.reduce((sum, order) => sum + Number(order.seller_payout || 0), 0)
  const settled = orders.reduce((sum, order) => sum + Number(order.settled_revenue || 0), 0)
  return { total: orders.length, active: active.length, overdue: overdue.length, revenue, settled }
}
