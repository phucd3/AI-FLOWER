import ReviewManagement from '../components/ReviewManagement'
import { ReviewFilePicker, reviewImageForm } from '../components/ReviewImages'
import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { CheckCircle2, Clock3, Eye, EyeOff, KeyRound, LockKeyhole, Mail, MessageCircle, Package, Pencil, Save, ShieldCheck, Star, Truck, UserRound, XCircle } from 'lucide-react'
import { api } from '../services/api'
import { useStore } from '../context/StoreContext'
import { loadProfileData } from '../utils/profileData'
import { maskEmail } from '../utils/privacy'

const money = value => `${Number(value || 0).toLocaleString('vi-VN')}đ`
const tabs = [
  { key: 'ALL', label: 'Tất cả' },
  { key: 'PENDING', label: 'Chờ xác nhận' },
  { key: 'PREPARING', label: 'Đang chuẩn bị' },
  { key: 'SHIPPING', label: 'Đang giao' },
  { key: 'DELIVERED', label: 'Đã giao' },
  { key: 'CANCELLED', label: 'Đã hủy' },
]

const statusLabel = {
  PENDING_PAYMENT: 'Chờ thanh toán',
  CONFIRMED: 'Chờ xác nhận',
  PREPARING: 'Đang chuẩn bị',
  READY_FOR_PICKUP: 'Chờ lấy hàng',
  WAITING_FOR_DRIVER: 'Chờ tài xế',
  DRIVER_ASSIGNED: 'Đã có tài xế',
  PICKED_UP: 'Đã lấy hàng',
  DELIVERING: 'Đang giao',
  DELIVERED: 'Giao thành công',
  CANCELLED: 'Đã hủy',
}

const statusIcon = status =>
  status === 'DELIVERED' ? <CheckCircle2 size={16}/> :
  status === 'CANCELLED' ? <XCircle size={16}/> :
  status === 'DELIVERING' ? <Truck size={16}/> :
  <Clock3 size={16}/>

const matches = (order, key) => {
  if (key === 'ALL') return true
  if (key === 'PENDING') return ['PENDING_PAYMENT', 'CONFIRMED'].includes(order.status)
  if (key === 'PREPARING') return ['PREPARING', 'READY_FOR_PICKUP', 'WAITING_FOR_DRIVER', 'DRIVER_ASSIGNED', 'PICKED_UP'].includes(order.status)
  if (key === 'SHIPPING') return ['DELIVERING'].includes(order.status)
  return order.status === key
}

export default function Profile() {
  const { user, updateProfile, changePassword } = useStore()
  const navigate = useNavigate()
  const [orders, setOrders] = useState([])
  const [reviewable, setReviewable] = useState([])
  const [reviewRevision, setReviewRevision] = useState(0)
  const [reviewFiles, setReviewFiles] = useState([])
  const [notices, setNotices] = useState([])
  const [noticeError, setNoticeError] = useState('')
  const [noticeRetry, setNoticeRetry] = useState(0)
  const [reviewBusy, setReviewBusy] = useState(false)
  const [activeTab, setActiveTab] = useState('ALL')
  const [loading, setLoading] = useState(true)
  const [ordersError, setOrdersError] = useState('')
  const [ordersRetry, setOrdersRetry] = useState(0)
  const [selectedReview, setSelectedReview] = useState(null)
  const [reviewRating, setReviewRating] = useState(5)
  const [reviewComment, setReviewComment] = useState('')
  const [reviewError, setReviewError] = useState('')
  const [editingProfile, setEditingProfile] = useState(false)
  const [name, setName] = useState(user?.full_name || '')
  const [profileMessage, setProfileMessage] = useState('')
  const [profileError, setProfileError] = useState('')
  const [passwordForm, setPasswordForm] = useState({ current_password: '', new_password: '', confirm_password: '' })
  const [passwordMessage, setPasswordMessage] = useState('')
  const [passwordError, setPasswordError] = useState('')
  const [showPasswords, setShowPasswords] = useState(false)

  useEffect(() => {
    let active = true
    if (!user) { setLoading(false); return () => { active = false } }
    setLoading(true)
    setOrdersError('')
    loadProfileData(api).then(result => {
      if (!active) return
      setOrders(result.orders)
      setReviewable(result.reviewable)
      setOrdersError(result.error)
    }).finally(() => {
      if (active) setLoading(false)
    })
    return () => { active = false }
  }, [user, ordersRetry])

  useEffect(() => {
    if (user?.role !== 'CUSTOMER') return
    let active = true
    let loadingNotices = false
    setNotices([])
    setNoticeError('')
    async function refreshNotices() {
      if (document.hidden || loadingNotices) return
      loadingNotices = true
      try {
        const rows = await api.myReviewNotices()
        if (active) { setNotices(rows); setNoticeError('') }
      } catch (err) {
        if (active) setNoticeError(err.message)
      } finally {
        loadingNotices = false
      }
    }
    refreshNotices()
    document.addEventListener('visibilitychange', refreshNotices)
    const timer = window.setInterval(refreshNotices, 15000)
    return () => {
      active = false
      document.removeEventListener('visibilitychange', refreshNotices)
      window.clearInterval(timer)
    }
  }, [user?.id, user?.role, noticeRetry])

  function startReview(order, item) {
    setReviewFiles([])
    setReviewComment('')
    setReviewError('')
    setReviewRating(5)
    setSelectedReview({ order_id: order.id, product_id: item.product_id, product_name: item.product_name })
  }

  const filtered = useMemo(() => orders.filter(order => matches(order, activeTab)), [orders, activeTab])
  const pendingReviews = reviewable.reduce((total, order) => total + order.items.filter(item => !item.reviewed).length, 0)
  const canReview = (orderId, productId) => reviewable.some(order => order.order_id === orderId && order.items.some(item => item.product_id === productId && !item.reviewed))

  const submitReview = async event => {
    event.preventDefault()
    if (reviewBusy) return
    setReviewBusy(true)
    setReviewError('')
    try {
      const fields = { order_id: selectedReview.order_id, rating: reviewRating, comment: reviewComment }
      if (reviewFiles.length) await api.createReviewWithImages(selectedReview.product_id, reviewImageForm(fields, reviewFiles))
      else await api.createReview(selectedReview.product_id, fields)
      setReviewable(current => current.map(order => order.order_id === selectedReview.order_id ? {...order, items: order.items.map(item => item.product_id === selectedReview.product_id ? {...item, reviewed: true} : item)} : order))
      setSelectedReview(null); setReviewComment(''); setReviewRating(5)
      setReviewFiles([])
      setReviewRevision(n => n + 1)
    } catch (error) { setReviewError(error.message) } finally { setReviewBusy(false) }
  }

  const saveProfile = async event => {
    event.preventDefault(); setProfileError(''); setProfileMessage('')
    try {
      await updateProfile({ full_name: name.trim() })
      setEditingProfile(false)
      setProfileMessage('Thông tin tài khoản đã được cập nhật.')
    } catch (error) { setProfileError(error.message) }
  }

  const savePassword = async event => {
    event.preventDefault(); setPasswordError(''); setPasswordMessage('')
    if (passwordForm.new_password !== passwordForm.confirm_password) {
      setPasswordError('Mật khẩu xác nhận chưa khớp.')
      return
    }
    try {
      await changePassword({ current_password: passwordForm.current_password, new_password: passwordForm.new_password })
      setPasswordForm({ current_password: '', new_password: '', confirm_password: '' })
      setPasswordMessage('Mật khẩu mới đã được lưu thành công.')
    } catch (error) { setPasswordError(error.message) }
  }

  const updatePasswordField = event => setPasswordForm(current => ({ ...current, [event.target.name]: event.target.value }))

  if (!user) {
    return (
      <main className="page customerAccountPage" style={{ background: 'var(--c-canvas)' }}>
        <div style={{ maxWidth: 480, margin: '80px auto', padding: '0 24px', textAlign: 'center' }}>
          <UserRound size={56} style={{ color: 'var(--c-primary)', marginBottom: 16 }} />
          <h2 style={{ fontFamily: 'var(--font-display)', color: 'var(--c-botanical)', marginBottom: 8 }}>Vui lòng đăng nhập</h2>
          <p style={{ color: 'var(--c-muted)', marginBottom: 24 }}>Đăng nhập để xem lịch sử đơn hàng và tài khoản của bạn.</p>
          <Link className="primary" to="/login">Đăng nhập</Link>
        </div>
      </main>
    )
  }

  return (
    <main className="page customerAccountPage" style={{ background: 'var(--c-canvas)' }}>
      <div style={{ maxWidth: 1100, margin: '0 auto', padding: '40px 24px' }}>

        {/* Hero Profile Header */}
        <div style={{ background: 'linear-gradient(135deg, var(--c-botanical) 0%, var(--c-sage) 100%)', borderRadius: 'var(--r-xl)', padding: '32px', color: '#fff', boxShadow: 'var(--shadow-hover)', marginBottom: 32, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 20 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 20 }}>
            <div style={{ width: 64, height: 64, borderRadius: '50%', background: 'rgba(255,255,255,0.2)', backdropFilter: 'blur(8px)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 32 }}>
              🌸
            </div>
            <div>
              <span style={{ fontSize: '0.75rem', textTransform: 'uppercase', letterSpacing: '0.08em', color: 'rgba(255,255,255,0.7)', fontWeight: 600 }}>TÀI KHOẢN KHÁCH HÀNG</span>
              <h1 style={{ fontFamily: 'var(--font-display)', fontSize: 'clamp(1.6rem, 3.5vw, 2.2rem)', margin: 0, color: '#fff' }}>
                {user?.full_name || 'Khách hàng'}
              </h1>
              <p style={{ margin: '4px 0 0', fontSize: '0.88rem', color: 'rgba(255,255,255,0.85)' }}>
                {maskEmail(user?.email)} · Quản lý đơn mua và thông tin cá nhân
              </p>
            </div>
          </div>

          <div className="accountStats">
            {[
              { label: 'Đang xử lý', val: orders.filter(o => !['DELIVERED', 'CANCELLED'].includes(o.status)).length },
              { label: 'Tổng đơn', val: orders.length },
              { label: 'Chờ đánh giá', val: pendingReviews },
            ].map(stat => (
              <div key={stat.label} style={{ background: 'rgba(255,255,255,0.15)', backdropFilter: 'blur(8px)', borderRadius: 12, padding: '10px 18px', textAlign: 'center' }}>
                <b style={{ display: 'block', fontSize: '1.4rem', fontWeight: 800 }}>{stat.val}</b>
                <span style={{ fontSize: '0.72rem', color: 'rgba(255,255,255,0.8)' }}>{stat.label}</span>
              </div>
            ))}
          </div>
        </div>

        {/* Account settings row: Profile info + Change password */}
        <div className="accountForms">

          {/* Profile form */}
          <form onSubmit={saveProfile} style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', padding: 28, border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <div style={{ width: 36, height: 36, borderRadius: 10, background: 'var(--c-primary-light)', color: 'var(--c-primary)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <UserRound size={18} />
                </div>
                <div>
                  <h3 style={{ margin: 0, fontSize: '1.05rem', color: 'var(--c-text)' }}>Thông tin cá nhân</h3>
                  <small style={{ color: 'var(--c-muted)', fontSize: '0.78rem' }}>Thông tin hiển thị khi đặt hàng</small>
                </div>
              </div>
              {!editingProfile && (
                <button type="button" onClick={() => { setName(user?.full_name || ''); setEditingProfile(true) }}
                  style={{ background: 'var(--c-canvas)', border: '1px solid var(--c-border)', borderRadius: 8, padding: '6px 10px', cursor: 'pointer', color: 'var(--c-primary)', display: 'flex', alignItems: 'center', gap: 4, fontSize: '0.8rem', fontWeight: 600 }}>
                  <Pencil size={13} /> Sửa
                </button>
              )}
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div>
                <label style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Họ và tên</label>
                <input disabled={!editingProfile} value={name} onChange={e => setName(e.target.value)}
                  style={{ width: '100%', padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.9rem', background: editingProfile ? '#fff' : 'var(--c-canvas)', color: 'var(--c-text)', boxSizing: 'border-box' }} />
              </div>
              <div>
                <label style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Email</label>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 14px', background: 'var(--c-canvas)', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.9rem', color: 'var(--c-muted)' }}>
                  <Mail size={15} /> <span>{maskEmail(user?.email)}</span>
                </div>
              </div>

              {profileError && <small style={{ color: '#c53030', fontSize: '0.82rem' }}>{profileError}</small>}
              {profileMessage && <small style={{ color: '#276749', fontSize: '0.82rem' }}>✓ {profileMessage}</small>}

              {editingProfile && (
                <div style={{ display: 'flex', gap: 10, marginTop: 8 }}>
                  <button type="button" onClick={() => setEditingProfile(false)}
                    style={{ flex: 1, padding: '10px', borderRadius: 8, border: '1px solid var(--c-border)', background: '#fff', cursor: 'pointer', fontWeight: 600 }}>
                    Hủy
                  </button>
                  <button type="submit" className="primary"
                    style={{ flex: 1, padding: '10px', borderRadius: 8, fontWeight: 700, display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 6 }}>
                    <Save size={14} /> Lưu
                  </button>
                </div>
              )}
            </div>
          </form>

          {/* Change password form */}
          <form onSubmit={savePassword} style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', padding: 28, border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 20 }}>
              <div style={{ width: 36, height: 36, borderRadius: 10, background: 'var(--c-primary-light)', color: 'var(--c-primary)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                <KeyRound size={18} />
              </div>
              <div>
                <h3 style={{ margin: 0, fontSize: '1.05rem', color: 'var(--c-text)' }}>Đổi mật khẩu</h3>
                <small style={{ color: 'var(--c-muted)', fontSize: '0.78rem' }}>Tối thiểu 6 ký tự</small>
              </div>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <label style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Mật khẩu hiện tại</label>
                <input name="current_password" type={showPasswords ? 'text' : 'password'} value={passwordForm.current_password} onChange={updatePasswordField} required
                  style={{ width: '100%', padding: '9px 12px', borderRadius: 8, border: '1px solid var(--c-border)', fontSize: '0.88rem', background: 'var(--c-canvas)', boxSizing: 'border-box' }} />
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <div>
                  <label style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Mật khẩu mới</label>
                  <input name="new_password" type={showPasswords ? 'text' : 'password'} value={passwordForm.new_password} onChange={updatePasswordField} required
                    style={{ width: '100%', padding: '9px 12px', borderRadius: 8, border: '1px solid var(--c-border)', fontSize: '0.88rem', background: 'var(--c-canvas)', boxSizing: 'border-box' }} />
                </div>
                <div>
                  <label style={{ display: 'block', fontSize: '0.82rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Xác nhận</label>
                  <input name="confirm_password" type={showPasswords ? 'text' : 'password'} value={passwordForm.confirm_password} onChange={updatePasswordField} required
                    style={{ width: '100%', padding: '9px 12px', borderRadius: 8, border: '1px solid var(--c-border)', fontSize: '0.88rem', background: 'var(--c-canvas)', boxSizing: 'border-box' }} />
                </div>
              </div>

              {passwordError && <small style={{ color: '#c53030', fontSize: '0.82rem' }}>{passwordError}</small>}
              {passwordMessage && <small style={{ color: '#276749', fontSize: '0.82rem' }}>✓ {passwordMessage}</small>}

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 4 }}>
                <button type="button" onClick={() => setShowPasswords(!showPasswords)}
                  style={{ background: 'none', border: 'none', cursor: 'pointer', fontSize: '0.78rem', color: 'var(--c-muted)', display: 'flex', alignItems: 'center', gap: 4 }}>
                  {showPasswords ? <EyeOff size={13} /> : <Eye size={13} />} {showPasswords ? 'Ẩn' : 'Hiện'}
                </button>
                <button type="submit" className="primary" style={{ padding: '8px 16px', borderRadius: 8, fontSize: '0.85rem', fontWeight: 700, display: 'flex', alignItems: 'center', gap: 6 }}>
                  <LockKeyhole size={13} /> Đổi mật khẩu
                </button>
              </div>
            </div>
          </form>
        </div>

        {user.role === 'CUSTOMER' && (notices.length > 0 || noticeError) && <section aria-label="Thông báo đánh giá" className="review-management">
          <h2>Thông báo đánh giá</h2>
          {noticeError && <p role="alert">{noticeError} <button onClick={() => setNoticeRetry(n => n + 1)}>Thử lại</button></p>}
          {notices.map(notice => <p key={notice.id}><strong>{notice.product_name} · Đơn #{notice.order_id}</strong><br />
            {notice.change}{notice.old_expires_at && <>. Hạn trước đây: {new Date(notice.old_expires_at).toLocaleString('vi-VN')}</>}
            {notice.expires_at && <>. Hạn sửa mới: {new Date(notice.expires_at).toLocaleString('vi-VN')}</>}
          </p>)}
        </section>}
        {user.role === 'CUSTOMER' && <ReviewManagement key={user.id} revision={reviewRevision} />}
        {/* Orders section */}
        <section style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)', padding: '28px' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
            <div>
              <span style={{ fontSize: '0.72rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700 }}>ĐƠN MUA</span>
              <h2 style={{ margin: 0, fontFamily: 'var(--font-display)', fontSize: '1.4rem', color: 'var(--c-botanical)' }}>Đơn hàng của tôi</h2>
            </div>
          </div>

          {/* Filter tabs */}
          <div className="orderFilterBar" role="group" aria-label="Lọc đơn hàng">
            {tabs.map(tab => {
              const count = orders.filter(o => matches(o, tab.key)).length
              const isActive = activeTab === tab.key
              return (
                <button key={tab.key} type="button" aria-pressed={isActive} onClick={() => setActiveTab(tab.key)}
                  style={{
                    padding: '8px 16px', borderRadius: 20, border: 'none', cursor: 'pointer', fontWeight: 600, fontSize: '0.85rem', whiteSpace: 'nowrap',
                    background: isActive ? 'var(--c-primary)' : 'var(--c-canvas)',
                    color: isActive ? '#fff' : 'var(--c-muted)', transition: 'all 0.2s',
                    display: 'flex', alignItems: 'center', gap: 6
                  }}>
                  {tab.label}
                  <span style={{ fontSize: '0.75rem', padding: '1px 6px', borderRadius: 10, background: isActive ? 'rgba(255,255,255,0.25)' : 'var(--c-border)', color: isActive ? '#fff' : 'var(--c-text)' }}>
                    {count}
                  </span>
                </button>
              )
            })}
          </div>

          {loading ? (
            <div style={{ textAlign: 'center', padding: '40px', color: 'var(--c-muted)' }}>Đang tải danh sách đơn hàng...</div>
          ) : ordersError ? (
            <div style={{ padding: 20, background: '#fff5f5', borderRadius: 10, color: '#c53030', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span>{ordersError}</span>
              <button onClick={() => setOrdersRetry(v => v + 1)} style={{ padding: '6px 12px', borderRadius: 6, border: '1px solid #fca5a5', background: '#fff', cursor: 'pointer', fontWeight: 600 }}>Thử lại</button>
            </div>
          ) : filtered.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '60px 24px' }}>
              <Package size={48} style={{ color: 'var(--c-border)', marginBottom: 12 }} />
              <b style={{ display: 'block', fontSize: '1rem', color: 'var(--c-text)', marginBottom: 4 }}>Chưa có đơn hàng trong mục này</b>
              <span style={{ fontSize: '0.85rem', color: 'var(--c-muted)' }}>Các đơn hàng mới của bạn sẽ xuất hiện tại đây.</span>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              {filtered.map(order => (
                <article key={order.id} style={{ border: '1px solid var(--c-border)', borderRadius: 14, overflow: 'hidden', background: 'var(--c-surface)', transition: 'box-shadow 0.2s' }}>
                  {/* Order card top */}
                  <div style={{ padding: '14px 20px', background: 'var(--c-canvas)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderBottom: '1px solid var(--c-border)', flexWrap: 'wrap', gap: 8 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <Package size={16} style={{ color: 'var(--c-primary)' }} />
                      <b style={{ fontSize: '0.92rem', color: 'var(--c-text)' }}>Đơn hàng #{order.id}</b>
                    </div>
                    <span style={{
                      display: 'inline-flex', alignItems: 'center', gap: 6, padding: '4px 12px', borderRadius: 20, fontSize: '0.78rem', fontWeight: 700,
                      background: order.status === 'DELIVERED' ? '#c6f6d5' : order.status === 'CANCELLED' ? '#fee2e2' : 'var(--c-primary-light)',
                      color: order.status === 'DELIVERED' ? '#22543d' : order.status === 'CANCELLED' ? '#991b1b' : 'var(--c-primary)'
                    }}>
                      {statusIcon(order.status)} {statusLabel[order.status] || order.status}
                    </span>
                  </div>

                  {/* Order items */}
                  <div style={{ padding: '16px 20px', display: 'flex', flexDirection: 'column', gap: 12 }}>
                    {order.items.map(item => (
                      <div key={item.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                          <div style={{ width: 40, height: 40, borderRadius: 8, background: 'var(--c-canvas)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 20, border: '1px solid var(--c-border)' }}>
                            🌸
                          </div>
                          <div>
                            <b style={{ fontSize: '0.9rem', color: 'var(--c-text)' }}>{item.product_name}</b>
                            <small style={{ display: 'block', color: 'var(--c-muted)', fontSize: '0.78rem' }}>
                              {item.variant_name}{item.option_summary ? ` · ${item.option_summary}` : ''} · x{item.quantity}
                            </small>
                          </div>
                        </div>
                        <strong style={{ fontSize: '0.9rem', color: 'var(--c-text)' }}>{money(item.line_total)}</strong>
                      </div>
                    ))}
                  </div>

                  {/* Order foot */}
                  <div style={{ padding: '12px 20px', background: 'var(--c-canvas)', borderTop: '1px solid var(--c-border)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
                    <span style={{ fontSize: '0.82rem', color: 'var(--c-muted)' }}>
                      {order.requested_delivery_date || 'Giao sớm nhất'} · {order.requested_time_slot || ''}
                    </span>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
                      <span style={{ fontSize: '0.88rem' }}>Thành tiền: <b style={{ color: 'var(--c-primary)', fontSize: '1.05rem', fontWeight: 800 }}>{money(order.total_amount)}</b></span>
                      <Link to={`/orders/${order.id}`} style={{ padding: '6px 14px', borderRadius: 8, border: '1px solid var(--c-border)', background: '#fff', color: 'var(--c-text)', textDecoration: 'none', fontSize: '0.82rem', fontWeight: 600 }}>
                        Xem chi tiết
                      </Link>
                      {order.items.filter((item, index, items) => canReview(order.id, item.product_id) &&
                        items.findIndex(other => other.product_id === item.product_id) === index).map(item => (
                        <button key={item.id} aria-label={`Đánh giá ${item.product_name} trong đơn ${order.id}`} onClick={() => startReview(order, item)}
                          style={{ padding: '6px 14px', borderRadius: 8, border: 'none', background: 'var(--c-primary)', color: '#fff', fontSize: '0.82rem', fontWeight: 700, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 4 }}>
                          <Star size={13} /> Đánh giá
                        </button>
                      ))}
                      {order.status !== 'DELIVERED' && order.status !== 'CANCELLED' && (
                        <button onClick={() => navigate('/messages')}
                          style={{ padding: '6px 12px', borderRadius: 8, border: '1px solid var(--c-border)', background: '#fff', color: 'var(--c-muted)', cursor: 'pointer', fontSize: '0.82rem', display: 'flex', alignItems: 'center', gap: 4 }}>
                          <MessageCircle size={13} /> Nhắn tin
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Review form inline popup */}
                  {selectedReview?.order_id === order.id && (
                    <form aria-label="Viết đánh giá" onSubmit={submitReview} style={{ padding: 20, background: 'var(--c-primary-light)', borderTop: '1px solid var(--c-primary-glow)' }}>
                      <b style={{ display: 'block', fontSize: '0.9rem', color: 'var(--c-primary-dark)', marginBottom: 10 }}>
                        Đánh giá sản phẩm: {selectedReview.product_name}
                      </b>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ fontSize: '0.85rem', fontWeight: 600 }}>Số sao:</span>
                          <select aria-label="Số sao" value={reviewRating} onChange={e => setReviewRating(Number(e.target.value))}
                            style={{ padding: '6px 12px', borderRadius: 8, border: '1px solid var(--c-border)', fontSize: '0.88rem' }}>
                            {[5, 4, 3, 2, 1].map(v => <option key={v} value={v}>{v} ⭐</option>)}
                          </select>
                        </div>
                        <textarea aria-label="Nhận xét" maxLength="2000" value={reviewComment} onChange={e => setReviewComment(e.target.value)}
                          placeholder="Chia sẻ trải nghiệm hoa nhận được..." rows={3}
                          style={{ width: '100%', padding: '10px', borderRadius: 8, border: '1px solid var(--c-border)', fontSize: '0.88rem', boxSizing: 'border-box' }} />
                        <ReviewFilePicker files={reviewFiles} onChange={setReviewFiles} />
                        {reviewError && <small role="alert" style={{ color: '#c53030' }}>{reviewError}</small>}
                        <div style={{ display: 'flex', gap: 10, justifyContent: 'flex-end' }}>
                          <button type="button" onClick={() => setSelectedReview(null)} style={{ padding: '6px 14px', borderRadius: 8, border: '1px solid var(--c-border)', background: '#fff', cursor: 'pointer' }}>Hủy</button>
                          <button type="submit" disabled={reviewBusy} className="primary" style={{ padding: '6px 16px', borderRadius: 8, fontWeight: 700 }}>Gửi đánh giá</button>
                        </div>
                      </div>
                    </form>
                  )}
                </article>
              ))}
            </div>
          )}
        </section>
      </div>
    </main>
  )
}
