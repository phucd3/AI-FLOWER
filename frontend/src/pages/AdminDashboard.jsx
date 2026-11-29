import ReviewManagement from '../components/ReviewManagement'
import AdminOnboarding from '../components/onboarding/AdminOnboarding'
import AdminCatalogCategories from '../components/AdminCatalogCategories'
import AdminRoutingLocations from '../components/AdminRoutingLocations'
import { AdminSellerFinance } from './SellerFinance'
import { Users, Store, ShoppingCart, Wallet, Truck, Bike, CheckCircle2, Clock3, AlertCircle, Plus, RefreshCw, X, ShieldAlert, Award, FileText, FolderOpen } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, COMMERCIAL_LIVE } from '../services/api'
import CommercialMIS from '../components/CommercialMIS'
import AuthorizedDeliveryPhoto from '../components/AuthorizedDeliveryPhoto'
import DeliveryReceipt, { ReceiptQueue } from '../components/DeliveryReceipt'
import { deliveryPhotoPhaseLabel } from '../utils/deliveryPhotoPhase'
import '../premium-admin.css'
import { deliveryMethodLabel } from '../utils/deliveryMethod'
import { maskEmail, maskPhone } from '../utils/privacy'

const money = n => n == null ? '—' : `${Number(n).toLocaleString('vi-VN')}đ`
const percent = (part, total) => total ? `${((part / total) * 100).toFixed(1)}%` : '0.0%'
const JOB_STATUS_LABELS = {
  CREATED: 'Mới tạo',
  SEARCHING_DRIVER: 'Đang tìm tài xế',
  DRIVER_ASSIGNED: 'Đã phân công tài xế',
  ACCEPTED: 'Tài xế đã nhận',
  DRIVER_TO_SHOP: 'Đang tới shop',
  ARRIVED_AT_SHOP: 'Đã tới shop',
  PICKED_UP: 'Đã lấy hàng',
  DRIVER_TO_CUSTOMER: 'Đang giao tới khách',
  ARRIVED_AT_CUSTOMER: 'Đã tới nơi',
  RETURN_PENDING: 'Đang trả hoa về shop',
  DELIVERED: 'Đã giao thành công',
  CANCELLED: 'Đã hủy',
  FAILED: 'Thất bại',
  EXPIRED: 'Hết hạn',
}

function AdminCODReviewPanel() {
  const kinds = { DRIVER_ADVANCE: 'Tài xế ứng tiền hoa cho shop', SELLER_ADVANCE_RECEIPT: 'Shop báo nhận tiền ứng', DRIVER_COLLECTION: 'Tài xế thu tiền khách', LEGACY_COLLECTION: 'Chứng từ thu hộ cũ' }
  const [reports, setReports] = useState([])
  const [reasons, setReasons] = useState({})
  const [loading, setLoading] = useState(true)
  const [loadFailed, setLoadFailed] = useState(false)
  const [busyId, setBusyId] = useState(null)
  const [invalidReasonId, setInvalidReasonId] = useState(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const load = async () => {
    setLoading(true); setError('')
    try { setReports(await api.adminCODCollectionReports()); setLoadFailed(false) }
    catch { setError('Chưa tải được báo cáo COD. Chọn Làm mới để thử lại.'); setLoadFailed(true) }
    finally { setLoading(false) }
  }
  useEffect(() => { load() }, [])

  const review = async (reportId, approved) => {
    const reason = (reasons[reportId] || '').trim()
    if (busyId !== null || loading || loadFailed) return
    if (reason.length < 5) {
      setInvalidReasonId(reportId)
      document.getElementById(`cod-review-reason-${reportId}`)?.focus()
      return
    }
    setInvalidReasonId(null)
    setBusyId(reportId); setError(''); setNotice('')
    try {
      await api.adminReviewCODCollection(reportId, { approved, reason })
      setNotice(approved ? 'Đã duyệt báo cáo COD.' : 'Đã từ chối báo cáo COD.')
      await load()
    } catch { setError('Chưa lưu được quyết định đối soát. Vui lòng thử lại.') }
    finally { setBusyId(null) }
  }

  return <section className="admin-card" style={{ marginBottom: 18 }}>
    <div className="admin-card-header"><div><h3 className="admin-card-title">Đối soát COD</h3><div className="admin-card-sub">Đối chiếu tiền ứng tại shop và khoản tài xế thu từ khách với chứng từ của từng bên.</div></div><button className="admin-btn admin-btn-secondary" onClick={load} disabled={loading}><RefreshCw size={14} /> Làm mới</button></div>
    <div className="admin-card-body">
      {error && <div className="formError" role="alert">{error}</div>}{notice && <div className="formSuccess" role="status">{notice}</div>}
      {loading && !reports.length ? <p role="status">Đang tải báo cáo…</p> : reports.length === 0 ? (loadFailed ? null : <p>Chưa có báo cáo COD.</p>) : <div style={{ display: 'grid', gap: 12 }}>
        {reports.map(report => <article key={report.report_id} style={{ border: '1px solid var(--c-border)', borderRadius: 12, padding: 14 }}>
          <div style={{ display: 'flex', gap: 12, justifyContent: 'space-between', flexWrap: 'wrap' }}>
            <div><b>Báo cáo #{report.report_id} · SellerOrder #{report.seller_order_id}</b><div>{kinds[report.kind] || 'Chứng từ chưa phân loại'}</div><div>Trạng thái: {report.status === 'PENDING' ? 'Chờ duyệt' : report.status === 'APPROVED' ? 'Đã duyệt' : 'Bị từ chối'}</div><div>Số tiền báo cáo: {money(report.amount)} / Cần đối chiếu: {money(report.expected_amount)}</div><div>Kết quả: {report.outcome} · Lý do: {report.reason_code}</div>{report.review_reason && <div>Lý do quyết định trước: {report.review_reason}</div>}</div>
            <AuthorizedDeliveryPhoto url={report.evidence_url} alt={`Bằng chứng COD #${report.report_id}`} style={{ width: 132, height: 132, objectFit: 'cover', borderRadius: 8 }} />
          </div>
          {report.status === 'PENDING' && <div style={{ display: 'grid', gap: 8, marginTop: 10 }}>
            <label htmlFor={`cod-review-reason-${report.report_id}`}>Lý do quyết định</label>
            <textarea id={`cod-review-reason-${report.report_id}`} aria-label={`Lý do duyệt báo cáo ${report.report_id}`} required minLength={5} maxLength={500} aria-invalid={invalidReasonId === report.report_id || undefined} aria-describedby={invalidReasonId === report.report_id ? `cod-review-error-${report.report_id}` : undefined} value={reasons[report.report_id] || ''} onChange={event => { if (invalidReasonId === report.report_id) setInvalidReasonId(null); setReasons(value => ({ ...value, [report.report_id]: event.target.value })) }} placeholder="Nhập ít nhất 5 ký tự" />
            {invalidReasonId === report.report_id && <small id={`cod-review-error-${report.report_id}`} role="alert">Nhập lý do ít nhất 5 ký tự cho quyết định.</small>}
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}><button className="admin-btn admin-btn-primary" disabled={loading || loadFailed || busyId !== null} onClick={() => review(report.report_id, true)}>{busyId === report.report_id ? 'Đang xử lý…' : 'Duyệt'}</button><button className="admin-btn admin-btn-secondary" disabled={loading || loadFailed || busyId !== null} onClick={() => review(report.report_id, false)}>Từ chối</button></div>
          </div>}
        </article>)}
      </div>}
    </div>
  </section>
}

function FailedReturnRefund({ job, onChange }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const preview = job.failed_return_refund
  if (!preview) return null
  if (result || preview.status === 'REFUNDED') return <p role="status">Đã hoàn {money(result?.amount ?? preview.amount)} về ví khách.</p>
  if (!preview.eligible) return <p>Chưa đủ điều kiện hoàn tiền cho khách.</p>
  const submit = async event => {
    event.preventDefault()
    const note = reason.trim()
    if (note.length < 5) { setError('Nhập lý do ít nhất 5 ký tự.'); return }
    if (busy || !window.confirm(`Hoàn ${money(preview.amount)} về ví khách cho chuyến #${job.id}?`)) return
    setBusy(true); setError('')
    try {
      setResult(await api.adminRefundFailedReturn(job.id, note))
      await onChange()
    } catch { setError('Chưa thực hiện được hoàn tiền. Vui lòng thử lại.') }
    finally { setBusy(false) }
  }
  return <form onSubmit={submit} aria-label={`Hoàn tiền chuyến ${job.id}`}>
    <p>Số tiền khách đã thanh toán đủ điều kiện hoàn: {money(preview.amount)}.</p>
    <label>Lý do hoàn tiền<textarea value={reason} required minLength={5} maxLength={500} onChange={e => setReason(e.target.value)} /></label>
    {error && <p role="alert">{error}</p>}
    <button className="admin-btn admin-btn-primary" disabled={busy}>{busy ? 'Đang hoàn tiền…' : 'Hoàn tiền về ví khách'}</button>
  </form>
}

export default function AdminDashboard() {
  const [tab, setTab] = useState('overview')
  const [summary, setSummary] = useState(null)
  const [jobs, setJobs] = useState([])
  const [drivers, setDrivers] = useState([])
  const [onboardingEnabled, setOnboardingEnabled] = useState(COMMERCIAL_LIVE)
  useEffect(() => {
    if (COMMERCIAL_LIVE) return
    let mounted = true
    api.registrationOptions().then(data => { if (mounted) setOnboardingEnabled(data.email_public) }).catch(() => {})
    return () => { mounted = false }
  }, [])
  const [wallets, setWallets] = useState([])
  const [walletTxs, setWalletTxs] = useState([])
  const [orders, setOrders] = useState([])
  const [usersList, setUsersList] = useState([])
  const [shopsList, setShopsList] = useState([])
  const [available, setAvailable] = useState({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [actionNotice, setActionNotice] = useState('')
  const [actionBusy, setActionBusy] = useState(false)

  // Driver creation form modal/state
  const [newDriverEmail, setNewDriverEmail] = useState('')
  const [newDriverPassword, setNewDriverPassword] = useState('')
  const [newDriverName, setNewDriverName] = useState('')
  const [newDriverPhone, setNewDriverPhone] = useState('')
  const [newDriverVehicle, setNewDriverVehicle] = useState('Xe máy Honda Wave')
  const [newDriverPlate, setNewDriverPlate] = useState('29A-123.45')
  const [showDriverForm, setShowDriverForm] = useState(false)

  // Assign driver modal/state
  const [assigningJobId, setAssigningJobId] = useState(null)
  const [selectedDriverId, setSelectedDriverId] = useState('')

  // Delivery photos viewer
  const [viewingPhotosJobId, setViewingPhotosJobId] = useState(null)
  const [deliveryPhotosCache, setDeliveryPhotosCache] = useState({})
  const [photosLoading, setPhotosLoading] = useState({})
  const [photoErrors, setPhotoErrors] = useState({})

  const loadDeliveryPhotos = async (jobId) => {
    if (deliveryPhotosCache[jobId]) { setViewingPhotosJobId(jobId); return }
    setPhotosLoading(current => ({ ...current, [jobId]: true }))
    setPhotoErrors(current => ({ ...current, [jobId]: '' }))
    setViewingPhotosJobId(jobId)
    try {
      const data = await api.adminDeliveryPhotos(jobId)
      setDeliveryPhotosCache(c => ({ ...c, [jobId]: Array.isArray(data) ? data : (data?.photos || []) }))
    } catch (err) {
      setPhotoErrors(current => ({ ...current, [jobId]: err.message }))
    } finally {
      setPhotosLoading(current => ({ ...current, [jobId]: false }))
    }
  }

  const loadData = async () => {
    setLoading(true)
    setError('')
    try {
      const requests = [
        ['summary', api.adminSummary(), setSummary],
        ['jobs', api.adminDeliveryJobs(), setJobs],
        ['drivers', api.adminDrivers(), setDrivers],
        ['wallets', api.adminGetWallets(), setWallets],
        ['ledger', api.adminGetWalletTransactions(), setWalletTxs],
        ['orders', api.adminGetOrders(), setOrders],
        ['users', api.adminGetUsers(), setUsersList],
        ['shops', api.adminGetShops(), setShopsList],
      ]
      const results = await Promise.allSettled(requests.map(([, request]) => request))
      const loaded = {}
      results.forEach((result, index) => {
        const [key, , save] = requests[index]
        loaded[key] = result.status === 'fulfilled' && (key === 'summary' ? Boolean(result.value) : Array.isArray(result.value))
        if (loaded[key]) save(result.value)
      })
      setAvailable(loaded)
      if (Object.values(loaded).includes(false)) setError('Một số dữ liệu quản trị chưa tải được. Nhấn Làm mới để thử lại.')
    } catch (e) {
      setError(e.message || 'Lỗi tải dữ liệu quản trị')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { loadData() }, [])

  const handleCreateDriver = async (e) => {
    e.preventDefault()
    if (!newDriverEmail || !newDriverPassword || !newDriverName || !newDriverPhone) {
      setError('Vui lòng điền đủ email, mật khẩu, họ tên và số điện thoại tài xế.')
      return
    }
    setActionBusy(true)
    setError('')
    try {
      await api.adminCreateDriver({
          email: newDriverEmail,
          password: newDriverPassword,
          full_name: newDriverName,
          phone: newDriverPhone,
          vehicle_type: newDriverVehicle,
          license_plate: newDriverPlate,
      })
      setActionNotice('Thêm tài xế mới thành công!')
      setShowDriverForm(false)
      setNewDriverEmail('')
      setNewDriverPassword('')
      setNewDriverName('')
      setNewDriverPhone('')
      await loadData()
    } catch (err) {
      setError(err.message || 'Tạo tài xế thất bại')
    } finally {
      setActionBusy(false)
    }
  }

  const handleAssignDriver = async (jobId) => {
    if (!selectedDriverId) return
    setActionBusy(true)
    setError('')
    try {
      await api.adminAssignDriver(jobId, Number(selectedDriverId))
      setActionNotice(`Đã phân công tài xế #${selectedDriverId} cho Chuyến #${jobId}`)
      setAssigningJobId(null)
      setSelectedDriverId('')
      await loadData()
    } catch (err) {
      setError(err.message || 'Không thể phân công tài xế')
    } finally {
      setActionBusy(false)
    }
  }

  const handleUpdateJobStatus = async (jobId, status) => {
    setActionBusy(true)
    setError('')
    try {
      await api.adminUpdateJobStatus(jobId, status)
      setActionNotice(`Cập nhật Chuyến #${jobId} sang ${JOB_STATUS_LABELS[status] || status}`)
      await loadData()
    } catch (err) {
      setError(err.message || 'Không thể cập nhật trạng thái chuyến')
    } finally {
      setActionBusy(false)
    }
  }

  return (
    <main className="page admin-page">
      {/* Admin Header */}
      <div className="admin-header">
        <div className="admin-header-deco">⚙️</div>
        <div className="admin-header-copy">
          <h1>Trung tâm Điều hành & Quản trị</h1>
          <p>Theo dõi vận chuyển, đơn hàng và dòng tiền toàn sàn.</p>
        </div>
        <div className="admin-header-actions">
          <button
            type="button"
            className="admin-btn admin-btn-secondary"
            onClick={loadData}
            disabled={loading}
            style={{ background: 'rgba(255,255,255,0.15)', color: '#fff', border: '1px solid rgba(255,255,255,0.3)', backdropFilter: 'blur(8px)' }}
          >
            <RefreshCw size={14} style={{ marginRight: 6, animation: loading ? 'spinFast 1s linear infinite' : 'none' }} />
            {loading ? 'Đang đồng bộ...' : 'Làm mới'}
          </button>
        </div>
      </div>


      {/* KPI Cards Strip */}
      {available.summary && summary && (
        <div className="admin-kpi-grid">
          <div className="admin-kpi-card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div className="admin-kpi-icon"><Wallet size={20} /></div>
              <span className="badge badge-info">Tổng GMV</span>
            </div>
            <div className="admin-kpi-value">{money(summary.gmv)}</div>
            <div className="admin-kpi-label">Tổng giá trị giao dịch</div>
            <div className="admin-kpi-sub">
              {summary.monetary_metrics_unavailable_reason ? 'Chưa cấu hình tiền tệ' : 'Cohort đơn đã giao & đã thanh toán'}
            </div>
          </div>

          <div className="admin-kpi-card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div className="admin-kpi-icon" style={{ background: '#EAF7EF', color: '#2E7D52' }}><ShoppingCart size={20} /></div>
              <span className="badge badge-success">{summary.delivered_orders} đã giao</span>
            </div>
            <div className="admin-kpi-value">{summary.total_orders.toLocaleString('vi-VN')}</div>
            <div className="admin-kpi-label">Tổng đơn hàng</div>
            <div className="admin-kpi-sub">
              Hoàn thành: {percent(summary.delivered_orders, summary.total_orders)}
            </div>
          </div>

          <div className="admin-kpi-card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div className="admin-kpi-icon" style={{ background: '#FFF8E6', color: '#B26A00' }}><Store size={20} /></div>
              <span className="badge badge-warning">{summary.active_sellers} hoạt động</span>
            </div>
            <div className="admin-kpi-value">{summary.total_sellers}</div>
            <div className="admin-kpi-label">Đối tác Cửa hàng (Sellers)</div>
            <div className="admin-kpi-sub">Mạng lưới nhà cung cấp</div>
          </div>

          {available.drivers && available.jobs && <div className="admin-kpi-card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div className="admin-kpi-icon" style={{ background: '#ede9fe', color: '#5b21b6' }}><Bike size={20} /></div>
              <span className="badge badge-purple">{drivers.filter(d => d.status === 'AVAILABLE').length} sẵn sàng</span>
            </div>
            <div className="admin-kpi-value">{drivers.length}</div>
            <div className="admin-kpi-label">Đội ngũ Tài xế</div>
            <div className="admin-kpi-sub">Đang thực hiện {jobs.filter(j => !['DELIVERED', 'CANCELLED'].includes(j.status)).length} chuyến</div>
          </div>}
        </div>
      )}

      {/* Tab Navigation */}
      <nav className="admin-tabs" aria-label="Điều hướng quản trị">
        {[
          { key: 'overview', label: 'Tổng quan & AI Copilot', icon: <Store size={15} />, count: null },
          { key: 'deliveries', label: 'Vận đơn & Tuyến giao', icon: <Truck size={15} />, count: available.jobs ? jobs.length : null },
          { key: 'drivers', label: 'Đội ngũ Tài xế', icon: <Bike size={15} />, count: available.drivers ? drivers.length : null },
          { key: 'wallets', label: 'Ví & Dòng tiền', icon: <Wallet size={15} />, count: available.wallets ? wallets.length : null },
          { key: 'sellerFinance', label: 'Đối soát Seller', icon: <FileText size={15} />, count: null },
          { key: 'orders', label: 'Toàn bộ Đơn hàng', icon: <ShoppingCart size={15} />, count: available.orders ? orders.length : null },
          { key: 'reviews', label: 'Đánh giá sản phẩm', icon: <Store size={15} />, count: null },
          ...(onboardingEnabled ? [{ key: 'onboarding', label: 'Duyệt hồ sơ', icon: <Users size={15} />, count: null }] : []),
          ...(COMMERCIAL_LIVE ? [{ key: 'catalogCategories', label: 'Danh mục sản phẩm', icon: <FolderOpen size={15} />, count: null }] : []),
          { key: 'users', label: 'Người dùng & Cửa hàng', icon: <Users size={15} />, count: available.users ? usersList.length : null },
        ].map(t => (
          <button
            key={t.key}
            type="button"
            className={`admin-tab-btn ${tab === t.key ? 'active' : ''}`}
            aria-pressed={tab === t.key}
            onClick={() => setTab(t.key)}
          >
            {t.icon}
            {t.label}
            {t.count !== null && <span className="admin-tab-count">{t.count}</span>}
          </button>
        ))}
      </nav>

      {/* Notices */}
      <div style={{ padding: '0 24px' }}>
        {error && (
          <div className="notice" style={{ background: '#fff5f5', color: '#c53030', borderColor: '#feb2b2', marginBottom: 16 }}>
            {error}
          </div>
        )}
        {actionNotice && (
          <div className="notice" style={{ background: '#f0fff4', color: '#276749', borderColor: '#9ae6b4', marginBottom: 16 }}>
            ✓ {actionNotice}
          </div>
        )}
      </div>

      {/* Main Content Area */}
      <div className="admin-content">
        {COMMERCIAL_LIVE && <div hidden={tab !== 'overview'}><CommercialMIS /></div>}

        {tab === 'onboarding' && <AdminOnboarding />}
        {tab === 'catalogCategories' && <AdminCatalogCategories />}
        {tab === 'reviews' && <ReviewManagement admin />}
        {tab === 'sellerFinance' && <AdminSellerFinance />}
        {/* TAB 1: OVERVIEW */}
        {tab === 'overview' && available.summary && summary && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
            <div className="admin-overview-columns">
              {/* Operational Stats */}
              <section className="admin-card">
                <div className="admin-card-header">
                  <div>
                    <h3 className="admin-card-title">Chỉ số vận hành cốt lõi</h3>
                    <div className="admin-card-sub">Hiệu suất xử lý và hoàn tất đơn hàng</div>
                  </div>
                </div>
                <div className="admin-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', paddingBottom: 10, borderBottom: '1px solid var(--c-border)' }}>
                    <span style={{ color: 'var(--c-muted)', fontSize: '0.88rem' }}>Tỷ lệ giao thành công</span>
                    <strong style={{ color: '#2E7D52' }}>{percent(summary.delivered_orders, summary.total_orders)}</strong>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', paddingBottom: 10, borderBottom: '1px solid var(--c-border)' }}>
                    <span style={{ color: 'var(--c-muted)', fontSize: '0.88rem' }}>Tỷ lệ đơn hủy</span>
                    <strong style={{ color: '#C0392B' }}>{percent(summary.cancelled_orders, summary.total_orders)}</strong>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', paddingBottom: 10, borderBottom: '1px solid var(--c-border)' }}>
                    <span style={{ color: 'var(--c-muted)', fontSize: '0.88rem' }}>Giá trị đơn trung bình (AOV)</span>
                    <strong style={{ color: 'var(--c-admin)' }}>{money(summary.average_order_value)}</strong>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span style={{ color: 'var(--c-muted)', fontSize: '0.88rem' }}>Thanh toán cần rà soát</span>
                    <strong style={{ color: summary.payment_status_review_orders > 0 ? '#B26A00' : 'var(--c-text)' }}>
                      {summary.payment_status_review_orders || 0} đơn
                    </strong>
                  </div>
                </div>
              </section>

              {/* AI Logistics Copilot */}
              <section className="admin-card" style={{ background: 'linear-gradient(180deg, #fff 0%, #F8FAFC 100%)' }}>
                <div className="admin-card-header">
                  <div>
                    <span className="badge badge-info" style={{ marginBottom: 4 }}>AI LOGISTICS COPILOT</span>
                    <h3 className="admin-card-title">Gợi ý phân bổ & Tối ưu luồng</h3>
                    <p className="admin-card-sub">{summary.logistics_copilot_mode === 'gemini_priority' ? 'Gemini ưu tiên cảnh báo từ số liệu tổng hợp.' : 'Cảnh báo theo quy tắc vận hành.'}</p>
                  </div>
                </div>
                <div className="admin-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                  {(summary.ai_recommendations || []).map((item, idx) => (
                    <div key={idx} style={{ display: 'flex', gap: 10, alignItems: 'flex-start', background: 'var(--c-canvas)', padding: '10px 14px', borderRadius: 10, fontSize: '0.85rem' }}>
                      <span style={{ color: 'var(--c-admin)' }}>✨</span>
                      <span style={{ color: 'var(--c-text)', lineHeight: 1.5 }}>{item}</span>
                    </div>
                  ))}
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginTop: 8 }}>
                    <div style={{ padding: '10px 14px', background: 'var(--c-admin-bg)', borderRadius: 10, textAlign: 'center' }}>
                      <div style={{ fontSize: '0.75rem', color: 'var(--c-admin)', fontWeight: 700 }}>ĐƠN CHỜ XỬ LÝ</div>
                      <div style={{ fontSize: '1.4rem', fontWeight: 800, color: 'var(--c-admin-dark)' }}>{summary.pending_orders || 0}</div>
                    </div>
                    <div style={{ padding: '10px 14px', background: '#FDF2F1', borderRadius: 10, textAlign: 'center' }}>
                      <div style={{ fontSize: '0.75rem', color: '#C0392B', fontWeight: 700 }}>Đơn giao nhanh</div>
                      <div style={{ fontSize: '1.4rem', fontWeight: 800, color: '#C0392B' }}>{summary.express_orders || 0}</div>
                    </div>
                  </div>
                </div>
              </section>
            </div>

            {/* Top Products */}
            <section className="admin-card">
              <div className="admin-card-header">
                <div>
                  <h3 className="admin-card-title">Mặt hàng dẫn đầu doanh số</h3>
                  <div className="admin-card-sub">Tổng hợp theo cohort đơn hàng đã giao và đã xác nhận thanh toán</div>
                </div>
              </div>
              <div className="admin-card-body">
                {summary.top_products === null ? (
                  <p style={{ color: 'var(--c-muted)', margin: 0 }}>{summary.top_products_unavailable_reason || 'Không đủ dữ liệu mặt hàng để tổng hợp.'}</p>
                ) : summary.top_products.length ? (
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 14 }}>
                    {summary.top_products.map((item, idx) => (
                      <div key={item.product_id} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '12px 16px', background: 'var(--c-canvas)', borderRadius: 12, border: '1px solid var(--c-border)' }}>
                        <div style={{ width: 36, height: 36, borderRadius: '50%', background: 'var(--c-admin-bg)', color: 'var(--c-admin)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 800, fontSize: '0.9rem' }}>
                          #{idx + 1}
                        </div>
                        <div style={{ flex: 1 }}>
                          <b style={{ display: 'block', fontSize: '0.9rem', color: 'var(--c-text)' }}>{item.product_name}</b>
                          <small style={{ color: 'var(--c-muted)', fontSize: '0.8rem' }}>Đã bán: <b style={{ color: 'var(--c-admin)' }}>{item.quantity}</b> bó</small>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p style={{ color: 'var(--c-muted)', margin: 0 }}>Chưa có mặt hàng trong cohort đã giao và xác nhận thanh toán.</p>
                )}
              </div>
            </section>
          </div>
        )}

        {/* TAB 2: DELIVERIES */}
        {tab === 'deliveries' && <AdminCODReviewPanel />}
        {tab === 'deliveries' && COMMERCIAL_LIVE && <AdminRoutingLocations />}
        {tab === 'deliveries' && <ReceiptQueue />}
        {tab === 'deliveries' && available.jobs && available.drivers && (
          <section className="admin-card">
            <div className="admin-card-header">
              <div>
                <h3 className="admin-card-title">Quản lý Tuyến giao & Vận đơn ({jobs.length})</h3>
                <div className="admin-card-sub">Điều phối tài xế theo thời gian thực và cập nhật tiến trình cuốc giao</div>
              </div>
            </div>
            <div className="admin-card-body">
              {!jobs.length ? (
                <p style={{ color: 'var(--c-muted)', textAlign: 'center', padding: '30px 0' }}>Chưa có cuốc giao hàng nào trong hệ thống.</p>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                  {jobs.map(job => (
                    <div key={job.id} aria-label={`Cuốc giao ${job.id}`} role="group" style={{ border: '1px solid var(--c-border)', borderRadius: 14, padding: '18px 20px', background: 'var(--c-canvas)' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
                        <div className="admin-job-meta">
                          <strong>Cuốc #{job.id}</strong>
                          <span className={`badge ${job.status === 'DELIVERED' ? 'badge-success' : job.status === 'CANCELLED' ? 'badge-danger' : 'badge-info'}`}>
                            {job.delivery?.status === 'ROUTING_REVIEW' ? 'Cần xác minh lại điểm giao nhận' : JOB_STATUS_LABELS[job.status] || job.status}
                          </span>
                          <span className="badge badge-neutral">{deliveryMethodLabel(job.delivery?.type)}</span>
                          {job.delivery?.provider === 'GRABEXPRESS' && <small>GrabExpress (lịch sử) · {job.delivery.status}</small>}
                        </div>
                        <div style={{ fontWeight: 700, color: 'var(--c-admin)', fontSize: '0.95rem' }}>
                          Cước ship: {money(job.delivery?.fee)}
                        </div>
                      </div>

                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 10, fontSize: '0.85rem', color: 'var(--c-text)', marginBottom: 14 }}>
                        <div><b>Khách nhận:</b> {job.delivery?.recipient_name} ({job.delivery?.recipient_phone})</div>
                        <div><b>Địa chỉ:</b> {job.delivery?.address}</div>
                        <div><b>Lịch giao mong muốn</b> {job.delivery?.date} · Khung {job.delivery?.slot}</div>
                        <div>
                          <b>Khoảng cách:</b> {job.delivery?.distance_km != null ? `${Number(job.delivery.distance_km).toFixed(2)} km` : '—'}
                          {job.delivery?.eta_min && ` (ETA: ${job.delivery.eta_min}-${job.delivery.eta_max}p)`}
                        </div>
                        {job.delivery?.type === 'STANDARD' && (
                          <div style={{ gridColumn: '1 / -1', color: job.delivery.sla_breached ? '#B42318' : 'var(--c-text)' }}>
                            <b>Giao tiêu chuẩn:</b>{' '}
                            {job.delivery.route_eta_minutes != null
                              ? `ETA toàn tuyến ${job.delivery.route_eta_minutes} phút (đã gồm dự phòng 15 phút khi xét hạn)`
                              : 'Chưa có ETA tuyến khả dụng'}
                            {job.delivery.sla_started_at && ` · Bắt đầu ${new Date(job.delivery.sla_started_at).toLocaleString('vi-VN')}`}
                            {job.delivery.sla_deadline_at && ` · Hạn ${new Date(job.delivery.sla_deadline_at).toLocaleString('vi-VN')}`}
                            {job.delivery.sla_breached && ' · Đã vi phạm SLA'}
                          </div>
                        )}
                        <div>
                          <b>Tài xế nhận cuốc:</b>{' '}
                          {job.driver_id ? (
                            <span style={{ color: '#2E7D52', fontWeight: 700 }}>Tài xế #{job.driver_id}</span>
                          ) : (
                            <span style={{ color: '#B26A00', fontWeight: 700 }}>Chưa phân công</span>
                          )}
                        </div>
                      </div>

                      <FailedReturnRefund job={job} onChange={loadData} />
                      {['ARRIVED_AT_CUSTOMER', 'DELIVERED'].includes(job.status) && <DeliveryReceipt role="ADMIN" id={job.id} />}
                      {/* Action buttons */}
                      {job.delivery?.provider !== 'GRABEXPRESS' && job.delivery?.status !== 'ROUTING_REVIEW' && !['DELIVERED', 'FAILED', 'EXPIRED', 'RETURN_PENDING', 'CANCELLED'].includes(job.status) && (
                        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', paddingTop: 10, borderTop: '1px solid var(--c-border)' }}>
                          {assigningJobId === job.id ? (
                            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                              <select
                                aria-label={`Tài xế cho cuốc ${job.id}`}
                                value={selectedDriverId}
                                onChange={e => setSelectedDriverId(e.target.value)}
                                style={{ padding: '8px 12px', borderRadius: 8, border: '1px solid var(--c-border)', fontSize: '0.85rem' }}
                              >
                                <option value="">-- Chọn tài xế điều phối --</option>
                                {drivers.map(d => (
                                  <option key={d.id} value={d.id}>
                                    {d.full_name} ({maskPhone(d.phone)}) - {d.status}
                                  </option>
                                ))}
                              </select>
                              <button
                                type="button"
                                className="admin-btn admin-btn-primary"
                                disabled={!selectedDriverId || actionBusy}
                                onClick={() => handleAssignDriver(job.id)}
                              >
                                Xác nhận gán tài xế
                              </button>
                              <button
                                type="button"
                                className="admin-btn admin-btn-secondary"
                                onClick={() => setAssigningJobId(null)}
                              >
                                Hủy
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className="admin-btn admin-btn-secondary"
                              onClick={() => {
                                setAssigningJobId(job.id)
                                setSelectedDriverId(job.driver_id ? String(job.driver_id) : '')
                              }}
                            >
                              <Bike size={14} style={{ marginRight: 6 }} />
                              {job.driver_id ? 'Đổi tài xế điều phối' : 'Phân công tài xế ngay'}
                            </button>
                          )}

                          {['DRIVER_ASSIGNED', 'PICKED_UP', 'DRIVER_TO_CUSTOMER', 'ARRIVED_AT_CUSTOMER'].includes(job.status) && (
                            <p style={{ color: 'var(--c-muted)', fontSize: '0.82rem', margin: 0 }}>
                              Tài xế cập nhật trạng thái sau khi gửi đủ bằng chứng nhận và giao hàng.
                            </p>
                          )}
                        </div>
                      )}
                      {['DELIVERED', 'FAILED', 'RETURN_PENDING'].includes(job.status) && (
                        <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--c-border)' }}>
                          <button
                            type="button"
                            className="admin-btn admin-btn-secondary"
                            onClick={() => viewingPhotosJobId === job.id ? setViewingPhotosJobId(null) : loadDeliveryPhotos(job.id)}
                            style={{ fontSize: '0.82rem' }}
                          >
                            📸 {viewingPhotosJobId === job.id ? 'Ẩn ảnh' : 'Xem bằng chứng giao hàng'}
                          </button>
                          {viewingPhotosJobId === job.id && (
                            <div style={{ marginTop: 10 }}>
                              {photosLoading[job.id] ? (
                                <p style={{ color: 'var(--c-muted)', fontSize: '0.85rem' }}>Đang tải ảnh…</p>
                              ) : photoErrors[job.id] ? (
                                <p role="alert">{photoErrors[job.id]} <button type="button" onClick={() => loadDeliveryPhotos(job.id)}>Thử lại</button></p>
                              ) : (deliveryPhotosCache[job.id] || []).length === 0 ? (
                                <p style={{ color: 'var(--c-muted)', fontSize: '0.85rem' }}>Chưa có ảnh xác nhận.</p>
                              ) : (
                                <>
                                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(100px, 1fr))', gap: 8 }}>
                                    {(deliveryPhotosCache[job.id] || []).map(p => {
                                      const phaseLabel = deliveryPhotoPhaseLabel(p?.phase)
                                      return (
                                      <div key={p.id} className="admin-delivery-photo-card" style={{ position: 'relative' }}>
                                        <span className="admin-delivery-photo-label">{phaseLabel}</span>
                                        <AuthorizedDeliveryPhoto url={p.url}
                                          style={{ width: '100%', aspectRatio: '1', objectFit: 'cover', borderRadius: 8, border: '1px solid var(--c-border)' }}
                                          alt={phaseLabel} />
                                      </div>
                                      )
                                    })}
                                  </div>
                                  {deliveryPhotosCache[job.id]?.[0]?.uploaded_at && (
                                    <p style={{ fontSize: '0.76rem', color: 'var(--c-muted)', marginTop: 6, marginBottom: 0 }}>
                                      Tài xế #{deliveryPhotosCache[job.id][0].driver_id} · Chụp lúc {new Date(deliveryPhotosCache[job.id][0].uploaded_at).toLocaleString('vi-VN')}
                                    </p>
                                  )}
                                </>
                              )}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        )}

        {/* TAB 3: DRIVERS */}
        {tab === 'drivers' && available.drivers && (
          <section className="admin-card">
            <div className="admin-card-header">
              <div>
                <h3 className="admin-card-title">Đội ngũ Tài xế Giao hàng ({drivers.length})</h3>
                <div className="admin-card-sub">Quản trị danh sách nhân sự giao hàng và trạng thái trực tuyến</div>
              </div>
              <button
                type="button"
                className="admin-btn admin-btn-primary"
                onClick={() => setShowDriverForm(!showDriverForm)}
              >
                <Plus size={15} style={{ marginRight: 6 }} /> Thêm tài xế mới
              </button>
            </div>
            <div className="admin-card-body">
              {showDriverForm && (
                <form onSubmit={handleCreateDriver} style={{ background: 'var(--c-canvas)', padding: 20, borderRadius: 12, marginBottom: 20, border: '1px solid var(--c-border)' }}>
                  <h4 style={{ margin: '0 0 14px', fontSize: '1rem', color: 'var(--c-admin)' }}>Tạo tài khoản Tài xế mới</h4>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12 }}>
                    <div>
                      <label style={{ display: 'block', fontSize: '0.8rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Email đăng nhập *</label>
                      <input type="email" value={newDriverEmail} onChange={e => setNewDriverEmail(e.target.value)} required placeholder="driver@flowerai.vn" style={{ width: '100%', padding: '8px 12px', borderRadius: 8, border: '1px solid var(--c-border)', boxSizing: 'border-box' }} />
                    </div>
                    <div>
                      <label style={{ display: 'block', fontSize: '0.8rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Mật khẩu khởi tạo *</label>
                      <input type="password" value={newDriverPassword} onChange={e => setNewDriverPassword(e.target.value)} required minLength={8} placeholder="Tối thiểu 8 ký tự" style={{ width: '100%', padding: '8px 12px', borderRadius: 8, border: '1px solid var(--c-border)', boxSizing: 'border-box' }} />
                    </div>
                    <div>
                      <label style={{ display: 'block', fontSize: '0.8rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Họ và tên *</label>
                      <input value={newDriverName} onChange={e => setNewDriverName(e.target.value)} required placeholder="Trần Văn Tài" style={{ width: '100%', padding: '8px 12px', borderRadius: 8, border: '1px solid var(--c-border)', boxSizing: 'border-box' }} />
                    </div>
                    <div>
                      <label style={{ display: 'block', fontSize: '0.8rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Số điện thoại *</label>
                      <input value={newDriverPhone} onChange={e => setNewDriverPhone(e.target.value)} required placeholder="0901234567" style={{ width: '100%', padding: '8px 12px', borderRadius: 8, border: '1px solid var(--c-border)', boxSizing: 'border-box' }} />
                    </div>
                    <div>
                      <label style={{ display: 'block', fontSize: '0.8rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Loại phương tiện</label>
                      <input value={newDriverVehicle} onChange={e => setNewDriverVehicle(e.target.value)} placeholder="Xe máy Honda" style={{ width: '100%', padding: '8px 12px', borderRadius: 8, border: '1px solid var(--c-border)', boxSizing: 'border-box' }} />
                    </div>
                    <div>
                      <label style={{ display: 'block', fontSize: '0.8rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Biển số xe</label>
                      <input value={newDriverPlate} onChange={e => setNewDriverPlate(e.target.value)} placeholder="29A-123.45" style={{ width: '100%', padding: '8px 12px', borderRadius: 8, border: '1px solid var(--c-border)', boxSizing: 'border-box' }} />
                    </div>
                  </div>
                  <div style={{ marginTop: 16, display: 'flex', gap: 10 }}>
                    <button type="submit" className="admin-btn admin-btn-primary" disabled={actionBusy}>Lưu tài xế</button>
                    <button type="button" className="admin-btn admin-btn-secondary" onClick={() => setShowDriverForm(false)}>Đóng</button>
                  </div>
                </form>
              )}

              <div className="admin-table-wrap" role="region" tabIndex={0} aria-label="Danh sách tài xế">
                <table className="admin-table">
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>Họ tên & Liên hệ</th>
                      <th>Phương tiện</th>
                      <th className="center">Trạng thái</th>
                      <th className="center">Đánh giá</th>
                      <th className="right">Tổng cuốc</th>
                      <th className="right">Tổng thu nhập</th>
                    </tr>
                  </thead>
                  <tbody>
                    {drivers.map(driver => (
                      <tr key={driver.id}>
                        <td style={{ fontWeight: 700 }}>#{driver.id}</td>
                        <td>
                          <b style={{ display: 'block', color: 'var(--c-text)' }}>{driver.full_name}</b>
                          <small style={{ color: 'var(--c-muted)' }}>{maskPhone(driver.phone)}</small>
                        </td>
                        <td>
                          <div>{driver.vehicle_type || 'Xe máy'}</div>
                          <small style={{ color: 'var(--c-muted)' }}>{driver.license_plate || '—'}</small>
                        </td>
                        <td className="center">
                          <span className={`badge ${driver.status === 'AVAILABLE' ? 'badge-success' : driver.status === 'BUSY' ? 'badge-warning' : 'badge-neutral'}`}>
                            ● {driver.status}
                          </span>
                        </td>
                        <td className="center">
                          <span style={{ fontWeight: 700, color: '#F59E0B' }}>{driver.rating || 5.0} ⭐</span>
                        </td>
                        <td className="right" style={{ fontWeight: 600 }}>{driver.total_deliveries || 0}</td>
                        <td className="right" style={{ fontWeight: 700, color: 'var(--c-admin)' }}>
                          {money(driver.total_earnings)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        )}

        {/* TAB 4: WALLETS */}
        {tab === 'wallets' && available.wallets && available.ledger && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
            <section className="admin-card">
              <div className="admin-card-header">
                <div>
                  <h3 className="admin-card-title">Quản lý Ví Người Dùng ({wallets.length})</h3>
                  <div className="admin-card-sub">Kiểm toán số dư khả dụng và tính toàn vẹn của ví mô phỏng</div>
                </div>
              </div>
              <div className="admin-card-body">
                <div className="admin-table-wrap" role="region" tabIndex={0} aria-label="Số dư ví">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>Mã Ví</th>
                        <th>Chủ sở hữu</th>
                        <th className="center">Vai trò</th>
                        <th className="right">Số dư khả dụng</th>
                        <th className="center">Trạng thái</th>
                      </tr>
                    </thead>
                    <tbody>
                      {wallets.map(w => (
                        <tr key={w.id}>
                          <td style={{ fontWeight: 700 }}>#{w.id}</td>
                          <td>
                            <b style={{ display: 'block' }}>{w.user_name}</b>
                            <small style={{ color: 'var(--c-muted)' }}>{maskEmail(w.user_email)}</small>
                          </td>
                          <td className="center">
                            <span className="badge badge-neutral">{w.user_role}</span>
                          </td>
                          <td className="right" style={{ fontWeight: 800, color: 'var(--c-admin)', fontSize: '0.95rem' }}>
                            {money(w.balance)}
                          </td>
                          <td className="center">
                            <span className={`badge ${w.is_active ? 'badge-success' : 'badge-danger'}`}>
                              {w.is_active ? '● Hoạt động' : '● Bị khóa'}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>

            <section className="admin-card">
              <div className="admin-card-header">
                <div>
                  <h3 className="admin-card-title">Nhật ký Giao dịch Ví toàn hệ thống ({walletTxs.length})</h3>
                  <div className="admin-card-sub">Đối soát giao dịch nạp tiền, thanh toán đơn và hoàn tiền tự động</div>
                </div>
              </div>
              <div className="admin-card-body">
                <div className="admin-table-wrap" role="region" tabIndex={0} aria-label="Giao dịch ví">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>Thời gian</th>
                        <th>Mã Ví</th>
                        <th>Loại GD</th>
                        <th>Mô tả & Tham chiếu</th>
                        <th className="right">Biến động</th>
                        <th className="right">Số dư sau</th>
                      </tr>
                    </thead>
                    <tbody>
                      {walletTxs.map(tx => {
                        const isTopup = tx.tx_type === 'TOPUP' || tx.tx_type === 'PAYOS_TOPUP'
                        const isPositive = isTopup || tx.tx_type === 'REFUND'
                        return (
                          <tr key={tx.id}>
                            <td style={{ color: 'var(--c-muted)', fontSize: '0.82rem', whiteSpace: 'nowrap' }}>
                              {new Date(tx.created_at).toLocaleString('vi-VN')}
                            </td>
                            <td style={{ fontWeight: 600 }}>#{tx.wallet_id}</td>
                            <td>
                              <span className={`badge ${isTopup ? 'badge-success' : tx.tx_type === 'REFUND' ? 'badge-info' : 'badge-danger'}`}>
                                {tx.tx_type === 'PAYOS_TOPUP' ? 'Nạp ví payOS' : tx.tx_type}
                              </span>
                            </td>
                            <td>
                              <div style={{ fontWeight: 500 }}>{tx.description || 'Giao dịch ví'}</div>
                              {tx.reference_id && <small style={{ color: 'var(--c-muted)' }}>Tham chiếu: #{tx.reference_id}</small>}
                            </td>
                            <td className="right" style={{ fontWeight: 800, color: isPositive ? '#2E7D52' : '#C0392B' }}>
                              {isPositive ? `+${money(tx.amount)}` : `-${money(tx.amount)}`}
                            </td>
                            <td className="right" style={{ fontWeight: 600 }}>
                              {money(tx.balance_after)}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>
          </div>
        )}

        {/* TAB 5: ORDERS */}
        {tab === 'orders' && available.orders && (
          <section className="admin-card">
            <div className="admin-card-header">
              <div>
                <h3 className="admin-card-title">Quản lý Toàn bộ Đơn hàng Sàn ({orders.length})</h3>
                <div className="admin-card-sub">Giám sát trạng thái đơn hàng, phương thức thanh toán và tuyến giao</div>
              </div>
            </div>
            <div className="admin-card-body">
              <div className="admin-table-wrap" role="region" tabIndex={0} aria-label="Đơn hàng">
                <table className="admin-table">
                  <thead>
                    <tr>
                      <th>Mã Đơn</th>
                      <th>Khách hàng</th>
                      <th>Địa chỉ giao</th>
                      <th className="right">Tổng tiền</th>
                      <th className="center">Thanh toán</th>
                      <th className="center">Trạng thái</th>
                      <th>Ngày đặt</th>
                    </tr>
                  </thead>
                  <tbody>
                    {orders.map(o => (
                      <tr key={o.id}>
                        <td style={{ fontWeight: 700 }}>
                          <div>#{o.id}</div>
                          <small style={{ color: 'var(--c-muted)' }}>{o.order_code}</small>
                        </td>
                        <td style={{ fontWeight: 600 }}>{o.customer_name}</td>
                        <td style={{ maxWidth: 220 }}>
                          <div style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{o.shipping_address}</div>
                          <small style={{ color: 'var(--c-muted)' }}>{o.requested_delivery_date} ({o.requested_time_slot})</small>
                        </td>
                        <td className="right">
                          <b style={{ color: 'var(--c-admin)', fontSize: '0.95rem' }}>{money(o.total_amount)}</b>
                          <small style={{ display: 'block', color: 'var(--c-muted)' }}>Ship: {money(o.delivery_fee)}</small>
                        </td>
                        <td className="center">
                          <span className={`badge ${o.payment_status === 'PAID' ? 'badge-success' : o.payment_status === 'REFUNDED' ? 'badge-info' : 'badge-warning'}`}>
                            {o.payment_method} · {o.payment_status}
                          </span>
                          {o.payment_method === 'PAYOS' && o.payment_status !== 'PAID' && o.status !== 'CANCELLED' && (
                            <div style={{ marginTop: 6 }}>
                              <button
                                type="button"
                                className="admin-btn admin-btn-secondary"
                                style={{ padding: '4px 8px', fontSize: '0.72rem' }}
                                disabled={actionBusy}
                                onClick={async () => {
                                  setActionBusy(true); setError(''); setActionNotice('')
                                  try {
                                    const res = await api.adminReconcilePayos(o.id)
                                    setActionNotice(`Đã đối soát payOS đơn #${o.id}: ${res.status}`)
                                    await loadData()
                                  } catch (err) {
                                    setError(err.message || `Không thể đối soát payOS cho đơn #${o.id}`)
                                  } finally {
                                    setActionBusy(false)
                                  }
                                }}
                              >
                                Đối soát payOS
                              </button>
                            </div>
                          )}
                        </td>
                        <td className="center">
                          <span className={`badge ${o.status === 'DELIVERED' ? 'badge-success' : o.status === 'CANCELLED' ? 'badge-danger' : 'badge-purple'}`}>
                            {o.status}
                          </span>
                        </td>
                        <td style={{ color: 'var(--c-muted)', fontSize: '0.8rem', whiteSpace: 'nowrap' }}>
                          {new Date(o.created_at).toLocaleDateString('vi-VN')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        )}

        {/* TAB 6: USERS & SHOPS */}
        {tab === 'users' && available.users && available.shops && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
            <section className="admin-card">
              <div className="admin-card-header">
                <div>
                  <h3 className="admin-card-title">Danh sách Người dùng Hệ thống ({usersList.length})</h3>
                  <div className="admin-card-sub">Quản trị tài khoản phân quyền: Customer, Seller, Driver, Admin</div>
                </div>
              </div>
              <div className="admin-card-body">
                <div className="admin-table-wrap" role="region" tabIndex={0} aria-label="Người dùng">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>ID</th>
                        <th>Họ và tên</th>
                        <th>Email</th>
                        <th className="center">Vai trò</th>
                        <th className="center">Trạng thái</th>
                        <th>Ngày tạo</th>
                      </tr>
                    </thead>
                    <tbody>
                      {usersList.map(u => (
                        <tr key={u.id}>
                          <td style={{ fontWeight: 700 }}>#{u.id}</td>
                          <td style={{ fontWeight: 600 }}>{u.full_name}</td>
                          <td style={{ color: 'var(--c-muted)' }}>{maskEmail(u.email)}</td>
                          <td className="center">
                            <span className={`badge ${u.role === 'ADMIN' ? 'badge-danger' : u.role === 'SELLER' ? 'badge-warning' : u.role === 'DRIVER' ? 'badge-purple' : 'badge-success'}`}>
                              {u.role}
                            </span>
                          </td>
                          <td className="center">
                            <span className={`badge ${u.status === 'ACTIVE' ? 'badge-success' : 'badge-danger'}`}>
                              ● {u.status}
                            </span>
                          </td>
                          <td style={{ color: 'var(--c-muted)', fontSize: '0.8rem' }}>
                            {new Date(u.created_at).toLocaleDateString('vi-VN')}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>

            <section className="admin-card">
              <div className="admin-card-header">
                <div>
                  <h3 className="admin-card-title">Mạng lưới Cửa hàng Đối tác ({shopsList.length})</h3>
                  <div className="admin-card-sub">Theo dõi công suất giao hàng và cấu hình giao nhanh theo shop</div>
                </div>
              </div>
              <div className="admin-card-body">
                <div className="admin-table-wrap" role="region" tabIndex={0} aria-label="Cửa hàng">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>Mã Shop</th>
                        <th>Tên Cửa hàng</th>
                        <th>Chủ shop (Seller)</th>
                        <th>Khu vực</th>
                        <th className="center">Công suất giao</th>
                        <th className="center">Giao nhanh</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shopsList.map(s => (
                        <tr key={s.id}>
                          <td style={{ fontWeight: 700 }}>{s.code || `#${s.id}`}</td>
                          <td style={{ fontWeight: 600 }}>{s.name}</td>
                          <td style={{ color: 'var(--c-muted)' }}>{s.seller_name}</td>
                          <td style={{ color: 'var(--c-muted)' }}>{s.district}, {s.city}</td>
                          <td className="center" style={{ fontWeight: 700 }}>{s.hourly_delivery_capacity} đơn/giờ</td>
                          <td className="center">
                            <span className={`badge ${s.express_enabled ? 'badge-success' : 'badge-neutral'}`}>
                              {s.express_enabled ? '✓ Bật' : '✕ Tắt'}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>
          </div>
        )}

      </div>
    </main>
  )
}
