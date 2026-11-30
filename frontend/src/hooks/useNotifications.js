import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, COMMERCIAL_LIVE } from '../services/api'

const POLL_MS = 15000
const SEEN_LIMIT = 200
const CLOSED = ['DELIVERED', 'CANCELLED']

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
}

const money = value => `${Number(value || 0).toLocaleString('vi-VN')}đ`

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
      if (CLOSED.includes(order.status)) return
      items.push({
        id: `order-${order.id}-${order.status}`,
        kind: 'order',
        status: order.status,
        title: `Đơn #${order.id} · ${STATUS_LABEL[order.status] || order.status}`,
        detail: order.status === 'CANCELLED'
          ? 'Đơn đã bị hủy vì quá thời gian chuẩn bị hoặc giao hàng.'
          : `${order.recipient_name || 'Người nhận'} · ${money(order.total_amount)} · Giao ${order.requested_delivery_date || ''} ${order.requested_time_slot || ''}`.replace(/\s+/g, ' ').trim(),
        at: order.created_at,
        to: `/orders/${order.id}`,
      })
    })
  }
  if (role === 'SELLER') {
    payload.sellerOrders.forEach(order => {
      if (CLOSED.includes(order.status)) return
      items.push({
        id: `seller-order-${order.id}-${order.status}`,
        kind: 'seller-order',
        status: order.status,
        title: `Đơn shop #${order.order_id} · ${STATUS_LABEL[order.status] || order.status}`,
        detail: `${order.customer_name || 'Khách hàng'} · Giao ${order.requested_delivery_date || ''} ${order.requested_time_slot || ''}`.replace(/\s+/g, ' ').trim(),
        at: order.requested_delivery_date,
        to: '/seller',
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
      to: '/messages',
    })
  })
  return items.sort((a, b) => new Date(b.at || 0).getTime() - new Date(a.at || 0).getTime())
}

/* --- polling hook --- */
export function useNotifications(user) {
  const role = user?.role
  const userId = user?.id
  const [items, setItems] = useState([])
  const [unreadMessages, setUnreadMessages] = useState(0)
  const [meta, setMeta] = useState({ loading: false, error: '', updatedAt: null })
  const [seenIds, setSeenIds] = useState(() => loadSeen(userId))
  const [tick, setTick] = useState(0)

  useEffect(() => { setSeenIds(loadSeen(userId)) }, [userId])

  const refresh = useCallback(() => setTick(value => value + 1), [])

  useEffect(() => {
    if (!userId) {
      setItems([])
      setUnreadMessages(0)
      setMeta({ loading: false, error: '', updatedAt: null })
      return undefined
    }
    let active = true
    const load = async () => {
      setMeta(current => ({ ...current, loading: true }))
      const empty = Promise.resolve([])
      const inbox = role === 'CUSTOMER' || role === 'SELLER'
      const results = await Promise.allSettled([
        inbox ? api.conversations() : empty,
        role === 'CUSTOMER' ? api.orders() : empty,
        role === 'SELLER' ? api.sellerOrders() : empty,
        role === 'ADMIN' ? api.shops() : empty,
        COMMERCIAL_LIVE ? api.deliveryIncidentNotifications() : empty,
      ])
      if (!active) return
      const [conversations, orders, sellerOrders, shops, incidents] = results
      const list = result => (result.status === 'fulfilled' && Array.isArray(result.value) ? result.value : [])
      const conversationsValue = list(conversations)
      const failed = results.filter(result => result.status === 'rejected')
      setItems([...buildItems(role, {
        conversations: conversationsValue,
        orders: list(orders),
        sellerOrders: list(sellerOrders),
        shops: list(shops),
      }), ...list(incidents)].sort((a, b) => new Date(b.at || 0) - new Date(a.at || 0)))
      setUnreadMessages(conversationsValue.reduce((total, conversation) => total + Number(conversation.unread_count || 0), 0))
      setMeta({
        loading: false,
        /* A single failing endpoint must never hide the rest of the bell. */
        error: failed.length && !results.some(result => list(result).length) ? (failed[0].reason?.message || 'Không tải được thông báo') : '',
        updatedAt: new Date().toISOString(),
      })
    }
    load()
    const timer = window.setInterval(() => { if (!document.hidden) load() }, POLL_MS)
    const onVisible = () => { if (!document.hidden) load() }
    document.addEventListener('visibilitychange', onVisible)
    window.addEventListener('focus', onVisible)
    return () => {
      active = false
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('focus', onVisible)
    }
  }, [userId, role, tick])

  const markSeen = useCallback(ids => {
    if (!userId || !ids.length) return
    setSeenIds(current => {
      const next = Array.from(new Set([...current, ...ids])).slice(-SEEN_LIMIT)
      try { localStorage.setItem(`flowerai_notif_seen_${userId}`, JSON.stringify(next)) } catch { /* storage full or blocked */ }
      return next
    })
  }, [userId])

  const unseenItems = useMemo(() => items.filter(item => !seenIds.includes(item.id)), [items, seenIds])

  return { items, unseenItems, unseenCount: unseenItems.length, unreadMessages, markSeen, refresh, ...meta }
}
