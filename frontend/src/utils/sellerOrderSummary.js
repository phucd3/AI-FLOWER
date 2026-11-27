export function isSellerOrderOverdue(order, now = new Date()) {
  const slotEnd = (order.requested_delivery_date && order.requested_time_slot || '').split('-').pop()?.trim()
  const deadline = slotEnd ? new Date(`${order.requested_delivery_date}T${slotEnd}:00`) : null
  return Boolean(deadline && !Number.isNaN(deadline.getTime()) && deadline < now && !['DELIVERED', 'CANCELLED'].includes(order.status))
}

export function summarizeSellerOrders(orders, loaded, now = new Date()) {
  if (!loaded || !Array.isArray(orders)) return null

  const active = orders.filter(order => !['DELIVERED', 'CANCELLED'].includes(order.status))
  const overdue = orders.filter(order => isSellerOrderOverdue(order, now))
  const revenue = orders
    .filter(order => order.status !== 'CANCELLED')
    .reduce((sum, order) => sum + Number(order.seller_payout || 0), 0)

  return { total: orders.length, active: active.length, overdue: overdue.length, revenue }
}
