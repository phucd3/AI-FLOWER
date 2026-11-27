const deliveryJobProgress = {
  ROUTING_REVIEW: { rank: -1, label: 'Đang xác minh lại điểm giao nhận' },
  CREATED: { rank: 0, label: 'Đang chờ xử lý, chưa phân công tài xế' },
  SEARCHING_DRIVER: { rank: 1, label: 'Đang tìm tài xế' },
  DRIVER_ASSIGNED: { rank: 2, label: 'Đã có tài xế' },
  DRIVER_ACCEPTED: { rank: 3, label: 'Đã có tài xế' },
  DRIVER_TO_SHOP: { rank: 4, label: 'Tài xế đang đến lấy hàng' },
  ARRIVED_AT_SHOP: { rank: 5, label: 'Tài xế đã đến shop' },
  PICKED_UP: { rank: 6, label: 'Tài xế đang giao hàng' },
  DRIVER_TO_CUSTOMER: { rank: 7, label: 'Tài xế đang giao hàng' },
  ARRIVED_AT_CUSTOMER: { rank: 8, label: 'Tài xế đã đến địa điểm giao' },
  DELIVERED: { rank: 9, label: 'Đã giao hàng' },
  CANCELLED: { terminal: true, label: 'Đã hủy giao hàng' },
  FAILED: { terminal: true, label: 'Giao hàng cần được hỗ trợ' },
  EXPIRED: { terminal: true, label: 'Chưa tìm được tài xế' },
}

const orderTimelineStatus = new Set([
  'PENDING', 'CONFIRMED', 'PREPARING', 'READY', 'DELIVERING', 'DELIVERED', 'CANCELLED', 'FAILED',
])

function beforeDeliveryStage(status) {
  if (status === 'DELIVERED' || status === 'DELIVERING' || status === 'FAILED') return 'READY'
  return orderTimelineStatus.has(status) ? status : 'CONFIRMED'
}

export function customerDeliveryStatus(delivery) {
  if (delivery?.status === 'ROUTING_REVIEW') return 'ROUTING_REVIEW'
  if (delivery?.provider === 'GRABEXPRESS' && !delivery.job?.driver) {
    const status = delivery.status
    return { WAITING_FOR_DRIVER: 'SEARCHING_DRIVER', DELIVERING: 'DRIVER_TO_CUSTOMER', RETURN_PENDING: 'FAILED' }[status] || status
  }
  return delivery?.job?.status
}

export function getCustomerOrderProgress(order) {
  const status = String(order?.status || '').toUpperCase()
  const deliveries = (order?.seller_orders || []).map(sellerOrder => sellerOrder?.delivery).filter(Boolean)
  const jobs = deliveries
    .map(delivery => String(customerDeliveryStatus(delivery) || '').toUpperCase())
    .filter(Boolean)

  if (status === 'CANCELLED') {
    return { timelineStatus: 'CANCELLED', deliveryLabel: 'Đơn hàng đã hủy', isDelivered: false }
  }

  if (!deliveries.length) {
    return {
      timelineStatus: status === 'FAILED' ? 'DELIVERING' : (orderTimelineStatus.has(status) ? status : 'CONFIRMED'),
      deliveryLabel: status === 'FAILED' ? 'Đơn hàng cần được hỗ trợ' : null,
      isDelivered: status === 'DELIVERED',
    }
  }

  if (jobs.length === deliveries.length && jobs.every(jobStatus => jobStatus === 'DELIVERED')) {
    return { timelineStatus: 'DELIVERED', deliveryLabel: 'Đã giao hàng', isDelivered: true }
  }

  const activeJobs = jobs
    .map(jobStatus => ({ status: jobStatus, progress: deliveryJobProgress[jobStatus] }))
    .filter(job => job.progress && !job.progress.terminal && job.status !== 'DELIVERED')
    .sort((a, b) => a.progress.rank - b.progress.rank)

  if (activeJobs.length) {
    const current = activeJobs[0]
    const hasDriver = current.progress.rank >= deliveryJobProgress.DRIVER_ASSIGNED.rank
    return {
      timelineStatus: hasDriver ? 'DELIVERING' : beforeDeliveryStage(status),
      deliveryLabel: current.progress.label,
      isDelivered: false,
    }
  }

  if (jobs.length && jobs.length === deliveries.length && jobs.every(jobStatus => jobStatus === 'CANCELLED')) {
    return { timelineStatus: 'CANCELLED', deliveryLabel: 'Vận đơn đã hủy', isDelivered: false }
  }

  if (jobs.some(jobStatus => jobStatus === 'FAILED' || jobStatus === 'EXPIRED')) {
    const failed = jobs.includes('FAILED')
    return {
      timelineStatus: beforeDeliveryStage(status),
      deliveryLabel: failed ? 'Giao hàng cần được hỗ trợ' : 'Chưa tìm được tài xế',
      isDelivered: false,
    }
  }

  return {
    timelineStatus: beforeDeliveryStage(status),
    deliveryLabel: 'Tiến độ giao hàng đang được cập nhật',
    isDelivered: false,
  }
}

export function customerDeliveryJobLabel(status) {
  return deliveryJobProgress[String(status || '').toUpperCase()]?.label || null
}
