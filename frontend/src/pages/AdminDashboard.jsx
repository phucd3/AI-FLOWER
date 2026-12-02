import { formatDeliveryAddress } from '../utils/deliveryAddress'
import ReviewManagement from '../components/ReviewManagement'
import AdminOnboarding from '../components/onboarding/AdminOnboarding'
import AdminCatalogCategories from '../components/AdminCatalogCategories'
import AdminCODReviewPanel from '../components/AdminCODReviewPanel'
import AdminFailedAdvances from '../components/AdminFailedAdvances'
import { useLocation } from 'react-router-dom'
import AdminRoutingLocations from '../components/AdminRoutingLocations'
import { AdminSellerFinance } from './SellerFinance'
import { Users, Store, ShoppingCart, Wallet, Truck, Bike, CheckCircle2, Clock3, AlertCircle, Plus, RefreshCw, X, ShieldAlert, Award, FileText, FolderOpen, MapPin } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, COMMERCIAL_LIVE } from '../services/api'
import ContactFieldError, { contactError } from '../components/ContactFieldError'
import CommercialMIS from '../components/CommercialMIS'
import CRMWorkspace from '../components/CRMWorkspace'
import IncidentQueue, { useIncidentQueue } from '../components/IncidentQueue'
import DeliveryIncident from '../components/DeliveryIncident'
import { vietnamDateTime as dispatchTime } from '../utils/vietnamTime'
import AuthorizedDeliveryPhoto from '../components/AuthorizedDeliveryPhoto'
import DeliveryReceipt, { ReceiptQueue } from '../components/DeliveryReceipt'
import { deliveryPhotoPhaseLabel } from '../utils/deliveryPhotoPhase'
import '../premium-admin.css'
import { deliveryMethodLabel } from '../utils/deliveryMethod'
import { maskEmail, maskPhone } from '../utils/privacy'

const money = n => n == null ? 'Chưa có số liệu' : new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND', maximumFractionDigits: 2 }).format(Number(n))
const percent = (part, total) => total ? `${((part / total) * 100).toFixed(1)}%` : '0.0%'
const rate = (metrics, key, fallback) => metrics ? (metrics[key] == null ? 'Chưa có mẫu' : metrics[key].toLocaleString('vi-VN') + '%') : fallback
const DRIVER_STATUS_LABELS = { AVAILABLE: 'Sẵn sàng', BUSY: 'Đang giao', OFFLINE: 'Ngoại tuyến', SUSPENDED: 'Đã đình chỉ' }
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

function FailedReturnRefund({ job, onChange }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const preview = job.failed_return_refund
  if (!preview) return null
  if (result || preview.status === 'REFUNDED') return <p role="status">Đã hoàn {money(result?.amount ?? preview.amount)} về ví khách.</p>
  if (!preview.eligible) return <p>Chưa đủ điều kiện hoàn tiền cho khách.</p>
  if (preview.pending_approval) return <p>Đủ chứng từ trả hàng. Mở hồ sơ sự cố để yêu cầu và xác nhận hoàn tiền.</p>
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
  const { search } = useLocation()
  const incidentQueue = useIncidentQueue(COMMERCIAL_LIVE)
  const [incidentParcel, setIncidentParcel] = useState(null)
  useEffect(() => {
    const params = new URLSearchParams(search)
    const target = params.get('tab')
    if (['incidents', 'deliveries', 'sellerFinance', 'wallets', 'crm'].includes(target)) setTab(target)
    const parcel = Number(params.get('parcel'))
    if (parcel > 0 && target === 'incidents') setIncidentParcel(parcel)
  }, [search])
  const [codTarget, setCodTarget] = useState(null)
  const [workCounts, setWorkCounts] = useState(null)
  useEffect(() => {
    if (!COMMERCIAL_LIVE) return
    let active = true
    const loadCounts = async () => {
      try {
        const { cases, withdrawals, cod } = await api.adminFinanceWorkQueue()
        if (active) setWorkCounts({ finance: cases, withdrawals, cod })
      } catch { if (active) setWorkCounts(null) }
    }
    loadCounts()
    const timer = window.setInterval(() => { if (!document.hidden) loadCounts() }, 60000)
    return () => { active = false; window.clearInterval(timer) }
  }, [])
  const [dispatchTarget, setDispatchTarget] = useState(null)
  useEffect(() => {
    if (tab === 'deliveries' && dispatchTarget != null) {
      document.getElementById('dispatch-job-' + dispatchTarget)?.scrollIntoView({ block: 'start' })
    }
  }, [tab, dispatchTarget])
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
  const [assignError, setAssignError] = useState('')
  const [assignReason, setAssignReason] = useState('')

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
    if (contactError('name', newDriverName) || contactError('phone', newDriverPhone)) return
    if (newDriverPassword.length < 8 || new TextEncoder().encode(newDriverPassword).length > 72 || newDriverPassword.includes('\0')) {
      setError('Mật khẩu cần ít nhất 8 ký tự, tối đa 72 byte UTF-8 và không chứa ký tự NUL.')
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
          vehicle_number: newDriverPlate.trim() || null,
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
    if (!selectedDriverId || actionBusy) return
    setActionBusy(true)
    setAssignError('')
    setActionNotice('')
    try {
      const assigned = await api.adminAssignDriver(jobId, Number(selectedDriverId), dispatchTarget === jobId ? assignReason.trim() : undefined)
      setJobs(current => current.map(job => job.id === jobId ? { ...job, ...assigned } : job))
      setDrivers(current => current.map(driver => driver.id === Number(selectedDriverId) ? { ...driver, status: 'BUSY' } : driver))
      setActionNotice(`Đã phân công tài xế #${selectedDriverId} cho Chuyến #${jobId}`)
      setAssigningJobId(null)
      setSelectedDriverId('')
      // A successful assignment can replan other stops for the same driver.
      const updatedJobs = await api.adminDeliveryJobs().catch(() => null)
      if (updatedJobs) setJobs(updatedJobs)
    } catch (err) {
      setAssignError(err.message || 'Không thể phân công tài xế')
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
            <div className="admin-kpi-label">Tổng giá trị tiền hàng</div>
            <div className="admin-kpi-sub">
              {summary.monetary_metrics_unavailable_reason ? 'Chưa cấu hình tiền tệ' : 'Tiền hàng của các đơn thương mại, mọi trạng thái'}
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
              Hoàn thành: {rate(summary.delivery_metrics, "order_completion_pct", percent(summary.delivered_orders, summary.total_orders))}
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
            <div className="admin-kpi-sub">Đang thực hiện {jobs.filter(j => !['DELIVERED', 'CANCELLED', 'FAILED', 'EXPIRED'].includes(j.status)).length} chuyến</div>
          </div>}
        </div>
      )}

      <div className={COMMERCIAL_LIVE ? "workDashboard" : undefined}>
      {/* Tab Navigation */}
      <nav className="admin-tabs" aria-label="Điều hướng quản trị">
        {[
          { key: 'overview', label: 'Tổng quan & AI Copilot', icon: <Store size={15} />, count: null },
          ...(COMMERCIAL_LIVE ? [{ key: 'incidents', label: 'Yêu cầu đơn hàng', icon: <ShieldAlert size={15}/>,
            count: (incidentQueue.rows?.filter(row => row.pending).length || 0) + (workCounts?.finance || 0) + (workCounts?.withdrawals || 0) + (workCounts?.cod || 0) }] : []),
          { key: 'deliveries', label: 'Vận đơn & Tuyến giao', icon: <Truck size={15} />, count: available.jobs ? jobs.length : null },
          { key: 'drivers', label: 'Đội ngũ Tài xế', icon: <Bike size={15} />, count: available.drivers ? drivers.length : null },
          { key: 'wallets', label: 'Ví & Dòng tiền', icon: <Wallet size={15} />, count: COMMERCIAL_LIVE ? workCounts?.withdrawals : available.wallets ? wallets.length : null },
          { key: 'sellerFinance', label: 'Đối soát nhà bán', icon: <FileText size={15} />, count: workCounts?.finance },
          ...(COMMERCIAL_LIVE ? [{ key:'crm', label:'Khách hàng & CRM', icon:<Users size={15}/>, count:null }] : []),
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

      <div className="workDashboardMain">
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
        {tab === 'incidents' && <section className="financeBox">
          <h3>Trung tâm công việc</h3>
          <div className="financeMetrics">
            <button type="button" className="secondary" onClick={() => setTab('sellerFinance')}>Hồ sơ tài chính · {workCounts?.finance ?? '—'}</button>
            <button type="button" className="secondary" onClick={() => setTab('sellerFinance')}>Lệnh rút cần xử lý · {workCounts?.withdrawals ?? '—'}</button>
            <button type="button" className="secondary" onClick={() => setTab('deliveries')}>Đối soát COD · {workCounts?.cod ?? '—'}</button>
          </div>
        </section>}
        {tab === 'incidents' && <IncidentQueue queue={incidentQueue} admin onDispatch={(jobId, assign) => {
          setDispatchTarget(jobId)
          if (assign) { setSelectedDriverId(''); setAssignError(''); setAssignReason(''); setAssigningJobId(jobId) }
          setTab('deliveries')
        }}/>}
        {COMMERCIAL_LIVE && <div hidden={tab !== 'overview'}><CommercialMIS onIncident={setIncidentParcel} onCOD={id => { setCodTarget(id); setTab('deliveries') }}/></div>}

        {tab === 'onboarding' && <AdminOnboarding />}
        {tab === 'catalogCategories' && <AdminCatalogCategories />}
        {tab === 'reviews' && <ReviewManagement admin />}
        {tab === 'crm' && COMMERCIAL_LIVE && <CRMWorkspace role="ADMIN" />}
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
                    <strong style={{ color: '#2E7D52' }}>{rate(summary.delivery_metrics, 'delivery_success_pct', percent(summary.delivered_orders, summary.total_orders))}</strong>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', paddingBottom: 10, borderBottom: '1px solid var(--c-border)' }}>
                    <span style={{ color: 'var(--c-muted)', fontSize: '0.88rem' }}>Tỷ lệ đơn hủy</span>
                    <strong style={{ color: '#C0392B' }}>{percent(summary.cancelled_orders, summary.total_orders)}</strong>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', paddingBottom: 10, borderBottom: '1px solid var(--c-border)' }}>
                    <span style={{ color: 'var(--c-muted)', fontSize: '0.88rem' }}>Tiền hàng bình quân mỗi đơn (AOV)</span>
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

        {incidentParcel != null && <DeliveryIncident key={incidentParcel} parcelId={incidentParcel} admin onChange={() => { loadData(); incidentQueue.load() }}
          onClose={() => setIncidentParcel(null)} onDispatch={(jobId, assign) => {
            setIncidentParcel(null)
            setDispatchTarget(jobId)
            if (assign) { setSelectedDriverId(''); setAssignError(''); setAssignReason(''); setAssigningJobId(jobId) }
            setTab('deliveries')
          }}/>}
        {/* TAB 2: DELIVERIES */}
        {tab === 'deliveries' && <><AdminCODReviewPanel focusReport={codTarget}/>{COMMERCIAL_LIVE && <AdminFailedAdvances />}</>}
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
                    <div key={job.id} id={`dispatch-job-${job.id}`} aria-label={`Cuốc giao ${job.id}`} role="group" className="dispatchJob">
                      <div className="dispatchJobHeader">
                        <div className="admin-job-meta">
                          <strong>Cuốc #{job.id}</strong>
                          {COMMERCIAL_LIVE && job.seller_order_id && <button className="incidentLink" type="button" onClick={() => setIncidentParcel(job.seller_order_id)}>{job.order_code || 'Mở kiện'}</button>}
                          <span className={`badge ${job.status === 'DELIVERED' ? 'badge-success' : job.status === 'CANCELLED' ? 'badge-danger' : 'badge-info'}`}>
                            {job.delivery?.status === 'ROUTING_REVIEW' ? 'Cần xác minh lại điểm giao nhận' : JOB_STATUS_LABELS[job.status] || job.status}
                          </span>
                          <span className="badge badge-neutral">{deliveryMethodLabel(job.delivery?.type)}</span>
                          {job.delivery?.provider === 'GRABEXPRESS' && <small>GrabExpress (lịch sử) · {job.delivery.status}</small>}
                        </div>
                        <div className="dispatchFee"><small>Cước giao</small><strong>{money(job.delivery?.fee)}</strong></div>
                      </div>

                      <div className="dispatchDetails">
                        <div className="dispatchDestination">
                          <MapPin size={17} />
                          <div><small>Điểm giao</small>
                            <strong>{formatDeliveryAddress(job.delivery?.address, job.delivery?.district, job.delivery?.city) || 'Chưa có địa chỉ'}</strong>
                            <span>{job.delivery?.recipient_name} {job.delivery?.recipient_phone && `· ${job.delivery.recipient_phone}`}</span>
                          </div>
                        </div>
                        <div><small>Khung giao</small><strong>{job.delivery?.slot || '—'}</strong><span>{job.delivery?.date || 'Chưa có ngày'}</span></div>
                        <div><small>Quãng đường</small>
                          <strong>{job.delivery?.distance_km != null ? `${Number(job.delivery.distance_km).toFixed(2)} km` : '—'}</strong>
                          {job.delivery?.eta_min != null && <span>Dự kiến {job.delivery.eta_min === job.delivery.eta_max ? job.delivery.eta_min : `${job.delivery.eta_min}–${job.delivery.eta_max}`} phút</span>}
                        </div>
                      </div>
                      {job.delivery?.type === 'STANDARD' && <div className="dispatchSla">
                        {job.delivery.route_eta_minutes != null ? <span>ETA toàn tuyến {job.delivery.route_eta_minutes} phút</span> : <span>Chưa có ETA toàn tuyến</span>}
                        {job.delivery.sla_deadline_at && <span>Hạn giao {dispatchTime(job.delivery.sla_deadline_at)}</span>}
                        {job.delivery.sla_breached && <strong>Đã quá hạn giao</strong>}
                      </div>}
                      <div className="dispatchDriver"><Bike size={16}/>
                        {job.driver_id ? <strong>{job.driver?.full_name || `Tài xế #${job.driver_id}`}</strong>
                          : <span>Chưa phân công tài xế</span>}
                      </div>

                      <FailedReturnRefund job={job} onChange={loadData} />
                      {['ARRIVED_AT_CUSTOMER', 'DELIVERED'].includes(job.status) && <DeliveryReceipt role="ADMIN" id={job.id} />}
                      {job.delivery?.provider !== 'GRABEXPRESS' && job.delivery?.status !== 'ROUTING_REVIEW' &&
                        ['CREATED', 'SEARCHING_DRIVER'].includes(job.status) && (
                        <div className="dispatchActions">
                          {assigningJobId === job.id ? (
                            <form className="dispatchAssign" onSubmit={event => { event.preventDefault(); handleAssignDriver(job.id) }}>
                              <label>Tài xế điều phối
                                <select autoFocus aria-label={`Tài xế cho cuốc ${job.id}`} value={selectedDriverId}
                                  onChange={event => { setSelectedDriverId(event.target.value); setAssignError('') }} disabled={actionBusy}>
                                  <option value="">Chọn tài xế</option>
                                  {drivers.map(driver => <option key={driver.id} value={driver.id}
                                    disabled={!['AVAILABLE', 'BUSY'].includes(driver.status)}>
                                    {driver.full_name} · {maskPhone(driver.phone)} · {DRIVER_STATUS_LABELS[driver.status] || driver.status}
                                  </option>)}
                                </select>
                              </label>
                              {dispatchTarget === job.id && <label>Lý do điều phối
                                <textarea value={assignReason} onChange={event => setAssignReason(event.target.value)} minLength={5} maxLength={300} required/>
                              </label>}
                              <div className="dispatchButtons">
                                <button type="button" className="secondary" disabled={actionBusy} onClick={() => setAssigningJobId(null)}>Hủy</button>
                                <button type="submit" className="primary" disabled={!selectedDriverId || actionBusy || (dispatchTarget === job.id && assignReason.trim().length < 5)}>
                                  <CheckCircle2 size={16}/>{actionBusy ? 'Đang phân công…' : 'Xác nhận phân công'}
                                </button>
                              </div>
                              {!drivers.some(driver => ['AVAILABLE', 'BUSY'].includes(driver.status)) &&
                                <p className="dispatchHint">Chưa có tài xế đang online.</p>}
                              {assignError && <p className="formError" role="alert">{assignError}</p>}
                            </form>
                          ) : (
                            <button type="button" className="secondary" disabled={actionBusy} onClick={() => {
                              setAssigningJobId(job.id)
                              setSelectedDriverId('')
                              setAssignError('')
                            }}><Bike size={16} /> Phân công tài xế</button>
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
                      <ContactFieldError value={newDriverName}/>
                    </div>
                    <div>
                      <label style={{ display: 'block', fontSize: '0.8rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 4 }}>Số điện thoại *</label>
                      <input type="tel" value={newDriverPhone} onChange={e => setNewDriverPhone(e.target.value)} required placeholder="0901234567" style={{ width: '100%', padding: '8px 12px', borderRadius: 8, border: '1px solid var(--c-border)', boxSizing: 'border-box' }} />
                      <ContactFieldError kind="phone" value={newDriverPhone}/>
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
                          <div style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{formatDeliveryAddress(o.shipping_address, o.shipping_district, o.shipping_city)}</div>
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
      </div>
      </div>
    </main>
  )
}
