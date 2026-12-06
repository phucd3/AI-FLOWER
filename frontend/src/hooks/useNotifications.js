import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, COMMERCIAL_LIVE } from '../services/api'

const POLL_MS = 15000
const SEEN_LIMIT = 200
const EMPTY = []

export const STATUS_LABEL = {
  PENDING_PAYMENT: 'Chờ thanh toán',
  PENDING: 'Chờ xác nhận',
  CONFIRMED: 'Đã xác nhận',
  PREPARING: 'Đang chuẩn bị',
  READY: 'Sẵn sàng giao',
  READY_FOR_PICKUP: 'Chờ lấy hàng',
  WAITING_FOR_DRIVER: 'Chờ tài xế',
  DRIVER_ASSIGNED: 'Đã có tài xế',
  PICKED_UP: 'Đã lấy hàng',
  DELIVERING: 'Đang giao',
  DELIVERED: 'Giao thành công',
  CANCELLED: 'Đã hủy',
  FAILED: 'Giao không thành công',
  EXPIRED: 'Chưa tìm được tài xế',
  RETURN_PENDING: 'Chờ hoàn hàng',
  RETURNED: 'Đã hoàn hàng',
}

export const STATUS_TONE = {
  DELIVERED: 'ok',
  CANCELLED: 'muted',
  DELIVERING: 'active',
  PICKED_UP: 'active',
  DRIVER_ASSIGNED: 'active',
  WAITING_FOR_DRIVER: 'active',
  READY: 'ready',
  READY_FOR_PICKUP: 'ready',
  PREPARING: 'ready',
  CONFIRMED: 'ready',
  PENDING: 'pending',
  PENDING_PAYMENT: 'pending',
  EXPIRED: 'muted',
  RETURN_PENDING: 'pending',
  RETURNED: 'muted',
}

export function countOrderNotifications(items) {
  return items.filter(item => item.kind === 'order' || item.kind === 'seller-order').length
}

const money = value => value == null || value === '' || !Number.isFinite(Number(value))
  ? null : `${Number(value).toLocaleString('vi-VN')}đ`

const schedule = order => [order.requested_delivery_date, order.requested_time_slot].filter(Boolean).join(' ')

export function timeAgo(value) {
  if (!value) return ''
  const then = new Date(value).getTime()
  if (Number.isNaN(then)) return ''
  const diff = Date.now() - then
  if (diff < 60000) return 'vừa xong'
  const minutes = Math.floor(diff / 60000)
  if (minutes < 60) return `${minutes} phút trước`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} giờ trước`
  const days = Math.floor(hours / 24)
  if (days === 1) return 'Hôm qua'
  if (days < 7) return `${days} ngày trước`
  return new Date(then).toLocaleDateString('vi-VN')
}

function loadSeen(userId) {
  if (!userId) return []
  try {
    const raw = JSON.parse(localStorage.getItem(`flowerai_notif_seen_${userId}`) || '[]')
    return Array.isArray(raw) ? raw : []
  } catch {
    return []
  }
}

/* --- notification item building --- */
export function buildItems(role, payload) {
  const items = []
  if (role === 'CUSTOMER') {
    payload.orders.forEach(order => {
      items.push({
        id: `order-${order.id}-${order.status}`,
        kind: 'order',
        status: order.status,
        title: `Đơn #${order.id} · ${STATUS_LABEL[order.status] || order.status}`,
        detail: order.status === 'CANCELLED'
          ? 'Đơn hàng đã được hủy.'
          : [order.recipient_name, money(order.total_amount), schedule(order)].filter(Boolean).join(' · ') || 'Xem chi tiết đơn hàng',
        at: order.created_at,
        to: `/orders/${order.id}`,
      })
    })
  }
  if (role === 'SELLER') {
    payload.sellerOrders.forEach(order => {
      items.push({
        id: `seller-order-${order.id}-${order.status}`,
        kind: 'seller-order',
        status: order.status,
        title: `Đơn shop #${order.order_id} · ${STATUS_LABEL[order.status] || order.status}`,
        detail: [order.customer_name, schedule(order)].filter(Boolean).join(' · ') || 'Xem đơn hàng của shop',
        at: order.requested_delivery_date,
        to: '/seller?tab=orders',
      })
    })
  }
  if (role === 'ADMIN') {
    payload.shops.forEach(shop => {
      if (!shop || !shop.status || shop.status === 'ACTIVE') return
      items.push({
        id: `shop-${shop.id}-${shop.status}`,
        kind: 'shop',
        status: shop.status,
        title: `Shop "${shop.name}" cần kiểm tra`,
        detail: `${shop.city || 'Chưa rõ khu vực'} · Trạng thái: ${shop.status}`,
        at: null,
        to: '/admin',
      })
    })
  }
  payload.conversations.forEach(conversation => {
    const unread = Number(conversation.unread_count || 0)
    if (unread <= 0) return
    const from = role === 'SELLER' ? conversation.customer_name : conversation.shop_name
    items.push({
      id: `message-${conversation.id}-${conversation.last_message_at || unread}`,
      kind: 'message',
      status: 'MESSAGE',
      title: `${unread} tin nhắn mới từ ${from || 'người dùng AI FLOWER'}`,
      detail: conversation.last_message || 'Mở hộp thư để xem nội dung',
      at: conversation.last_message_at,
      to: '/messages?conversation=' + conversation.id,
    })
  })
  return items.sort((a, b) => new Date(b.at || 0).getTime() - new Date(a.at || 0).getTime())
}

/* --- polling hook --- */
export function useNotifications(user) {
  const role = user?.role
  const userId = user?.id
  const [snapshot, setSnapshot] = useState(null)
  const [seen, setSeen] = useState(null)
  const source = useRef(null)
  const refresh = useCallback(() => source.current?.(), [])

  useEffect(() => {
    if (!userId) {
      setSnapshot(null)
      setSeen(null)
      return
    }
    setSeen({ userId, ids: loadSeen(userId) })
    let active = true
    let running = false
    let timer
    let previous = [[], [], [], [], []]
    let updatedAt = null
    const load = async () => {
      if (!active || running) return
      clearTimeout(timer)
      running = true
      setSnapshot(current => ({
        ...(current?.userId === userId ? current : { items: [], unreadMessages: 0, error: '', updatedAt: null }),
        userId, loading: true,
      }))
      const empty = Promise.resolve([])
      const results = await Promise.allSettled([
        role === 'CUSTOMER' || role === 'SELLER' ? api.conversations() : empty,
        role === 'CUSTOMER' ? api.orders() : empty,
        role === 'SELLER' ? api.sellerOrders() : empty,
        role === 'ADMIN' ? api.shops() : empty,
        COMMERCIAL_LIVE ? api.deliveryIncidentNotifications() : empty,
      ])
      running = false
      if (!active) return
      const valid = result => result.status === 'fulfilled' && Array.isArray(result.value)
      previous = results.map((result, index) => valid(result) ? result.value : previous[index])
      const [conversations, orders, sellerOrders, shops, incidents] = previous
      const failed = results.some(result => !valid(result))
      if (!failed) updatedAt = new Date().toISOString()
      setSnapshot({
        userId, loading: false, updatedAt,
        error: failed ? 'Một số nguồn thông báo chưa cập nhật. Hãy thử lại.' : '',
        items: [...buildItems(role, { conversations, orders, sellerOrders, shops }), ...incidents]
          .sort((a, b) => new Date(b.at || 0) - new Date(a.at || 0)),
        unreadMessages: conversations.reduce((total, row) => total + Number(row.unread_count || 0), 0),
      })
      timer = window.setTimeout(() => { if (!document.hidden) load() }, POLL_MS)
    }
    source.current = load
    load()
    const onVisible = () => { if (!document.hidden) load() }
    document.addEventListener('visibilitychange', onVisible)
    window.addEventListener('focus', onVisible)
    return () => {
      active = false
      source.current = null
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('focus', onVisible)
    }
  }, [userId, role])

  const markSeen = useCallback(ids => {
    if (!userId || !ids.length) return
    setSeen(current => {
      const prior = current?.userId === userId ? current.ids : loadSeen(userId)
      const next = Array.from(new Set([...prior, ...ids])).slice(-SEEN_LIMIT)
      try { localStorage.setItem(`flowerai_notif_seen_${userId}`, JSON.stringify(next)) } catch { /* storage full or blocked */ }
      return { userId, ids: next }
    })
  }, [userId])

  const current = snapshot?.userId === userId && snapshot
  const items = current?.items || EMPTY
  const seenIds = seen?.userId === userId && seen ? seen.ids : EMPTY
  const unseenItems = useMemo(() => items.filter(item => !seenIds.includes(item.id)), [items, seenIds])

  return { items, unseenItems, unseenCount: unseenItems.length, unseenOrderCount: countOrderNotifications(unseenItems), markSeen, refresh,
    unreadMessages: current?.unreadMessages, loading: current?.loading ?? Boolean(userId),
    error: current?.error, updatedAt: current?.updatedAt }
}
