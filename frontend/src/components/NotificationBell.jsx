import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Bell, CheckCheck, Clock3, Loader2, MessageCircle, Package, RefreshCw, Store, Truck } from 'lucide-react'
import { STATUS_TONE, timeAgo } from '../hooks/useNotifications'
import { COMMERCIAL_LIVE } from '../services/api'
import { markTermsNoticeSeen, termsNoticeSeen } from '../utils/termsNotice'

const KIND_ICON = {
  message: <MessageCircle size={15} />,
  shop: <Store size={15} />,
  'seller-order': <Store size={15} />,
  order: <Package size={15} />,
}

const ACTIVE_STATUS = ['DELIVERING', 'PICKED_UP', 'DRIVER_ASSIGNED', 'WAITING_FOR_DRIVER']

const itemIcon = item => {
  if (item.status === 'DELIVERED') return <CheckCheck size={15} />
  if (ACTIVE_STATUS.includes(item.status)) return <Truck size={15} />
  return KIND_ICON[item.kind] || <Clock3 size={15} />
}

const ALL_ORDERS_LINK = { CUSTOMER: '/profile?tab=orders', SELLER: '/seller', ADMIN: '/admin' }

/* Panel is a separate component so it can be rendered and checked on its own. */
export function NotificationPanel({ user, data, justSeen = [], listRef, onClose, onClearNew, termsUnseen = false, onTermsSeen }) {
  const { items, unseenItems = [], unseenCount, unreadMessages, loading, error, markSeen, refresh, updatedAt } = data
  const newItemIds = new Set([...justSeen, ...unseenItems.map(item => item.id)])
  return <div className="notificationDropdown" id="notification-panel" aria-label="Danh sách thông báo">
    <div className="notificationHead">
      <div className="notificationHeadTitle">
        <b>Thông báo</b>
        <small>{unseenCount + (termsUnseen ? 1 : 0) > 0 ? `${unseenCount + (termsUnseen ? 1 : 0)} mục mới chưa xem` : loading || error ? 'Đang kiểm tra thông báo' : 'Bạn đã xem hết thông báo'}</small>
      </div>
      <div className="notificationHeadActions">
        {loading && <Loader2 size={14} className="authSpin" />}
        <button type="button" className="notificationGhost" onClick={refresh} title="Làm mới thông báo" aria-label="Làm mới thông báo"><RefreshCw size={14} /></button>
      </div>
      {(unseenCount > 0 || termsUnseen) && <button type="button" className="notificationMarkAll" onClick={() => {
        onClearNew()
        markSeen(items.map(item => item.id))
        if (termsUnseen) onTermsSeen?.()
      }}>Đánh dấu tất cả đã xem</button>}
    </div>
    {unreadMessages > 0 && <Link className="notificationSummary" to="/messages" onClick={() => onClose()}>
      <span className="notificationSummaryIcon" aria-hidden="true"><MessageCircle size={14} /></span>
      <span>Bạn có <b>{unreadMessages}</b> tin nhắn chưa đọc</span>
      <span aria-hidden="true">→</span>
    </Link>}
    <div className="notificationList" ref={listRef}>
      {COMMERCIAL_LIVE && <Link className={`notificationItem${termsUnseen ? ' isNew' : ''}`} to="/terms" onClick={() => { onTermsSeen?.(); onClose() }}>
        <span className="notificationIcon" aria-hidden="true"><Store size={15}/></span>
        <span className="notificationText"><b>Điều khoản và quyền riêng tư</b><small>Nội dung về bản đồ đã cập nhật. Xem nguồn bản đồ và cách dữ liệu được xử lý.</small><em>{termsUnseen ? 'Chưa xem trên thiết bị này' : 'Đã xem thông báo trên thiết bị này'}</em></span>
      </Link>}
      {error && <div className="notificationError">
        <span>{error}</span>
        <button type="button" onClick={refresh}>Thử lại</button>
      </div>}
      {!error && !loading && items.length === 0 && !termsUnseen && <div className="notificationEmpty">
        <span className="notificationEmptyIcon" aria-hidden="true"><Bell size={20} /></span>
        <b>Chưa có thông báo mới</b>
        <small>{user.role === 'SELLER' ? 'Đơn hàng và tin nhắn từ khách sẽ xuất hiện tại đây.' : 'Đơn hoa và tin nhắn của bạn sẽ xuất hiện tại đây.'}</small>
      </div>}
      {items.map(item => {
        const ago = timeAgo(item.at)
        return <Link
          key={item.id}
          className={`notificationItem${newItemIds.has(item.id) ? ' isNew' : ''}`}
          to={item.to}
          onClick={() => { markSeen([item.id]); onClose() }}
        >
          <span className={`notificationIcon tone-${STATUS_TONE[item.status] || 'pending'}`} aria-hidden="true">{itemIcon(item)}</span>
          <span className="notificationText">
            <b>{item.title}</b>
            <small>{item.detail}</small>
            {ago && <em>{ago}</em>}
          </span>
        </Link>
      })}
    </div>
    <div className="notificationFoot">
      {COMMERCIAL_LIVE && ['SELLER', 'DRIVER'].includes(user.role) && <Link to="/settings" onClick={() => onClose()}>Hộp thông báo tài khoản</Link>}
      <Link to={ALL_ORDERS_LINK[user.role] || '/'} onClick={() => onClose()}>Xem tất cả đơn hàng</Link>
      {updatedAt && <small>Cập nhật {new Date(updatedAt).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })}</small>}
    </div>
  </div>
}

export default function NotificationBell({ user, data }) {
  const { unseenItems, unseenCount, refresh } = data
  const location = useLocation()
  const rootRef = useRef(null)
  const triggerRef = useRef(null)
  const listRef = useRef(null)
  const previousCount = useRef(unseenCount)
  const [open, setOpen] = useState(false)
  const [panelPosition, setPanelPosition] = useState(null)
  const [justSeen, setJustSeen] = useState([])
  const [bumped, setBumped] = useState(false)
  const [noticeOwner, setNoticeOwner] = useState({ id: user?.id, seen: termsNoticeSeen(user?.id) })
  const termsUnseen = COMMERCIAL_LIVE && Boolean(user) && !(noticeOwner.id === user.id ? noticeOwner.seen : termsNoticeSeen(user.id))
  const totalUnseen = unseenCount + (termsUnseen ? 1 : 0)
  const acknowledgeTerms = () => { if (!user) return; markTermsNoticeSeen(user.id); setNoticeOwner({ id: user.id, seen: true }) }

  /* Bump the badge only when the number of unseen items grows. */
  useEffect(() => {
    const grew = unseenCount > previousCount.current
    previousCount.current = unseenCount
    if (!grew) return undefined
    setBumped(true)
    const timer = window.setTimeout(() => setBumped(false), 1400)
    return () => window.clearTimeout(timer)
  }, [unseenCount])

  const close = (returnFocus = false) => {
    setOpen(false)
    if (returnFocus) triggerRef.current?.focus()
  }

  const openPanel = (focusFirst = false) => {
    setOpen(true)
    refresh()
    setJustSeen(unseenItems.map(item => item.id))
    if (focusFirst) window.requestAnimationFrame(() => listRef.current?.querySelector('a')?.focus())
  }

  useLayoutEffect(() => {
    if (!open) return undefined
    const viewport = window.visualViewport
    const place = () => {
      const trigger = triggerRef.current?.getBoundingClientRect()
      if (!trigger) return
      const left = viewport?.offsetLeft || 0
      const top = viewport?.offsetTop || 0
      const width = viewport?.width || document.documentElement.clientWidth
      const height = viewport?.height || document.documentElement.clientHeight
      const panelWidth = Math.min(362, width - 20)
      const below = Math.max(top + 10, trigger.bottom + 8)
      const roomBelow = top + height - below - 10
      const roomAbove = trigger.top - top - 18
      const useBelow = roomBelow >= Math.min(220, height / 2) || roomBelow >= roomAbove
      setPanelPosition({
        '--notification-left': `${Math.min(left + width - panelWidth - 10, Math.max(left + 10, trigger.right - panelWidth))}px`,
        '--notification-width': `${panelWidth}px`,
        '--notification-top': `${below}px`,
        '--notification-bottom': `${window.innerHeight - trigger.top + 8}px`,
        '--notification-height': `${Math.max(0, useBelow ? roomBelow : roomAbove)}px`,
        '--notification-place-top': useBelow ? 'var(--notification-top)' : 'auto',
        '--notification-place-bottom': useBelow ? 'auto' : 'var(--notification-bottom)',
      })
    }
    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    viewport?.addEventListener('resize', place)
    viewport?.addEventListener('scroll', place)
    return () => {
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', place, true)
      viewport?.removeEventListener('resize', place)
      viewport?.removeEventListener('scroll', place)
    }
  }, [open])

  useEffect(() => {
    if (!open) return undefined
    const onPointerDown = event => { if (!rootRef.current?.contains(event.target)) close() }
    const onKeyDown = event => { if (event.key === 'Escape') close(true) }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  useEffect(() => { close() }, [location.key, user?.id])

  return <div className="notificationMenu" ref={rootRef} style={open ? panelPosition : undefined}>
    <button
      type="button"
      ref={triggerRef}
      className={`notificationTrigger${open ? ' active' : ''}`}
      onClick={() => open ? close() : openPanel()}
      onKeyDown={event => {
        if (event.key !== 'ArrowDown') return
        event.preventDefault()
        if (open) listRef.current?.querySelector('a')?.focus()
        else openPanel(true)
      }}
      title="Thông báo"
      aria-label={totalUnseen > 0 ? `Thông báo, ${totalUnseen} mục mới` : 'Thông báo'}
      aria-controls={open ? "notification-panel" : undefined}
      aria-expanded={open}
    >
      <Bell size={20} />
      {totalUnseen > 0 && <i className={bumped ? 'isBumped' : ''}>{totalUnseen > 99 ? '99+' : totalUnseen}</i>}
    </button>
    {user && open && <NotificationPanel
      user={user}
      data={data}
      justSeen={justSeen}
      listRef={listRef}
      onClose={close}
      onClearNew={() => { setJustSeen([]); acknowledgeTerms() }}
      termsUnseen={termsUnseen}
      onTermsSeen={acknowledgeTerms}
    />}
  </div>
}
