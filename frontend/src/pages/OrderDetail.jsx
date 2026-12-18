import ExternalShipment from '../components/ExternalShipment'
import FinanceW04 from '../components/FinanceW04'
import DispatchCutoffNotice from '../components/DispatchCutoffNotice'
import { vietnamDateTime } from '../utils/vietnamTime'
import { useRef, useEffect, useState } from 'react'
import { ArrowLeft, CheckCircle2, Clock3, CreditCard, MapPin, Package, Truck, AlertTriangle } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import { COMMERCIAL_LIVE, COOKIE_SESSION, api, API_BASE, getToken } from '../services/api'
import AuthorizedDeliveryPhoto from '../components/AuthorizedDeliveryPhoto'
import DeliveryReceipt from '../components/DeliveryReceipt'
import OrderReviews from '../components/OrderReviews'
import { formatDeliveryAddress } from '../utils/deliveryAddress'
import { deliveryMethodLabel } from '../utils/deliveryMethod'
import { customerDeliveryJobLabel, customerDeliveryStatus, getCustomerOrderProgress } from '../utils/customerOrderProgress'

const money = value => `${Number(value || 0).toLocaleString('vi-VN')}đ`
const labels = {
  PENDING_PAYMENT: 'Chờ thanh toán',
  PAID: 'Đã thanh toán',
  PARTIALLY_PAID: 'Đã thanh toán một phần',
  REFUNDED: 'Đã hoàn tiền',
  PARTIALLY_REFUNDED: 'Đã hoàn tiền một phần',
  UNPAID: 'Chưa thanh toán',
  PENDING: 'Chờ xác nhận',
  CONFIRMED: 'Đã xác nhận',
  PREPARING: 'Đang chuẩn bị',
  READY_FOR_PICKUP: 'Sẵn sàng giao',
  DELIVERING: 'Đang giao',
  DELIVERED: 'Đã giao',
  CANCELLED: 'Đã hủy',
  WAITING_FOR_DRIVER: 'Chờ tài xế',
  DRIVER_ASSIGNED: 'Đã phân công tài xế',
  PICKED_UP: 'Đã nhận hàng',
  SEARCHING_DRIVER: 'Đang tìm tài xế',
  DRIVER_ACCEPTED: 'Tài xế đã nhận đơn',
  DRIVER_TO_SHOP: 'Tài xế đang tới shop',
  ARRIVED_AT_SHOP: 'Tài xế đã đến shop',
  DRIVER_TO_CUSTOMER: 'Đang giao tới bạn',
  ARRIVED_AT_CUSTOMER: 'Tài xế đã đến nơi',
  CREATED: 'Đang chờ xử lý',
  FAILED: 'Giao hàng cần được hỗ trợ',
  EXPIRED: 'Chưa tìm được tài xế',
}

const statusTone = status => status === 'CANCELLED' ? 'cancelled' : status === 'DELIVERED' ? 'success' : 'active'

function DeliveryMap({ delivery }) {
  const points = [
    { key: 'shop', label: 'Shop', lat: delivery.shop_latitude, lng: delivery.shop_longitude },
    { key: 'driver', label: 'Tài xế', lat: delivery.job?.driver?.current_lat, lng: delivery.job?.driver?.current_lng },
    { key: 'customer', label: 'Bạn', lat: delivery.recipient_latitude, lng: delivery.recipient_longitude },
  ].filter(point => point.lat != null && point.lng != null)
  if (delivery.location_status !== 'AVAILABLE' || points.length < 2) {
    return (
      <div style={{ padding: '12px 16px', background: 'var(--c-canvas)', borderRadius: 10, fontSize: '0.82rem', color: 'var(--c-muted)', border: '1px dashed var(--c-border)', margin: '12px 0' }}>
        LOCATION_UNAVAILABLE · Chưa đủ tọa độ thật của shop và điểm nhận để hiển thị sơ đồ GPS trực quan.
      </div>
    )
  }
  const lats = points.map(point => Number(point.lat))
  const lngs = points.map(point => Number(point.lng))
  const minLat = Math.min(...lats); const maxLat = Math.max(...lats)
  const minLng = Math.min(...lngs); const maxLng = Math.max(...lngs)
  const xy = point => ({
    x: 8 + (maxLng === minLng ? 42 : (Number(point.lng) - minLng) / (maxLng - minLng) * 84),
    y: 12 + (maxLat === minLat ? 36 : (maxLat - Number(point.lat)) / (maxLat - minLat) * 72)
  })
  const ordered = [points.find(point => point.key === 'shop'), points.find(point => point.key === 'driver'), points.find(point => point.key === 'customer')].filter(Boolean)
  const path = ordered.map(point => { const pos = xy(point); return `${pos.x},${pos.y}` }).join(' ')
  return (
    <div style={{ margin: '14px 0', background: 'var(--c-canvas)', padding: 16, borderRadius: 14, border: '1px solid var(--c-border)' }}>
      <svg viewBox="0 0 100 100" style={{ width: '100%', height: 160, background: '#f5efe8', borderRadius: 10 }} role="img" aria-label="Sơ đồ tọa độ giao hàng">
        <path d="M 8 20 H 92 M 8 50 H 92 M 8 80 H 92 M 20 8 V 92 M 50 8 V 92 M 80 8 V 92" stroke="rgba(0,0,0,0.06)" strokeWidth="0.5" fill="none" />
        <polyline points={path} stroke="var(--c-primary)" strokeWidth="1.5" strokeDasharray="2,2" fill="none" />
        {points.map(point => {
          const pos = xy(point)
          const color = point.key === 'customer' ? 'var(--c-primary)' : point.key === 'driver' ? 'var(--c-sage)' : 'var(--c-botanical)'
          return (
            <g key={point.key} transform={`translate(${pos.x} ${pos.y})`}>
              <circle r="4" fill={color} stroke="#fff" strokeWidth="1" />
              <text x="6" y="3" fontSize="5" fontWeight="bold" fill="var(--c-text)">{point.label}</text>
            </g>
          )
        })}
      </svg>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, marginTop: 8, fontSize: '0.78rem', color: 'var(--c-muted)' }}>
        {points.map(point => (
          <span key={point.key}><b>{point.label}:</b> {Number(point.lat).toFixed(4)}, {Number(point.lng).toFixed(4)}</span>
        ))}
      </div>
      <small style={{ display: 'block', marginTop: 4, fontSize: '0.72rem', color: 'var(--c-muted)' }}>
        * Sơ đồ tương quan từ tọa độ GPS đã lưu, không phải lộ trình đường bộ.
      </small>
    </div>
  )
}

function OrderTimeline({ status, deliveryLabel }) {
  const steps = [
    ['PENDING', 'Đặt hàng'],
    ['CONFIRMED', 'Đã xác nhận'],
    ['PREPARING', 'Đang chuẩn bị'],
    ['READY', 'Sẵn sàng giao'],
    ['DELIVERING', 'Đang giao'],
    ['DELIVERED', 'Đã giao'],
  ]
  const current = status === 'CANCELLED' ? -1 : Math.max(0, steps.findIndex(([key]) => key === status))

  return (
    <div className="customerOrderTimelineScroller" tabIndex={0} role="region" aria-label="Tiến trình đơn hàng">
      <div className="customerOrderTimeline">
      {/* Connector bar */}
      <div className="customerOrderTimelineTrack" />
      <div style={{
        position: 'absolute', top: 28, left: 36,
        width: current > 0
          ? `calc(${(current / (steps.length - 1)) * 100}% - ${(current / (steps.length - 1)) * 72}px)`
          : '0%',
        height: 3, background: status === 'CANCELLED' ? '#e53e3e' : 'var(--c-primary)',
        transition: 'width 0.4s var(--ease-spring)', zIndex: 1
      }} />

      {steps.map(([key, label], index) => {
        const isDone = index < current || status === 'DELIVERED'
        const isCurrent = index === current && status !== 'DELIVERED'
        const isCancelled = status === 'CANCELLED'
        return (
          <div key={key} className={`customerOrderTimelineStep${isDone ? ' done' : ''}${isCurrent ? ' current' : ''}${isCancelled ? ' cancelled' : ''}`}>
            <div className="customerOrderTimelineDot">
              {isDone ? <CheckCircle2 size={16} /> : isCurrent ? <Clock3 size={16} /> : index + 1}
            </div>
            <small className="customerOrderTimelineLabel">{label}</small>
          </div>
        )
      })}
      </div>
      {deliveryLabel && <p className="customerOrderTimelineStatus" role="status" aria-live="polite">{deliveryLabel}</p>}
      <p className="customerOrderTimelineHint">Vuốt ngang hoặc cuộn để xem đủ các bước.</p>
    </div>
  )
}

function DeliveryCard({ delivery }) {
  if (!delivery) return null
  return (
    <section style={{ background: 'var(--c-surface)', borderRadius: 14, border: '1px solid var(--c-border)', padding: 20, marginTop: 14 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <div style={{ width: 32, height: 32, borderRadius: 8, background: 'var(--c-primary-light)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--c-primary)' }}>
            <Truck size={16} />
          </div>
          <div>
            <span style={{ fontSize: '0.72rem', textTransform: 'uppercase', letterSpacing: '0.06em', color: 'var(--c-muted)', fontWeight: 700 }}>GIAO HÀNG</span>
            <h4 style={{ margin: 0, fontSize: '0.95rem', color: 'var(--c-text)' }}>
              {deliveryMethodLabel(delivery.delivery_type)}
            </h4>
          </div>
        </div>
        <span style={{ padding: '4px 12px', borderRadius: 20, fontSize: '0.78rem', fontWeight: 700, background: 'var(--c-canvas)', border: '1px solid var(--c-border)', color: 'var(--c-text)' }}>
          {customerDeliveryJobLabel(customerDeliveryStatus(delivery)) || labels[delivery.status] || delivery.status}
        </span>
      </div>

      {delivery.eta_min ? (
        <div style={{ fontSize: '0.85rem', color: 'var(--c-sage)', fontWeight: 600, marginBottom: 8 }}>
          ⏱ ETA ước tính: {delivery.eta_min} - {delivery.eta_max} phút
        </div>
      ) : null}

      {delivery.distance_km != null && (
        <div style={{ fontSize: '0.8rem', color: 'var(--c-muted)', marginBottom: 8 }}>
          Khoảng cách ước tính: {Number(delivery.distance_km).toFixed(2)} km
        </div>
      )}

      <DeliveryMap delivery={delivery} />

      {delivery.job && (
        <div style={{ background: 'var(--c-canvas)', padding: 14, borderRadius: 10, border: '1px solid var(--c-border)', marginTop: 10 }}>
          <div style={{ fontWeight: 700, fontSize: '0.88rem', color: 'var(--c-text)', marginBottom: 6 }}>
          {customerDeliveryJobLabel(customerDeliveryStatus(delivery)) || labels[delivery.job.status] || delivery.job.status}
          {delivery.job.attempt > 1 && ` · lần giao ${delivery.job.attempt}`}
          </div>
          {delivery.job.driver && (
            <div style={{ fontSize: '0.85rem', color: 'var(--c-muted)', display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span>Tài xế: <b style={{ color: 'var(--c-text)' }}>{delivery.job.driver.full_name}</b> · {delivery.job.driver.phone}</span>
              {delivery.job.driver.current_lat != null && (
                <span>Vị trí: {Number(delivery.job.driver.current_lat).toFixed(4)}, {Number(delivery.job.driver.current_lng).toFixed(4)}</span>
              )}
            </div>
          )}

        </div>
      )}

      <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 12, fontSize: '0.82rem', color: 'var(--c-muted)' }}>
        <span><Clock3 size={13} style={{ verticalAlign: -2 }} /> Lịch mong muốn {delivery.delivery_date || 'Hôm nay'} · {delivery.time_slot || 'Khung giờ linh hoạt'}</span>
        {delivery.tracking_code && <span>Vận đơn: <b>{delivery.tracking_code}</b></span>}
      </div>
    </section>
  )
}

function ScheduleProposal({ orderId, onConfirmed }) {
  const [proposal, setProposal] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [loadError, setLoadError] = useState(false)
  useEffect(() => {
    let active = true
    api.customerScheduleProposal(orderId).then(value => {
      if (active) { setProposal(value); setLoadError(false) }
    }).catch(() => { if (active) setLoadError(true) })
    return () => { active = false }
  }, [orderId, attempt])
  const retry = loadError && <p role="status">Chưa kiểm tra được đề xuất lịch giao. <button type="button" onClick={() => setAttempt(n => n + 1)}>Tải lại đề xuất</button></p>
  if (!proposal) return retry
  const confirm = async () => {
    if (busy) return
    setBusy(true); setError('')
    try {
      await api.confirmIncidentSchedule(orderId,proposal.id)
      setProposal(null)
      await onConfirmed()
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  return <section aria-label="Đề xuất đổi lịch giao">
    <h3>{proposal.kind === 'REDELIVER' ? 'Đề xuất giao lại' : 'Đề xuất đổi lịch giao'}</h3>
    <p>{proposal.start && proposal.end ? `${vietnamDateTime(proposal.start)} – ${vietnamDateTime(proposal.end)}` : `${proposal.day} · ${proposal.slot}`} (giờ Việt Nam)</p>
    {proposal.extra_charge_vnd != null && <p>Thu thêm {money(proposal.extra_charge_vnd)}</p>}
    <p>{proposal.reason}</p>
    <button type="button" className="primary" disabled={busy} onClick={confirm}>Xác nhận lịch giao mới</button>
    {retry}
    {error && <p role="alert">{error}</p>}
  </section>
}

export default function OrderDetail() {
  const { id } = useParams()
  return <OrderTracking key={id} id={id} />
}

function OrderTracking({ id }) {
  const [order, setOrder] = useState(null)
  const [reviewRevision, setReviewRevision] = useState(0)
  const [error, setError] = useState('')
  const [deliveryPhotos, setDeliveryPhotos] = useState([])
  const [deliveryCodes, setDeliveryCodes] = useState([])
  const [realtime, setRealtime] = useState('connecting')
  const refreshOrder = useRef(null)

  useEffect(() => {
    let live = true
    let running = false
    let requested = false
    let timer
    const refresh = async () => {
      if (!live) return
      if (running) { requested = true; return }
      clearTimeout(timer)
      running = true
      try {
        const result = await api.order(id)
        if (!live) return
        setOrder(result)
        setError('')
        const [codes, photos] = await Promise.allSettled([
          COMMERCIAL_LIVE ? api.customerDeliveryOTP(id) : Promise.resolve(null),
          result.seller_orders?.some(parcel => parcel.delivery?.job?.status === 'DELIVERED')
            ? api.customerDeliveryPhotos(id) : Promise.resolve(null),
        ])
        if (!live) return
        setDeliveryCodes(codes.status === 'fulfilled' ? (codes.value?.jobs || []).filter(job => job.otp_code) : [])
        const data = photos.status === 'fulfilled' ? photos.value : null
        setDeliveryPhotos(Array.isArray(data) ? data : (data?.photos || []))
      } catch (err) {
        if (live) {
          setError(err.status === 404 ? 'Không tìm thấy đơn hàng.'
            : [401, 403].includes(err.status) ? 'Bạn không có quyền xem đơn hàng này.' : 'Chưa tải được trạng thái đơn hàng.')
          setDeliveryCodes([])
          setDeliveryPhotos([])
          if ([401, 403, 404].includes(err.status)) setOrder(null)
        }
      } finally {
        running = false
        if (live) {
          timer = setTimeout(refresh, requested ? 0 : 10000)
          requested = false
        }
      }
    }
    refreshOrder.current = refresh
    refresh()
    return () => { live = false; clearTimeout(timer); refreshOrder.current = null }
  }, [id])

  useEffect(() => {
    const token = getToken()
    if (!token) return undefined
    let active = true
    let socket = null
    let retryTimer = null

    const buildWsUrl = () => {
      const loc = typeof window !== 'undefined' ? window.location : null
      const protocol = loc && loc.protocol === 'https:' ? 'wss:' : 'ws:'
      let wsBase
      if (/^https?:\/\//i.test(API_BASE)) {
        wsBase = API_BASE.replace(/^http/i, 'ws').replace(/\/api\/v1\/?$/i, '')
      } else if (loc) {
        const cleanPath = (API_BASE || '').replace(/\/api\/v1\/?$/i, '')
        wsBase = `${protocol}//${loc.host}${cleanPath}`
      } else {
        wsBase = (API_BASE || '').replace(/^http/i, 'ws').replace(/\/api\/v1\/?$/i, '')
      }
      return `${wsBase}/api/v1/orders/${id}/delivery/stream`
    }

    const connect = () => {
      if (!active) return
      window.clearTimeout(retryTimer)
      retryTimer = null

      try {
        const wsUrl = buildWsUrl()
        socket = new WebSocket(wsUrl, COOKIE_SESSION ? ['flowerai'] : ['flowerai', token])
        socket.onopen = () => { if (active) setRealtime('connected') }
        socket.onclose = event => {
          if (!active) return
          setRealtime('polling')
          if (COMMERCIAL_LIVE && (event.code === 4409 || event.code === 4401)) {
            api.me().catch(() => {})
          }
          window.clearTimeout(retryTimer)
          retryTimer = window.setTimeout(connect, 5000)
        }
        socket.onerror = () => { if (active) setRealtime('polling') }
        socket.onmessage = () => {
          if (!active) return
          refreshOrder.current?.()
        }
      } catch (err) {
        if (!active) return
        setRealtime('polling')
        window.clearTimeout(retryTimer)
        retryTimer = window.setTimeout(connect, 10000)
      }
    }

    connect()
    return () => {
      active = false
      window.clearTimeout(retryTimer)
      if (socket) {
        socket.onopen = null
        socket.onclose = null
        socket.onerror = null
        socket.onmessage = null
        socket.close()
      }
    }
  }, [id])

  if (error && !order) return (
    <main className="page customerOrderPage" style={{ background: 'var(--c-canvas)' }}>
      <div style={{ maxWidth: 800, margin: '60px auto', padding: '0 24px' }}>
        <div style={{ padding: 20, background: '#fff5f5', border: '1px solid #fed7d7', borderRadius: 12, color: '#c53030' }}>
          <h1>Không tải được đơn hàng</h1>
          <p role="alert">{error}</p>
          <button type="button" onClick={() => refreshOrder.current?.()}>Thử tải lại đơn hàng</button>
          <Link to="/profile?tab=orders">Quay về đơn hàng của tôi</Link>
        </div>
      </div>
    </main>
  )

  if (!order) return (
    <main className="page customerOrderPage" style={{ background: 'var(--c-canvas)' }}>
      <div style={{ maxWidth: 1000, margin: '40px auto', padding: '0 24px' }}>
        <div className="skeleton" style={{ height: 30, width: 200, marginBottom: 20, borderRadius: 8 }} />
        <div className="skeleton" style={{ height: 120, borderRadius: 16, marginBottom: 24 }} />
        <div className="customerSplitLayout">
          <div className="skeleton" style={{ height: 300, borderRadius: 16 }} />
          <div className="skeleton" style={{ height: 260, borderRadius: 16 }} />
        </div>
      </div>
    </main>
  )

  const payment = order.payment
  const progress = getCustomerOrderProgress(order)
  const customerStatusLabel = progress.deliveryLabel || labels[order.status] || order.status
  const discount = Number(order.discount_amount || 0)
  const goodsTotal = Number(order.total_amount || 0) - Number(order.delivery_fee || 0) + discount
  const cancelledTotal = (order.seller_orders || []).reduce((total, parcel) => {
    if (parcel.status !== 'CANCELLED') return total
    return total + Number(parcel.subtotal || 0) + Number(parcel.delivery?.delivery_fee || 0)
  }, 0)

  return (
    <main className="page customerOrderPage" style={{ background: 'var(--c-canvas)' }}>
      <div style={{ maxWidth: 1100, margin: '0 auto', padding: '40px 24px' }}>

        {/* Top bar */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 24, flexWrap: 'wrap', gap: 16 }}>
          <div>
            <Link to="/profile" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: 'var(--c-primary)', fontWeight: 600, textDecoration: 'none', fontSize: '0.88rem', marginBottom: 8 }}>
              <ArrowLeft size={16} /> Về đơn mua
            </Link>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <h1 style={{ fontFamily: 'var(--font-display)', fontSize: 'clamp(1.6rem, 3.5vw, 2.2rem)', color: 'var(--c-botanical)', margin: 0 }}>
                Chi tiết đơn hàng #{order.id}
              </h1>
            </div>
            <p style={{ color: 'var(--c-muted)', fontSize: '0.85rem', margin: '4px 0 0' }}>
              Đặt ngày {order.created_at ? vietnamDateTime(order.created_at, { dateStyle: 'short' }) : '—'}
            </p>
          </div>
          <span style={{
            padding: '8px 18px', borderRadius: 20, fontWeight: 700, fontSize: '0.88rem',
            background: progress.timelineStatus === 'CANCELLED' ? '#fee2e2' : progress.isDelivered ? '#c6f6d5' : 'var(--c-primary-light)',
            color: progress.timelineStatus === 'CANCELLED' ? '#991b1b' : progress.isDelivered ? '#22543d' : 'var(--c-primary)',
            border: `1px solid ${progress.timelineStatus === 'CANCELLED' ? '#fca5a5' : progress.isDelivered ? '#9ae6b4' : 'var(--c-primary-glow)'}`
          }}>
            {customerStatusLabel}
          </span>
        </div>

        <FinanceW04 role="CUSTOMER" orderId={order.id} />
        {/* Progress card */}
        <div className="customerOrderProgressCard" style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', padding: '20px 24px', border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)', marginBottom: 24 }}>
          {COMMERCIAL_LIVE && order.seller_orders?.length === 1 &&
            ['CREATED','SEARCHING_DRIVER','FAILED'].includes(order.seller_orders[0].delivery?.job?.status) &&
            <ScheduleProposal orderId={order.id} onConfirmed={() => refreshOrder.current?.()}/>}
          <OrderTimeline status={progress.timelineStatus} deliveryLabel={progress.deliveryLabel} />
          {deliveryCodes.length > 0 && <section aria-label="Mã xác nhận giao hàng">
            <p>Chỉ cung cấp mã cho tài xế sau khi đã kiểm tra kiện hàng.</p>
            {deliveryCodes.map(job => <p key={job.job_id}>Chuyến #{job.job_id} · Mã giao hàng <strong>{job.otp_code}</strong></p>)}
          </section>}
          <DeliveryReceipt role="CUSTOMER" id={order.id} elementId="order-receipt"
            onChanged={() => setReviewRevision(value => value + 1)} />
          {COMMERCIAL_LIVE && (progress.isDelivered || order.seller_orders.some(parcel => parcel.status === 'DELIVERED')) &&
            <OrderReviews key={order.id} orderId={order.id} revision={reviewRevision} />}
        </div>

        {/* Content grid */}
        <div className="customerSplitLayout">

          {/* Left column */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>

            {/* Recipient card */}
            <div style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', padding: 24, border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 14 }}>
                <div style={{ width: 36, height: 36, borderRadius: 10, background: 'var(--c-primary-light)', color: 'var(--c-primary)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <MapPin size={18} />
                </div>
                <div>
                  <span style={{ fontSize: '0.72rem', letterSpacing: '0.06em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700 }}>ĐỊA CHỈ NHẬN HÀNG</span>
                  <h3 style={{ margin: 0, fontSize: '1.05rem', color: 'var(--c-text)' }}>{order.recipient_name}</h3>
                </div>
              </div>
              <div style={{ fontSize: '0.9rem', color: 'var(--c-text)', fontWeight: 600, marginBottom: 4 }}>
                SĐT: {order.recipient_phone}
              </div>
              <p style={{ margin: 0, fontSize: '0.88rem', color: 'var(--c-muted)', lineHeight: 1.5 }}>
                {formatDeliveryAddress(order.shipping_address, order.shipping_district, order.shipping_city)}
              </p>
            </div>

            {/* Realtime status indicator */}
            <div style={{ padding: '8px 14px', background: 'var(--c-canvas)', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.8rem', color: 'var(--c-muted)', display: 'flex', alignItems: 'center', gap: 8 }}>
              <span style={{ width: 8, height: 8, borderRadius: '50%', background: realtime === 'connected' ? '#38a169' : '#e2e8f0', animation: realtime === 'connected' ? 'pulse 2s infinite' : 'none' }} />
              {error ? 'Đang xem trạng thái đã tải trước đó' : realtime === 'connected' ? 'Đã kết nối cập nhật trực tiếp' : 'Tự kiểm tra trạng thái mỗi 10 giây'}
              {error && <button type="button" onClick={() => refreshOrder.current?.()}>Tải lại</button>}
            </div>

            {/* Seller sub-orders & Items */}
            {order.seller_orders.map(sellerOrder => {
              const parcelPhotos = deliveryPhotos.filter(photo =>
                photo.delivery_job_id === sellerOrder.delivery?.job?.id && photo.available !== false
              )
              return (
              <div key={sellerOrder.id} style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', padding: 24, border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
                  <div>
                    <span style={{ fontSize: '0.72rem', letterSpacing: '0.06em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700 }}>ĐƠN TỪ SHOP #{sellerOrder.shop_id}</span>
                    <h3 style={{ margin: 0, fontSize: '1.05rem', color: 'var(--c-text)' }}>Gói hàng #{sellerOrder.id}</h3>
                  </div>
                  <span style={{ padding: '3px 10px', borderRadius: 12, fontSize: '0.75rem', fontWeight: 700, background: 'var(--c-canvas)', border: '1px solid var(--c-border)' }}>
                    {labels[sellerOrder.status] || sellerOrder.status}
                  </span>
                </div>

                <DispatchCutoffNotice cutoff={sellerOrder.delivery?.dispatch_cutoff}
                  products={[...new Map((order.items || []).filter(item => item.shop_id === sellerOrder.shop_id)
                    .map(item => [item.product_id, item])).values()]}/>
                {sellerOrder.fulfillment_method === 'EXTERNAL'
                  ? <ExternalShipment parcelId={sellerOrder.id} role="CUSTOMER" items={(order.items || []).filter(item=>item.shop_id===sellerOrder.shop_id)} onChange={()=>refreshOrder.current?.()}/>
                  : <DeliveryCard delivery={sellerOrder.delivery} />}

                {/* Delivery photos (shown after DELIVERED) */}
                {parcelPhotos.length > 0 && (
                  <section style={{ marginTop: 14, padding: 16, background: 'var(--c-canvas)', borderRadius: 12, border: '1px solid var(--c-border)' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, fontWeight: 700, fontSize: '0.88rem', color: 'var(--c-text)' }}>
                      📸 Bằng chứng giao hàng ({parcelPhotos.length} ảnh)
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(100px, 1fr))', gap: 8 }}>
                      {parcelPhotos.map(p => (
                        <AuthorizedDeliveryPhoto key={p.id} url={p.url}
                          style={{ width: '100%', aspectRatio: '1', objectFit: 'cover', borderRadius: 8, border: '1px solid var(--c-border)' }}
                          alt="Bằng chứng giao hàng" />
                      ))}
                    </div>
                    {parcelPhotos[0]?.uploaded_at && (
                      <p style={{ fontSize: '0.76rem', color: 'var(--c-muted)', marginTop: 6, marginBottom: 0 }}>
                        Chụp lúc {vietnamDateTime(parcelPhotos[0].uploaded_at)}
                      </p>
                    )}
                  </section>
                )}

                {/* Items list */}
                <div style={{ display: 'flex', flexDirection: 'column', gap: 12, marginTop: 16 }}>
                  {order.items.filter(item => item.shop_id === sellerOrder.shop_id).map(item => (
                    <div key={item.id} style={{ display: 'flex', gap: 14, alignItems: 'center', padding: '12px 14px', background: 'var(--c-canvas)', borderRadius: 12, border: '1px solid var(--c-border)' }}>
                      <div style={{ width: 44, height: 44, borderRadius: 10, background: 'var(--c-primary-light)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--c-primary)', flexShrink: 0 }}>
                        <Package size={20} />
                      </div>
                      <div style={{ flex: 1 }}>
                        <b style={{ display: 'block', fontSize: '0.9rem', color: 'var(--c-text)' }}>{item.product_name}</b>
                        <small style={{ color: 'var(--c-muted)', fontSize: '0.8rem' }}>
                          {item.variant_name || 'Tiêu chuẩn'}{item.option_summary ? ` · ${item.option_summary}` : ''}
                        </small>
                        <div style={{ fontSize: '0.78rem', color: 'var(--c-muted)', marginTop: 2 }}>Số lượng: x{item.quantity}</div>
                      </div>
                      <strong style={{ fontSize: '0.95rem', color: 'var(--c-primary)', fontWeight: 800 }}>
                        {money(item.line_total)}
                      </strong>
                    </div>
                  ))}
                </div>

                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 16, paddingTop: 12, borderTop: '1px solid var(--c-border)', fontSize: '0.9rem' }}>
                  <span style={{ color: 'var(--c-muted)' }}>Tạm tính gói hàng</span>
                  <b style={{ color: 'var(--c-text)' }}>{money(sellerOrder.subtotal)}</b>
                </div>
              </div>
              )
            })}
          </div>

          {/* Right summary column */}
          <aside className="customerSummary" style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)', overflow: 'hidden' }}>
            <div style={{ background: 'linear-gradient(135deg, var(--c-botanical) 0%, var(--c-sage) 100%)', padding: '20px 24px', display: 'flex', alignItems: 'center', gap: 10 }}>
              <CreditCard size={20} style={{ color: '#fff' }} />
              <h2 style={{ margin: 0, color: '#fff', fontSize: '1.15rem', fontFamily: 'var(--font-display)' }}>Thanh toán</h2>
            </div>

            <div style={{ padding: '20px 24px', display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.9rem' }}>
                <span style={{ color: 'var(--c-muted)' }}>Tiền hàng</span>
                <b style={{ color: 'var(--c-text)' }}>{money(goodsTotal)}</b>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.9rem' }}>
                <span style={{ color: 'var(--c-muted)' }}>Phí giao hàng</span>
                <b style={{ color: 'var(--c-text)' }}>{money(order.delivery_fee)}</b>
              </div>
              {Array.isArray(order.applied_vouchers) && order.applied_vouchers.map(voucher => (
                <div key={voucher.scope} style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: '0.9rem' }}>
                  <span style={{ color: 'var(--c-muted)', overflowWrap: 'anywhere' }}>
                    {voucher.scope === 'SHOP' ? 'Voucher Shop' : voucher.scope === 'PLATFORM'
                      ? 'Voucher toàn sàn' : 'Voucher cước đã trừ vào phí giao'} ({voucher.code})
                  </span>
                  <b style={{ color: 'var(--c-text)', whiteSpace: 'nowrap' }}>
                    {voucher.scope !== 'SHIPPING' && '−'}{money(voucher.discount_vnd)}
                  </b>
                </div>
              ))}
              {discount > 0 && !order.applied_vouchers?.length && <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: '0.9rem' }}>
                <span style={{ color: 'var(--c-muted)' }}>Giảm giá</span>
                <b style={{ color: 'var(--c-text)' }}>−{money(discount)}</b>
              </div>}
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.9rem' }}>
                <span style={{ color: 'var(--c-muted)' }}>Trạng thái</span>
                <b style={{ color: order.payment_status === 'PAID' ? '#276749' : '#c53030' }}>
                  {labels[order.payment_status] || order.payment_status}
                </b>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.9rem' }}>
                <span style={{ color: 'var(--c-muted)' }}>Phương thức</span>
                <b style={{ color: 'var(--c-text)' }}>{payment?.method || '—'}</b>
              </div>
              {payment?.payment_reference && (
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.85rem' }}>
                  <span style={{ color: 'var(--c-muted)' }}>Mã GD</span>
                  <b style={{ color: 'var(--c-muted)' }}>{payment.payment_reference}</b>
                </div>
              )}

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', paddingTop: 12, borderTop: '2px solid var(--c-border)' }}>
                <span style={{ fontWeight: 700, color: 'var(--c-text)' }}>{cancelledTotal > 0 ? 'Tổng lúc đặt hàng' : 'Tổng thanh toán'}</span>
                <strong style={{ fontSize: '1.25rem', color: 'var(--c-primary)', fontWeight: 800 }}>
                  {money(order.total_amount)}
                </strong>
              </div>
              {cancelledTotal > 0 && <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: '0.9rem' }}>
                <span style={{ color: 'var(--c-muted)' }}>Giá trị kiện còn lại</span>
                <b style={{ color: 'var(--c-text)' }}>{money(Math.max(0, Number(order.total_amount) - cancelledTotal))}</b>
              </div>}

              {payment?.status === 'PENDING' && !['WALLET', 'COD', 'DEMO'].includes(payment.method) && order.status !== 'CANCELLED' && (
                <p style={{ margin: 0, color: 'var(--c-muted)', fontSize: '0.82rem' }}>
                  Giao dịch đang chờ đối soát. Liên hệ hỗ trợ nếu bạn đã chuyển tiền.
                </p>
              )}
              {payment?.method === 'PAYOS' && <Link className="ghost" to={`/orders/${order.id}/payment`}>Kiểm tra kết quả thanh toán</Link>}
              {payment?.method === 'DEMO' && <Link className="ghost" to={`/orders/${order.id}/payment`}>Xem thanh toán mô phỏng</Link>}

              {/* Cancel order button */}
              {!['DELIVERING', 'DELIVERED', 'CANCELLED'].includes(progress.timelineStatus) && (
                <button
                  id="btn-cancel-order"
                  className="wide"
                  style={{
                    width: '100%', padding: '12px', background: '#fee2e2', color: '#b91c1c',
                    border: '1px solid #fca5a5', borderRadius: 10, fontWeight: 700, cursor: 'pointer',
                    display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 6,
                    fontSize: '0.9rem', transition: 'all 0.2s'
                  }}
                  onClick={async () => {
                    if (window.confirm('Bạn có chắc chắn muốn hủy đơn hàng này không?')) {
                      try {
                        const updated = await api.cancelOrder(order.id)
                        await refreshOrder.current?.()
                        alert(updated.payment_status === 'REFUNDED'
                          ? 'Đã hủy đơn và hoàn tiền về Ví AI FLOWER.'
                          : 'Đã hủy đơn hàng.')
                      } catch (err) {
                        alert(err.message || 'Không thể hủy đơn hàng')
                      }
                    }
                  }}
                >
                  <AlertTriangle size={15} /> Hủy đơn hàng
                </button>
              )}

              <Link to="/messages" style={{ textAlign: 'center', fontSize: '0.85rem', color: 'var(--c-primary)', textDecoration: 'none', fontWeight: 600, marginTop: 4 }}>
                Cần hỗ trợ về đơn hàng?
              </Link>
            </div>
          </aside>
        </div>
      </div>
    </main>
  )
}
