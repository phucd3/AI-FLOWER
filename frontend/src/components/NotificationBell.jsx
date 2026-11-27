import { useEffect, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Bell, CheckCheck, Clock3, Loader2, MessageCircle, Package, RefreshCw, Store, Truck } from 'lucide-react'
import { STATUS_TONE, timeAgo } from '../hooks/useNotifications'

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

const hoverCapable = () => typeof window !== 'undefined' && Boolean(window.matchMedia?.('(hover: hover) and (pointer: fine)').matches)

/* Panel is a separate component so it can be rendered and checked on its own. */
export function NotificationPanel({ user, data, justSeen = [], listRef, onClose, onClearNew }) {
  const { items, unseenCount, unreadMessages, loading, error, markSeen, refresh, updatedAt } = data
  return <div className="notificationDropdown" role="menu" aria-label="Danh sách thông báo">
    <div className="notificationHead">
      <div className="notificationHeadTitle">
        <b>Thông báo</b>
        <small>{unseenCount > 0 ? `${unseenCount} mục mới chưa xem` : 'Bạn đã xem hết thông báo'}</small>
      </div>
      <div className="notificationHeadActions">
        {loading && <Loader2 size={14} className="authSpin" />}
        <button type="button" className="notificationGhost" onClick={refresh} title="Làm mới thông báo" aria-label="Làm mới thông báo"><RefreshCw size={14} /></button>
        {unseenCount > 0 && <button type="button" className="notificationGhost" onClick={() => { onClearNew(); markSeen(items.map(item => item.id)) }}>Đọc tất cả</button>}
      </div>
    </div>
    {unreadMessages > 0 && <Link className="notificationSummary" to="/messages" onClick={() => onClose()}>
      <span className="notificationSummaryIcon" aria-hidden="true"><MessageCircle size={14} /></span>
      <span>Bạn có <b>{unreadMessages}</b> tin nhắn chưa đọc</span>
      <span aria-hidden="true">→</span>
    </Link>}
    <div className="notificationList" ref={listRef}>
      {error && <div className="notificationError">
        <span>{error}</span>
        <button type="button" onClick={refresh}>Thử lại</button>
      </div>}
      {!error && items.length === 0 && <div className="notificationEmpty">
        <span className="notificationEmptyIcon" aria-hidden="true"><Bell size={20} /></span>
        <b>Chưa có thông báo mới</b>
        <small>{user.role === 'SELLER' ? 'Đơn hàng và tin nhắn từ khách sẽ xuất hiện tại đây.' : 'Đơn hoa và tin nhắn của bạn sẽ xuất hiện tại đây.'}</small>
      </div>}
      {items.map(item => {
        const ago = timeAgo(item.at)
        return <Link
          key={item.id}
          className={`notificationItem${justSeen.includes(item.id) ? ' isNew' : ''}`}
          to={item.to}
          role="menuitem"
          onClick={() => onClose()}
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
      <Link to={ALL_ORDERS_LINK[user.role] || '/'} onClick={() => onClose()}>Xem tất cả đơn hàng</Link>
      {updatedAt && <small>Cập nhật {new Date(updatedAt).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })}</small>}
    </div>
  </div>
}

export default function NotificationBell({ user, data }) {
  const { unseenItems, unseenCount, markSeen, refresh } = data
  const location = useLocation()
  const rootRef = useRef(null)
  const triggerRef = useRef(null)
  const listRef = useRef(null)
  const previousCount = useRef(unseenCount)
  const [open, setOpen] = useState(false)
  const [pinned, setPinned] = useState(false)
  const [justSeen, setJustSeen] = useState([])
  const [bumped, setBumped] = useState(false)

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
    setPinned(false)
    if (returnFocus) triggerRef.current?.focus()
  }

  const openPanel = (focusFirst = false) => {
    setOpen(true)
    refresh()
    if (unseenItems.length) {
      setJustSeen(unseenItems.map(item => item.id))
      markSeen(unseenItems.map(item => item.id))
    }
    if (focusFirst) window.setTimeout(() => listRef.current?.querySelector('a')?.focus(), 50)
  }

  const toggle = () => {
    if (!user) return
    if (!open) {
      openPanel()
      setPinned(true)
      return
    }
    /* First click pins a hover-opened panel, a second click closes it. */
    if (!pinned) {
      setPinned(true)
      return
    }
    close()
  }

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

  useEffect(() => { if (open) close() }, [location.pathname])

  const onPointerEnter = () => { if (user && hoverCapable()) setOpen(true) }
  const onPointerLeave = () => { if (hoverCapable() && !pinned) setOpen(false) }

  return <div className="notificationMenu" ref={rootRef} onPointerEnter={onPointerEnter} onPointerLeave={onPointerLeave}>
    <button
      type="button"
      ref={triggerRef}
      className={`notificationTrigger${open ? ' active' : ''}`}
      onClick={toggle}
      onKeyDown={event => {
        if (event.key !== 'ArrowDown') return
        event.preventDefault()
        if (open) listRef.current?.querySelector('a')?.focus()
        else openPanel(true)
      }}
      title="Thông báo"
      aria-label={unseenCount > 0 ? `Thông báo, ${unseenCount} mục mới` : 'Thông báo'}
      aria-haspopup="menu"
      aria-expanded={open}
    >
      <Bell size={20} />
      {unseenCount > 0 && <i className={bumped ? 'isBumped' : ''}>{unseenCount > 99 ? '99+' : unseenCount}</i>}
    </button>
    {user && open && <NotificationPanel
      user={user}
      data={data}
      justSeen={justSeen}
      listRef={listRef}
      onClose={close}
      onClearNew={() => setJustSeen([])}
    />}
  </div>
}
