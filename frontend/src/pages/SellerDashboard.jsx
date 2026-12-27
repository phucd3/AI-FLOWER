import ExternalShipment from '../components/ExternalShipment'
import { useWorkspaceSearchParams } from '../hooks/useWorkspaceSearchParams'
import VoucherWorkspace from '../components/VoucherWorkspace'
import {
  AlertTriangle, ArrowRight, BarChart3, Boxes, CalendarClock, CheckCircle2, ChevronRight,
  Clock3, Eye, EyeOff, ImagePlus, Info, Loader2, LockKeyhole, MapPin, MessageCircle, Package, Pencil, Pin, Plus,
  RefreshCw, Save, Search, ShieldCheck, ShoppingBag, Sparkles, Star, Store, TrendingUp, Truck, Users, Wallet, X,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, COMMERCIAL_LIVE } from '../services/api'
import { SellerDeliveryClosures, SellerFinance, SellerPackingProfiles } from './SellerFinance'
import { useStore } from '../context/StoreContext'
import '../premium-seller.css'
import AddressField from '../components/AddressField'
import { deliveryAddressDraft, deliveryAddressForStorage, formatDeliveryAddress, hasLocationPin } from '../utils/deliveryAddress'
import CommercialLocationPicker from '../components/CommercialLocationPicker'
import { SocialConnections } from '../components/SocialAuth'
import { cities, cityCenters, geocodeAddress, loadVietnamLocations, vietnamCenter } from '../data/locations'
import { maskEmail, maskPhone } from '../utils/privacy'
import AuthorizedDeliveryPhoto from '../components/AuthorizedDeliveryPhoto'
import InventoryCosting from '../components/InventoryCosting'
import SellerAvailabilityCalendar from '../components/SellerAvailabilityCalendar'
import SellerExternalTariffs from '../components/SellerExternalTariffs'
import CRMWorkspace from '../components/CRMWorkspace'
import IncidentQueue, { useIncidentQueue } from '../components/IncidentQueue'
import DispatchCutoffNotice from '../components/DispatchCutoffNotice'
import DeliveryIncident from '../components/DeliveryIncident'
import { status as deliveryStatus } from '../components/FinanceMISParts'
import { changedPasswordError, confirmationError, PASSWORD_POLICY_HINT } from '../utils/passwordPolicy'
import { productPrice } from '../utils/storefrontProduct'
import { WorkspaceNav, WorkspaceHeading, WorkspaceMetric, PriorityWork, OrderTimeline, OrderFilter } from '../components/RoleWorkspace'
import { SELLER_WORKSPACES, workspaceGroups, workspaceParams, filterOrderRows, sellerFinanceSnapshot, overdueLabel, recordActionAvailable } from '../utils/roleWorkspace'
import { businessNumber, hasHiddenCatalogText, validCatalogPrice, validInventory } from '../utils/businessInput'
import { businessDate } from '../utils/checkoutSchedule'
import { vietnamDateTime } from '../utils/vietnamTime'
import { isSellerOrderActive, isSellerOrderOverdue, summarizeSellerOrders } from '../utils/sellerOrderSummary'

const money = n => `${Number(n || 0).toLocaleString('vi-VN')}đ`
const compactMoney = n => {
  const v = Number(n || 0)
  if (v >= 1e9) return `${(v / 1e9).toFixed(1)} tỷ`
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)} tr`
  if (v >= 1e3) return `${Math.round(v / 1e3)}k`
  return String(v)
}
import { absoluteMedia } from '../services/media'
import AdvanceReturn from '../components/AdvanceReturn'
const emptyVariant = () => ({
  name: COMMERCIAL_LIVE ? '' : '20 bông', price: COMMERCIAL_LIVE ? '' : '450000', sku: '',
  stock_quantity: COMMERCIAL_LIVE ? '' : 20, availability_type: 'IN_STOCK', shipping_method:'INTERNAL',
  minimum_preorder_days: 0, preparation_time_days: 0, daily_capacity: COMMERCIAL_LIVE ? null : 20,
})
const emptyBatch = () => ({ batch_code: '', sale_date:'', expires_at: '', quantity: COMMERCIAL_LIVE ? '' : '20' })
const sellableStock = variant => Math.max(0, Number(variant.sellable_stock_quantity ?? variant.stock_quantity ?? 0))
const emptyOption = () => ({ name: 'Thiệp', price: '20000' })
const statusLabels = { CONFIRMED: 'Đã xác nhận', PREPARING: 'Đang chuẩn bị', READY: 'Đã chuẩn bị xong', READY_FOR_PICKUP: 'Chờ lấy hàng', DELIVERING: 'Đang giao', DELIVERED: 'Đã giao thành công', CANCELLED: 'Đã hủy', FAILED: 'Giao thất bại', EXPIRED: 'Hết hạn', RETURN_PENDING: 'Chờ trả hàng', RETURNED: 'Đã trả hàng' }
const statusTone = status => {
  if (status === 'DELIVERED') return 'isSuccess'
  if (status === 'CANCELLED') return 'isCancelled'
  if (['PREPARING', 'READY', 'READY_FOR_PICKUP'].includes(status)) return 'isWorking'
  if (['DELIVERING', 'WAITING_FOR_DRIVER', 'DRIVER_ASSIGNED', 'PICKED_UP'].includes(status)) return 'isShipping'
  return 'isPending'
}
const SEVERITY = {
  critical: { label: 'Khẩn cấp', icon: <AlertTriangle size={15} />, tone: 'isCritical' },
  warning: { label: 'Cần chú ý', icon: <Clock3 size={15} />, tone: 'isWarning' },
  opportunity: { label: 'Cơ hội', icon: <TrendingUp size={15} />, tone: 'isOpportunity' },
  info: { label: 'Thông tin', icon: <Info size={15} />, tone: 'isInfo' },
  good: { label: 'Ổn định', icon: <CheckCircle2 size={15} />, tone: 'isGood' },
}
const SELLER_GROUPS = workspaceGroups(SELLER_WORKSPACES, COMMERCIAL_LIVE)
const TABS = SELLER_GROUPS.flatMap(group => group.items)
const saleStatusLabel = { ACTIVE: 'Đang bán', INACTIVE: 'Đang ẩn', FUTURE: 'Đặt theo lịch', OUT_OF_STOCK: 'Hết hàng' }

function SectionHeading({ eyebrow, title, text, icon, actions }) {
  return <div className="sectionTitle">
    <div>
      {eyebrow && <span className="eyebrow">{eyebrow}</span>}
      <h2>{title}</h2>
      {text && <p>{text}</p>}
    </div>
    {actions || (icon && <span className="sectionTitleIcon" aria-hidden="true">{icon}</span>)}
  </div>
}

function StatCard({ icon, label, value, hint, tone = 'default' }) {
  return <div className={`sellerStat ${tone}`}>
    <span className="sellerStatIcon" aria-hidden="true">{icon}</span>
    <div>
      <span className="sellerStatLabel">{label}</span>
      <b>{value}</b>
      {hint && <small>{hint}</small>}
    </div>
  </div>
}

function EmptyState({ icon, title, text, action }) {
  return <div className="sellerEmpty">
    <span className="sellerEmptyIcon">{icon}</span>
    <b>{title}</b>
    <span>{text}</span>
    {action}
  </div>
}

function SellerSettings({ user }) {
  const [passwords, setPasswords] = useState({ current_password: '', new_password: '', confirm: '' })
  const [saving, setSaving] = useState(false)
  const [showPassword, setShowPassword] = useState(false)
  const saveLock = useRef(false)
  const passwordError = changedPasswordError(passwords.current_password, passwords.new_password, COMMERCIAL_LIVE)
  const confirmError = confirmationError(passwords.new_password, passwords.confirm)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const submitPassword = async event => {
    event.preventDefault()
    if (saveLock.current) return
    setMessage(''); setError('')
    if (passwordError || confirmError) {
      setError(passwordError || confirmError)
      return
    }
    saveLock.current = true
    setSaving(true)
    try {
      await api.changePassword({ current_password: passwords.current_password, new_password: passwords.new_password, confirm_password: passwords.confirm })
      setPasswords({ current_password: '', new_password: '', confirm: '' })
      setShowPassword(false)
      setMessage('Đã đổi mật khẩu. Hãy dùng mật khẩu mới ở lần đăng nhập tiếp theo.')
    } catch (err) {
      setError(err.message)
    } finally {
      saveLock.current = false
      setSaving(false)
    }
  }

  return <section className="sellerSettingsGrid">
    <div className="dataCard sellerSettingsCard">
      <SectionHeading eyebrow="TÀI KHOẢN SELLER" title="Bảo mật tài khoản" text="Quản lý thông tin đăng nhập và tăng an toàn cho shop." icon={<ShieldCheck size={22} />} />
      <div className="sellerIdentity">
        <span className="sellerIdentityIcon"><Store size={18} /></span>
        <div><b>{user?.full_name || 'Tài khoản seller'}</b><small>{user?.email ? maskEmail(user.email) : 'Chưa có email'}</small></div>
      </div>
      <form className="sellerSecurityForm" onSubmit={submitPassword}>
        <h3><LockKeyhole size={16} /> Đổi mật khẩu</h3>
        {error && <div className="formError" role="alert">{error}</div>}
        {message && <div className="formSuccess"><CheckCircle2 size={14} /> {message}</div>}
        <label>Mật khẩu hiện tại<input type={showPassword ? "text" : "password"} disabled={saving} autoComplete="current-password" minLength="6" required value={passwords.current_password} onChange={e => setPasswords({ ...passwords, current_password: e.target.value })} /></label>
        <label>Mật khẩu mới{COMMERCIAL_LIVE && <small>{PASSWORD_POLICY_HINT}</small>}<input type={showPassword ? "text" : "password"} disabled={saving} autoComplete="new-password" minLength="6" required value={passwords.new_password} onChange={e => setPasswords({ ...passwords, new_password: e.target.value })} /></label>
        <label>Nhập lại mật khẩu mới<input type={showPassword ? "text" : "password"} disabled={saving} autoComplete="new-password" minLength="6" required value={passwords.confirm} onChange={e => setPasswords({ ...passwords, confirm: e.target.value })} /></label>
        <button type="button" className="secondary" onClick={() => setShowPassword(value => !value)}>{showPassword ? "Ẩn mật khẩu" : "Hiện mật khẩu"}</button>
        <button className="primary" disabled={saving}>{saving ? <Loader2 size={15} className="addressInputSpin" /> : <LockKeyhole size={15} />}{saving ? 'Đang cập nhật...' : 'Cập nhật mật khẩu'}</button>
      </form>
    </div>
    <div className="dataCard sellerSettingsCard">
      <SectionHeading eyebrow="THÔNG TIN LIÊN HỆ" title="Email & số điện thoại" text="Chuẩn bị giao diện cho quy trình xác minh OTP trước khi thay đổi thông tin." />
      <div className="contactSettingRow"><div><b>Email đăng nhập</b><small>{user?.email ? maskEmail(user.email) : 'Chưa có email'}</small></div><span className="settingsStatus">Đang dùng</span></div>
      <div className="contactSettingRow"><div><b>Số điện thoại</b><small>Chưa cập nhật</small></div><button type="button" className="secondary smallBtn" disabled title="Chưa bật OTP">Thêm số điện thoại</button></div>
      <div className="settingsNotice"><Info size={16} /><span>Thay đổi email hoặc số điện thoại sẽ chỉ được bật sau khi có kênh OTP được phê duyệt. Hiện tại chưa gửi SMS và chưa thay đổi dữ liệu liên hệ.</span></div>
    </div>
    <SocialConnections />
  </section>
}

function ConfirmDialog({ open, title, message, confirmLabel, confirming = false, onConfirm, onCancel }) {
  const dialogRef = useRef(null)
  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open && !dialog.open) dialog.showModal()
    else if (!open && dialog.open) dialog.close()
  }, [open])

  return <dialog
    ref={dialogRef}
    className="sellerConfirmDialog"
    role="alertdialog"
    aria-modal="true"
    aria-labelledby="seller-confirm-title"
    aria-describedby="seller-confirm-message"
    onCancel={event => { event.preventDefault(); if (!confirming) onCancel() }}
  >
    <div className="sellerConfirmContent">
      <h2 id="seller-confirm-title">{title}</h2>
      <p id="seller-confirm-message">{message}</p>
    </div>
    <div className="sellerConfirmActions">
      <button type="button" className="secondary" onClick={onCancel} disabled={confirming} autoFocus>Giữ lại</button>
      <button type="button" className="dangerButton" onClick={onConfirm} disabled={confirming}>
        {confirming ? <><Loader2 size={15} className="addressInputSpin" /> Đang ẩn...</> : confirmLabel}
      </button>
    </div>
  </dialog>
}


const shopVerificationMessages = {
  ADMIN: 'Địa chỉ đã được Admin xác minh.',
  OWNER_CONFIRMED: 'Vị trí đã được chủ cửa hàng xác nhận.',
  VIETMAP_PLACE_V4: 'Địa chỉ được VIETMAP xác minh tự động.',
  VIETMAP_REVERSE_V4: 'Địa chỉ được VIETMAP xác minh tự động.',
}

function shopLocationSaveMessage(shop) {
  if (shop.routing_verified) {
    return shopVerificationMessages[shop.routing_verification_source] || 'Địa chỉ đã được xác minh.'
  }
  if (!shop.address?.trim() || !hasLocationPin(shop.latitude, shop.longitude)) {
    return 'Địa chỉ chưa đủ thông tin vị trí để xác minh.'
  }
  return 'Địa chỉ chưa được xác minh.'
}

const pickupTime = new Intl.DateTimeFormat('vi-VN', {
  dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Ho_Chi_Minh',
})

function PickupConfirmation({ address, latitude, longitude, busy, onCancel, onConfirm }) {
  const dialog = useRef(null)
  const [accepted, setAccepted] = useState(false)
  useEffect(() => {
    const element = dialog.current
    const previous = document.activeElement
    element.showModal()
    return () => {
      if (element.open) element.close()
      if (previous instanceof HTMLElement) previous.focus()
    }
  }, [])
  return <dialog ref={dialog} className="sellerConfirmDialog" aria-labelledby="pickup-confirm-title"
    onCancel={event => { event.preventDefault(); if (!busy) onCancel() }}>
    <div className="sellerConfirmContent">
      <h2 id="pickup-confirm-title">Xác nhận địa chỉ cửa hàng</h2>
      <p><strong>{address}</strong></p>
      <p>Vĩ độ {latitude} · Kinh độ {longitude}</p>
      <p>Sau khi xác nhận, địa chỉ này sẽ được sử dụng làm điểm lấy hàng chính thức của cửa hàng. Bạn không thể thay đổi địa chỉ trong vòng 7 ngày kể từ thời điểm xác nhận.</p>
      <label className="check-card">
        <input type="checkbox" checked={accepted} onChange={event => setAccepted(event.target.checked)} disabled={busy}/>
        <span>Tôi xác nhận địa chỉ trên là chính xác và đồng ý với quy định 7 ngày.</span>
      </label>
    </div>
    <div className="sellerConfirmActions">
      <button type="button" className="secondary" onClick={onCancel} disabled={busy} autoFocus>Kiểm tra lại địa chỉ</button>
      <button type="button" className="primary" onClick={onConfirm} disabled={!accepted || busy}>Xác nhận và lưu địa chỉ</button>
    </div>
  </dialog>
}

function ShopForm({ shop, onSaved }) {
  const { storefrontMode,storefrontModeStatus }=useStore()
  const creating = !shop
  const [form, setForm] = useState(() => shop && COMMERCIAL_LIVE ? deliveryAddressDraft(shop) : shop || {})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  const [savedMessage, setSavedMessage] = useState('')
  const [mapCoords, setMapCoords] = useState(null)
  const [locations, setLocations] = useState({})
  const [locating, setLocating] = useState(false)
  const [pickupLookupPending, setPickupLookupPending] = useState(false)
  const [pickupEditing, setPickupEditing] = useState(!shop?.routing_verified)
  const [confirmPickup, setConfirmPickup] = useState(false)
  const [clockTick, setClockTick] = useState(Date.now())
  const [clockOffset, setClockOffset] = useState(0)
  const pickupEnabled = COMMERCIAL_LIVE && Boolean(shop?.pickup_confirmation_enabled || storefrontMode?.operations?.seller_pickup_confirmation)
  const lockedUntil = Date.parse(shop?.pickup_locked_until || '')
  const lockRemaining = Number.isFinite(lockedUntil) ? Math.max(0, lockedUntil - (clockTick + clockOffset)) : 0
  const pickupDisabled = pickupEnabled && (!pickupEditing || lockRemaining > 0)
  const pickupReviewRequired = pickupEnabled && pickupEditing && lockRemaining === 0

  useEffect(() => {
    setPickupEditing(!shop?.routing_verified)
    setClockTick(Date.now())
    const server = Date.parse(shop?.pickup_server_time || '')
    setClockOffset(Number.isFinite(server) ? server - Date.now() : 0)
  }, [shop])
  useEffect(() => {
    if (!pickupEnabled) return undefined
    const timer = window.setInterval(() => setClockTick(Date.now()), 30000)
    return () => window.clearInterval(timer)
  }, [pickupEnabled])

  useEffect(() => { setForm(shop && COMMERCIAL_LIVE ? deliveryAddressDraft(shop) : shop || {}) }, [shop])
  useEffect(() => { loadVietnamLocations().then(setLocations) }, [])

  /* Live map pin: geocode whenever the address pieces change (debounced + abortable). */
  useEffect(() => {
    if (COMMERCIAL_LIVE) return undefined
    if (!form.city) { setMapCoords(null); return undefined }
    const controller = new AbortController()
    setLocating(true)
    const timer = window.setTimeout(async () => {
      try {
        const coords = await geocodeAddress({ address: form.address, district: form.district, city: form.city }, { signal: controller.signal, localOnly: false })
        if (!controller.signal.aborted) setMapCoords(coords)
      } catch (err) {
        if (err?.name !== 'AbortError') setMapCoords(null)
      } finally {
        if (!controller.signal.aborted) setLocating(false)
      }
    }, 800)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [form.address, form.district, form.city])

  const setField = (key, value) => {
    setSaved(false)
    if (COMMERCIAL_LIVE && ['address', 'ward'].includes(key)) {
      setForm(current => ({ ...current, [key]: value, location_verification_confirmed: false }))
      return
    }
    if (['address', 'city', 'district'].includes(key)) setMapCoords(null)
    setForm(current => ['address', 'city', 'district'].includes(key)
      ? { ...current, [key]: value, latitude: '', longitude: '', location_verification_token: '', location_verification_confirmed: false }
      : { ...current, [key]: value })
  }

  const onPickAddress = resolved => {
    setSaved(false)
    setForm(current => {
      const next = { ...current, address: resolved.address || current.address, latitude: '', longitude: '' }
      if (resolved.city && cities.includes(resolved.city)) next.city = resolved.city
      const districtOptions = locations[next.city] || []
      if (resolved.district && districtOptions.includes(resolved.district)) next.district = resolved.district
      if (resolved.coords?.precision === 'address' && resolved.coords.source !== 'SIMULATED') {
        next.latitude = resolved.coords.lat
        next.longitude = resolved.coords.lon
      }
      return next
    })
    if (resolved.coords) setMapCoords(resolved.coords)
  }

  const save = async event => {
    event.preventDefault()
    if (pickupLookupPending) return
    if (pickupReviewRequired) {
      if (!hasLocationPin(form.latitude, form.longitude) || !form.city?.trim() || !form.address?.trim()) {
        setError('Nhập địa chỉ và kiểm tra vị trí trên bản đồ trước khi xác nhận.')
        return
      }
      setError('')
      setConfirmPickup(true)
      return
    }
    await saveShop(false)
  }

  const saveShop = async pickupConfirmed => {
    if (pickupLookupPending) return
    if (!pickupEnabled && form.location_verification_token && !form.location_verification_confirmed) {
      setError('Hãy xác nhận ghim trên bản đồ khớp với địa chỉ cửa hàng trước khi lưu.')
      return
    }
    setSaving(true); setError(''); setSaved(false)
    try {
      const payload = {
        name: form.name, address: COMMERCIAL_LIVE ? deliveryAddressForStorage(form) : form.address, city: form.city, district: form.district,
        description: form.description, service_area: form.service_area,
        opening_time: form.opening_time, closing_time: form.closing_time,
        latitude: form.latitude === '' || form.latitude == null ? (mapCoords?.precision === "address" && mapCoords.source !== "SIMULATED" ? mapCoords.lat : null) : Number(form.latitude),
        longitude: form.longitude === '' || form.longitude == null ? (mapCoords?.precision === "address" && mapCoords.source !== "SIMULATED" ? mapCoords.lon : null) : Number(form.longitude),
        ...(form.location_verification_token ? { location_verification_token: form.location_verification_token } : {}),
        location_verification_confirmed: Boolean(form.location_verification_confirmed),
        delivery_radius_km: form.delivery_radius_km === '' || form.delivery_radius_km == null ? null : Number(form.delivery_radius_km),
        hourly_delivery_capacity: Number(form.hourly_delivery_capacity || 5),
        express_enabled: form.express_enabled ?? true,
        express_radius_km: form.express_radius_km === '' || form.express_radius_km == null ? null : Number(form.express_radius_km),
        express_capacity: Number(form.express_capacity || 5),
        scheduled_enabled: Boolean(form.scheduled_enabled ?? true),
      }
      if (pickupEnabled) {
        delete payload.location_verification_token
        delete payload.location_verification_confirmed
        if (pickupConfirmed) payload.pickup_address_confirmed = true
        else for (const key of ['address', 'city', 'district', 'latitude', 'longitude']) delete payload[key]
      }
      const savedShop = await api.updateSellerShop(payload)
      setConfirmPickup(false)
      onSaved(savedShop)
      setSaved(true)
      setSavedMessage(shopLocationSaveMessage(savedShop))
    } catch (err) {
      setError({
        ADDRESS_CHANGE_LOCKED: 'Địa chỉ vẫn trong thời hạn khóa 7 ngày.',
        PICKUP_LEGACY_DELIVERY_OPEN: 'Còn đơn giao đang xử lý với địa chỉ cũ. Hoàn tất giao nhận trước khi đổi địa chỉ.',
        PICKUP_ADDRESS_CONFIRMATION_REQUIRED: 'Hãy xác nhận địa chỉ lấy hàng trước khi lưu.',
        PICKUP_ADDRESS_OR_PIN_INVALID: 'Kiểm tra lại địa chỉ và tọa độ đã chọn.',
      }[err.message] || err.message)
      setConfirmPickup(false)
    } finally {
      setSaving(false)
    }
  }

  const [lat, lon] = mapCoords ? [mapCoords.lat, mapCoords.lon] : (cityCenters[form.city] || vietnamCenter)
  return <form className="dataCard sellerForm" onSubmit={save}>
    <SectionHeading eyebrow="THÔNG TIN SHOP" title={creating ? 'Khởi tạo cửa hàng' : 'Hồ sơ cửa hàng'} text="Thông tin này dùng để tìm shop và kiểm tra khả năng giao hàng. Phí giao do hệ thống cấu hình." icon={<Store size={22} />} />
    {error && <div className="formError">{error}</div>}
    {saved && <div className="formSuccess"><CheckCircle2 size={14} /> Đã lưu thông tin shop. {COMMERCIAL_LIVE && savedMessage}</div>}
    {pickupEnabled && shop?.routing_verified && <div className="deliveryCompact">
      <div><b>Địa chỉ lấy hàng đã xác nhận</b><small>{formatDeliveryAddress(shop.address, shop.district, shop.city)}</small>
        {shop.pickup_confirmed_at && <small>Ngày xác nhận {pickupTime.format(new Date(shop.pickup_confirmed_at))}</small>}
        {lockRemaining > 0 && <small>Được đổi từ {pickupTime.format(new Date(lockedUntil))}. Còn {Math.ceil(lockRemaining / 3600000)} giờ.</small>}
      </div>
      <button type="button" className="secondary" onClick={() => setPickupEditing(true)} disabled={saving || pickupEditing || lockRemaining > 0}>
        Thay đổi địa chỉ
      </button>
    </div>}
    <div className="formGrid">
      <label>Tên shop<input minLength={2} maxLength={150} value={form.name || ''} onChange={e => setField('name', e.target.value)} required /></label>
      <label>Tỉnh / thành phố<select disabled={pickupDisabled} value={form.city || ''} onChange={e => { setField('city', e.target.value); setField('district', '') }}><option value="">Chọn tỉnh / thành phố</option>{(COMMERCIAL_LIVE && form.city && !cities.includes(form.city) ? [...cities, form.city] : cities).map(city => <option key={city}>{city}</option>)}</select></label>
      {COMMERCIAL_LIVE ? <label>Quận / huyện<input disabled={pickupDisabled} value={form.district || ''} maxLength={100} onChange={e => setField('district', e.target.value)}/></label>
        : <label>Quận / huyện / thành phố<select value={form.district || ''} disabled={!form.city} onChange={e => setField('district', e.target.value)}><option value="">Chọn quận / huyện</option>{(locations[form.city] || []).map(district => <option key={district}>{district}</option>)}</select></label>}
      {COMMERCIAL_LIVE ? <div className="full">
        <CommercialLocationPicker confirmOnSave={pickupEnabled} ownerConfirmationAllowed={storefrontModeStatus==='ready'&&!storefrontMode?.demo_read_only&&(!storefrontMode?.operations||storefrontMode.operations.operational_guard===false)} address={form.address} ward={form.ward} city={form.city} district={form.district}
          latitude={form.latitude} longitude={form.longitude} disabled={saving || pickupDisabled}
          locationVerificationToken={form.location_verification_token || ''}
          locationVerificationConfirmed={Boolean(form.location_verification_confirmed)}
          locationVerificationSource={form.verification_source || form.routing_verification_source}
          onInvalidateLocation={() => { setSaved(false); setForm(current => ({ ...current, location_verification_token: '', location_verification_confirmed: false })) }}
          onConfirmLocation={confirmed => setForm(current => ({ ...current, location_verification_confirmed: confirmed }))}
          onLookupPending={setPickupLookupPending}
          onChangeAddress={value => setField('address', value)}
          onChangeWard={value => setField('ward', value)}
          onPickPlace={place => { setSaved(false); setForm(current => ({ ...current, ...place, location_verification_confirmed: false })) }}
          onPin={point => { setSaved(false); setForm(current => ({ ...current, ...point, location_verification_token: '', location_verification_confirmed: false })) }}/>
      </div> : <><AddressField
        value={form.address || ''}
        onChange={value => setField('address', value)}
        district={form.district}
        city={form.city}
        onPick={onPickAddress}
        placeholder="Ví dụ: 48 Ngọc Trục"
        hint="Chọn gợi ý để bản đồ ghim đúng vị trí shop."
        externalLookup
      />
      <label>Vĩ độ Shop<input type="number" min="-90" max="90" step="0.0000001" value={form.latitude ?? ''} onChange={e => setField('latitude', e.target.value)} placeholder="Chưa có thì để trống" /></label>
      <label>Kinh độ Shop<input type="number" min="-180" max="180" step="0.0000001" value={form.longitude ?? ''} onChange={e => setField('longitude', e.target.value)} placeholder="Chưa có thì để trống" /></label>
      <small className="full locationHint"><MapPin size={13} /> Chọn một gợi ý địa chỉ để tự điền tọa độ. Bạn vẫn có thể tinh chỉnh thủ công nếu cần.</small>
      </>}
    </div>
      {!COMMERCIAL_LIVE && form.city && <div className="locationPreview full">
        <div className="locationPreviewFields">
          <div className="locationPreviewTitle"><MapPin size={14} /><b>Địa chỉ & vị trí shop</b><span>{locating ? 'Đang tìm vị trí...' : mapCoords ? 'Đã tìm thấy vị trí' : 'Chưa có ghim chính xác'}</span></div>
          <div className="locationPreviewAddress"><b>{form.address || 'Chưa nhập số nhà, tên đường'}</b><small>{[form.district, form.city].filter(Boolean).join(', ')}</small></div>
          <div className="locationCoords"><span>Vĩ độ <b>{Number(lat).toFixed(6)}</b></span><span>Kinh độ <b>{Number(lon).toFixed(6)}</b></span></div>
        </div>
        <div className="addressMap">
          <iframe title="Bản đồ Google vị trí shop" src={`https://www.google.com/maps?q=${lat},${lon}&z=16&output=embed`} loading="lazy" />
        </div>
        <a className="locationMapLink" href={`https://www.google.com/maps/search/?api=1&query=${lat},${lon}`} target="_blank" rel="noreferrer">Mở vị trí trên Google Maps</a>
      </div>}
    <div className="formGrid">
      <label>Khu vực giao hàng<input value={form.service_area || ''} onChange={e => setField('service_area', e.target.value)} placeholder="Cầu Giấy, Ba Đình, Đống Đa..." /></label>
      <label>Bán kính giao (km)<input type="number" min="0" step="0.5" value={form.delivery_radius_km ?? ''} onChange={e => setField('delivery_radius_km', e.target.value)} /></label>
      <label>Công suất giao / giờ<input type="number" min="1" max="500" value={form.hourly_delivery_capacity ?? 5} onChange={e => setField('hourly_delivery_capacity', e.target.value)} /><small>Ví dụ 5 = tối đa 5 đơn/khung 1 giờ.</small></label>
      <label>Giờ mở cửa<input value={form.opening_time || ''} onChange={e => setField('opening_time', e.target.value)} placeholder="08:00" /></label>
      <label>Giờ đóng cửa<input value={form.closing_time || ''} onChange={e => setField('closing_time', e.target.value)} placeholder="21:00" /></label>
      <label className="shopDeliveryToggle"><input type="checkbox" checked={form.scheduled_enabled ?? true} onChange={e => setField('scheduled_enabled', e.target.checked)} /><span>Giao tiêu chuẩn</span></label>
      <label className="shopDeliveryToggle"><input type="checkbox" checked={form.express_enabled ?? true} onChange={e => setField('express_enabled', e.target.checked)} /><span>Giao nhanh</span></label>
      <label>Bán kính giao nhanh (km)<input type="number" min="0" step="0.5" value={form.express_radius_km ?? ''} onChange={e => setField('express_radius_km', e.target.value)} placeholder="Dùng bán kính mặc định nếu để trống" /></label>
      <label>Công suất giao nhanh<input type="number" min="1" max="500" value={form.express_capacity ?? 5} onChange={e => setField('express_capacity', e.target.value)} /></label>
    </div>
    <div className="deliveryCompact"><div><b>Lịch giao hàng</b><small>{COMMERCIAL_LIVE
      ? 'Điền giờ mở, giờ đóng và công suất. Khi chưa có lịch riêng, hệ thống dùng các khung trong giờ hoạt động. Bán kính giao được lưu sẽ tạo vùng giao đầu tiên cho cửa hàng chưa có vùng.'
      : 'Shop dùng giờ mở cửa và đóng cửa ở trên. Không cần bật từng khung giờ riêng.'}</small></div><span className="settingsStatus">Tự động</span></div>
    <label className="fullField">Mô tả shop<textarea rows="3" value={form.description || ''} onChange={e => setField('description', e.target.value)} placeholder="Shop chuyên hoa tươi, hoa sinh nhật..." /></label>
    <button className="primary saveBtn" disabled={saving || pickupLookupPending || Boolean(!pickupEnabled && form.location_verification_token && !form.location_verification_confirmed)}>{saving ? <Loader2 size={16} className="addressInputSpin" /> : <Save size={16} />}{saving ? 'Đang lưu...' : creating ? 'Tạo cửa hàng' : 'Lưu thông tin shop'}</button>
    {confirmPickup && <PickupConfirmation
      address={formatDeliveryAddress(form.address, form.district, form.city, form.ward)}
      latitude={form.latitude} longitude={form.longitude} busy={saving || pickupLookupPending}
      onCancel={() => setConfirmPickup(false)} onConfirm={() => saveShop(true)}/>}
  </form>
}

/* Storefront decorator for the public /shop/:id page: hero banner, logo,
   gallery, promo banners and pinned products. Saves only decoration fields —
   the backend PUT ignores keys that were not sent. */
function ShopDecorEditor({ shop, products, onSaved }) {
  const [tagline, setTagline] = useState('')
  const [announcement, setAnnouncement] = useState('')
  const [logo, setLogo] = useState('')
  const [hero, setHero] = useState('')
  const [gallery, setGallery] = useState([])
  const [promos, setPromos] = useState([])
  const [pinned, setPinned] = useState([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    if (!shop) return
    setTagline(shop.tagline || '')
    setAnnouncement(shop.announcement || '')
    setLogo(shop.image_url || '')
    setHero(shop.hero_image_url || '')
    setGallery(shop.image_urls || [])
    setPromos(shop.promo_banners || [])
    setPinned(shop.featured_product_ids || [])
  }, [shop])

  const markDirty = () => setSaved(false)
  const uploadTo = setter => async event => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setError('')
    try {
      const result = await api.uploadProductImage(file)
      setter(result.image_url)
      markDirty()
    } catch (err) { setError(err.message) }
  }
  const togglePin = id => {
    markDirty()
    setPinned(current => current.includes(id)
      ? current.filter(x => x !== id)
      : (current.length >= 10 ? current : [...current, id]))
  }
  const updatePromo = (index, patch) => {
    markDirty()
    setPromos(current => current.map((b, i) => (i === index ? { ...b, ...patch } : b)))
  }
  const addPromo = () => {
    markDirty()
    setPromos(current => (current.length >= 6 ? current : [...current, { id: `promo-${Date.now().toString(36)}`, title: '', subtitle: '', image_url: '', link: '' }]))
  }
  const removePromo = index => { markDirty(); setPromos(current => current.filter((_, i) => i !== index)) }

  const save = async event => {
    event.preventDefault()
    if (!shop) return
    setSaving(true); setError(''); setSaved(false)
    try {
      const payload = {
        name: shop.name,
        tagline: tagline.trim() || null,
        announcement: announcement.trim() || null,
        image_url: logo || null,
        image_urls: gallery,
        hero_image_url: hero || null,
        featured_product_ids: pinned,
        promo_banners: promos
          .filter(b => (b.title || '').trim() && b.image_url)
          .map(b => ({ ...b, title: b.title.trim(), subtitle: (b.subtitle || '').trim() || null, link: (b.link || '').trim() || null })),
      }
      const updated = await api.updateSellerShop(payload)
      onSaved(updated)
      setSaved(true)
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  if (!shop) return null
  return <form className="dataCard sellerForm decorEditor" onSubmit={save}>
    <SectionHeading
      eyebrow="TRANG CHỦ SHOP"
      title="Trang trí & ghim sản phẩm"
      text="Hero, banner quảng cáo và sản phẩm ghim hiển thị tại trang cửa hàng /shop của bạn."
      actions={shop.status === "ACTIVE" ? <a className="decorPreview" href={`/shop/${shop.id}`} target="_blank" rel="noreferrer"><Eye size={15} /> Xem trang công khai</a> : <small>Cửa hàng chưa công khai</small>}
    />
    {error && <div className="formError">{error}</div>}
    {saved && <div className="formSuccess"><CheckCircle2 size={14} /> Đã cập nhật trang chủ shop.</div>}

    <div className="formGrid">
      <label className="decorWide">Khẩu hiệu hero (dòng nhỏ dưới tên shop)<input value={tagline} maxLength={200} onChange={e => { setTagline(e.target.value); markDirty() }} placeholder="Tươi mỗi ngày — giao trong 2 giờ" /></label>
      <label className="decorWide">Thông báo nổi bật (thanh chạy trên trang)<input value={announcement} maxLength={400} onChange={e => { setAnnouncement(e.target.value); markDirty() }} placeholder="Miễn phí giao nội thành cho đơn từ 500.000đ" /></label>
    </div>

    <div className="decorMediaRow">
      <div className="decorMediaSlot">
        <span className="fieldLabel">Ảnh đại diện shop</span>
        {logo ? <img className="decorLogoPreview" src={absoluteMedia(logo)} alt="Ảnh đại diện" /> : <div className="decorMediaEmpty"><ImagePlus size={20} /></div>}
        <div className="decorMediaActions">
          <label className="imageUploadBtn small"><ImagePlus size={13} /> Chọn ảnh<input type="file" accept="image/*" hidden onChange={uploadTo(setLogo)} /></label>
          {logo && <button type="button" className="ghostDanger" onClick={() => { setLogo(''); markDirty() }}>Xoá</button>}
        </div>
      </div>
      <div className="decorMediaSlot isWide">
        <span className="fieldLabel">Ảnh bìa hero (nền trang chủ shop)</span>
        {hero
          ? <img className="decorHeroPreview" src={absoluteMedia(hero)} alt="Ảnh bìa" />
          : <div className="decorMediaEmpty"><ImagePlus size={20} /> Chưa có ảnh bìa — trang sẽ dùng nền gradient thương hiệu.</div>}
        <div className="decorMediaActions">
          <label className="imageUploadBtn small"><ImagePlus size={13} /> {hero ? 'Đổi ảnh bìa' : 'Tải ảnh bìa'}<input type="file" accept="image/*" hidden onChange={uploadTo(setHero)} /></label>
          {hero && <button type="button" className="ghostDanger" onClick={() => { setHero(''); markDirty() }}>Xoá</button>}
        </div>
      </div>
    </div>

    <div className="subsectionHead"><div><b>Thư viện hình ảnh</b><small>Tối đa 12 ảnh — hiển thị mục "Không gian shop" trên trang chủ.</small></div></div>
    <div className="decorGallery">
      {gallery.map((url, index) => <div className="decorGalleryThumb" key={`${url}-${index}`}>
        <img src={absoluteMedia(url)} alt="" />
        <button type="button" onClick={() => { setGallery(list => list.filter((_, i) => i !== index)); markDirty() }}><X size={11} /></button>
      </div>)}
      {gallery.length < 12 && <label className="decorGalleryAdd"><ImagePlus size={18} /><span>Thêm ảnh</span>
        <input type="file" accept="image/*" hidden onChange={uploadTo(url => setGallery(list => [...list, url]))} />
      </label>}
    </div>

    <div className="subsectionHead">
      <div><b>Banner quảng cáo</b><small>Tối đa 6 banner, hiển thị mục "Khuyến mãi & sự kiện". Link nội bộ dạng /product/12 hoặc để trống.</small></div>
      <button type="button" className="decorAddBtn" onClick={addPromo} disabled={promos.length >= 6}><Plus size={13} /> Thêm banner</button>
    </div>
    <div className="promoEditorList">
      {promos.map((banner, index) => <div className="promoEditorRow" key={banner.id || index}>
        <div className="promoEditorThumb">
          {banner.image_url ? <img src={absoluteMedia(banner.image_url)} alt="" /> : <ImagePlus size={18} />}
          <label className="imageUploadBtn small">Chọn ảnh<input type="file" accept="image/*" hidden onChange={uploadTo(url => updatePromo(index, { image_url: url }))} /></label>
        </div>
        <label>Tiêu đề<input value={banner.title || ''} maxLength={120} onChange={e => updatePromo(index, { title: e.target.value })} placeholder="Giảm 20% hoa sinh nhật" /></label>
        <label>Mô tả<input value={banner.subtitle || ''} maxLength={300} onChange={e => updatePromo(index, { subtitle: e.target.value })} placeholder="Từ 01/10 – 07/10" /></label>
        <label>Liên kết<input value={banner.link || ''} onChange={e => updatePromo(index, { link: e.target.value })} placeholder="/product/12 (tuỳ chọn)" /></label>
        <button type="button" className="iconBtn danger" onClick={() => removePromo(index)} aria-label="Xoá banner"><X size={13} /></button>
      </div>)}
      {!promos.length && <p className="decorHint">Chưa có banner nào — bấm "Thêm banner" để tạo chương trình khuyến mãi cho shop.</p>}
    </div>

    <div className="subsectionHead">
      <div><b>Ghim sản phẩm nổi bật</b><small>Chọn tối đa 10 sản phẩm — hiển thị đầu trang chủ shop theo thứ tự bạn bấm.</small></div>
      <span className="pill isOk">{pinned.length}/10</span>
    </div>
    <div className="pinGrid">
      {products.map(product => {
        const active = pinned.includes(product.id)
        return <button type="button" key={product.id} className={`pinCard ${active ? 'isActive' : ''}`} onClick={() => togglePin(product.id)}>
          <span className="pinThumb">{product.image_url ? <img src={absoluteMedia(product.image_url)} alt="" /> : <Package size={16} />}</span>
          <span className="pinName">{product.name}</span>
          <span className="pinState"><Pin size={12} /> {active ? 'Đã ghim' : 'Ghim'}</span>
        </button>
      })}
      {!products.length && <p className="decorHint">Chưa có sản phẩm để ghim — hãy thêm sản phẩm ở tab "Sản phẩm".</p>}
    </div>

    <button className="primary saveBtn" disabled={saving}>{saving ? <Loader2 size={16} className="addressInputSpin" /> : <Save size={16} />}{saving ? 'Đang lưu...' : 'Lưu trang chủ shop'}</button>
  </form>
}


function SellerProductImage({ url, alt = '' }) {
  const [failedUrl, setFailedUrl] = useState(null)
  if (!url || failedUrl === url) {
    return <span className="sellerImageFallback" aria-hidden="true"><ImagePlus size={22} /></span>
  }
  return <img src={absoluteMedia(url)} alt={alt} loading="lazy" onError={() => setFailedUrl(url)} />
}

function ProductCategoryField({ categoryId, onChange }) {
  const [categories, setCategories] = useState(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const loading = !categories && !failed
  const currentMissing = categoryId != null && !categories?.some(category => category.id === categoryId)
  const status = loading ? 'Đang tải danh mục…' : failed ? 'Chưa tải được danh mục.' : !categories.length ? 'Chưa có danh mục sản phẩm.' : ''
  const hint = currentMissing && !loading
    ? 'Danh mục hiện tại được giữ khi lưu, trừ khi bạn chọn mục khác.'
    : ''

  useEffect(() => {
    const controller = new AbortController()
    api.sellerCategories(controller.signal)
      .then(result => {
        if (!Array.isArray(result)) throw new Error('Invalid category list')
        if (!controller.signal.aborted) setCategories(result)
      })
      .catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => controller.abort()
  }, [attempt])

  return <div className="editorCategoryField">
    <label htmlFor="seller-product-category">Danh mục</label>
    <select id="seller-product-category" value={categoryId ?? ''} disabled={!categories?.length}
      aria-describedby={status || hint ? 'seller-product-category-note' : undefined}
      onChange={event => onChange(event.target.value === '' ? null : Number(event.target.value))}>
      <option value="">Không chọn danh mục</option>
      {currentMissing && <option value={categoryId}>Danh mục hiện tại (#{categoryId})</option>}
      {categories?.map(category => <option key={category.id} value={category.id}>{category.name}</option>)}
    </select>
    {(status || hint) && <div id="seller-product-category-note">
      {status && <small role={failed ? 'alert' : 'status'}>{status}</small>}
      {hint && <small>{hint}</small>}
    </div>}
    {failed && <button type="button" className="secondary smallBtn" onClick={() => { setFailed(false); setAttempt(value => value + 1) }}>Tải lại danh mục</button>}
  </div>
}

function ProductEditor({ product, onSaved, onCancel, library = [] }) {
  const [externalAllowed,setExternalAllowed]=useState(false)
  useEffect(()=>{let active=true;if(COMMERCIAL_LIVE)api.externalShippingRegions().then(result=>{if(active)setExternalAllowed(result?.version==='VN-19-2025')}).catch(()=>{});return()=>{active=false}},[])
  const [form, setForm] = useState(product
    ? { ...product, image_urls: (product.image_urls?.length ? product.image_urls : [product.image_url].filter(Boolean)).slice(0, 1), variants: (product.variants || []).filter(v => v.is_active !== false).map(v => ({ ...v, image_urls: (v.image_urls || []).slice(0, 1), price: String(v.price) })), options: (product.options || []).map(o => ({ ...o, price: String(o.price) })) }
    : { name: '', material_type:'', description: '', image_url: '', image_urls: [], flower_type: COMMERCIAL_LIVE ? '' : 'Hoa tươi', color: '', occasion: '', base_price: COMMERCIAL_LIVE ? '' : '450000', category_id: null, variants: [emptyVariant()], options: [] })
  const [saving, setSaving] = useState(false)
  const [generatingCopy, setGeneratingCopy] = useState(false)
  const [imageUploading, setImageUploading] = useState(false)
  const [videoUploading, setVideoUploading] = useState(false)
  const [error, setError] = useState('')
  const [dirty, setDirty] = useState(false)
  const [mediaError, setMediaError] = useState('')
  const [mediaTarget, setMediaTarget] = useState(null)
  const [copyError, setCopyError] = useState('')
  const [copyHints, setCopyHints] = useState(null)
  const [showLibrary, setShowLibrary] = useState(false)
  const saveLock = useRef(false)
  const busy = saving || imageUploading || videoUploading || generatingCopy

  useEffect(() => { window.scrollTo(0, 0) }, [])

  useEffect(() => {
    if (!dirty) return undefined
    const warn = event => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  const update = (key, value) => { setDirty(true); setForm(current => ({ ...current, [key]: value })) }
  const updateRow = (key, index, field, value) => { setDirty(true); setForm(current => ({ ...current, [key]: current[key].map((row, i) => (i === index ? { ...row, [field]: value } : row)) })) }

  const validateFiles = files => {
    const invalid = files.find(file => !['image/jpeg', 'image/png', 'image/webp'].includes(file.type))
    if (invalid) { setMediaError('Ảnh cần ở định dạng JPG, PNG hoặc WEBP.'); return false }
    if (files.some(file => file.size <= 0 || file.size > 5 * 1024 * 1024)) { setMediaError('Mỗi ảnh cần có dung lượng từ 1 byte đến 5 MB.'); return false }
    return true
  }

  const uploadImage = async event => {
    const files = Array.from(event.target.files || [])
    if (!files.length) return
    setMediaTarget('image')
    if ((form.image_urls || []).length > 0 || files.length > 1) { setMediaError('Sản phẩm chỉ được có 1 ảnh chính. Hãy xoá ảnh hiện tại trước khi thay ảnh mới.'); event.target.value = ''; return }
    if (!validateFiles(files)) { event.target.value = ''; return }
    setMediaError(''); setImageUploading(true)
    try {
      const results = await Promise.all(files.map(file => api.uploadProductImage(file)))
      const urls = results.map(result => result.image_url)
      const nextUrls = [...(form.image_urls || []), ...urls]
      update('image_urls', nextUrls)
      if (!form.image_url) update('image_url', urls[0])
    } catch {
      setMediaError('Không thể tải tệp lên. Vui lòng thử lại.')
    } finally {
      setImageUploading(false); event.target.value = ''
    }
  }

  const uploadVariantImages = async (event, index) => {
    const files = Array.from(event.target.files || [])
    if (!files.length) return
    setMediaTarget(index)
    if ((form.variants[index].image_urls || []).length > 0 || files.length > 1) { setMediaError('Mỗi biến thể chỉ được có 1 ảnh. Hãy xoá ảnh hiện tại trước khi thay ảnh mới.'); event.target.value = ''; return }
    if (!validateFiles(files)) { event.target.value = ''; return }
    setMediaError(''); setImageUploading(true)
    try {
      const results = await Promise.all(files.map(file => api.uploadProductImage(file)))
      const urls = results.map(result => result.image_url)
      updateRow('variants', index, 'image_urls', [...(form.variants[index].image_urls || []), ...urls])
    } catch {
      setMediaError('Không thể tải tệp lên. Vui lòng thử lại.')
    } finally {
      setImageUploading(false); event.target.value = ''
    }
  }

  const removeVariantImage = (variantIndex, imageIndex) => updateRow('variants', variantIndex, 'image_urls', (form.variants[variantIndex].image_urls || []).filter((_, i) => i !== imageIndex))

  const removeImage = index => {
    const next = (form.image_urls || []).filter((_, i) => i !== index)
    update('image_urls', next)
    update('image_url', next[0] || '')
  }

  const uploadVideo = async event => {
    const files = Array.from(event.target.files || [])
    if (!files.length) return
    setMediaTarget('video')
    if ((form.video_urls || []).length + files.length > 3) { setMediaError('Mỗi sản phẩm tối đa 3 video.'); event.target.value = ''; return }
    if (files.some(file => !['video/mp4', 'video/webm', 'video/quicktime'].includes(file.type) || file.size > 30 * 1024 * 1024)) {
      setMediaError('Video cần là MP4, WEBM hoặc MOV và không vượt quá 30MB.'); event.target.value = ''; return
    }
    setMediaError(''); setVideoUploading(true)
    try {
      const results = await Promise.all(files.map(file => api.uploadProductVideo(file)))
      update('video_urls', [...(form.video_urls || []), ...results.map(result => result.video_url)])
    } catch { setMediaError('Không thể tải tệp lên. Vui lòng thử lại.') } finally { setVideoUploading(false); event.target.value = '' }
  }

  const save = async event => {
    event.preventDefault()
    if (busy || saveLock.current) return
    const nameInput = event.currentTarget.elements.productName
    if (form.name.trim().length < 2) {
      nameInput.setCustomValidity('Nhập tên sản phẩm có ít nhất 2 ký tự.')
      nameInput.reportValidity()
      return
    }
    const emptyVariantName = [...event.currentTarget.querySelectorAll('[name=variantName]')].find(input => !input.value.trim())
    if (emptyVariantName) {
      emptyVariantName.setCustomValidity('Nhập tên biến thể.')
      emptyVariantName.reportValidity()
      return
    }
    saveLock.current = true
    setSaving(true); setError('')
    try {
      const labels = [form.name, ...form.variants.flatMap(v => [v.name, v.sku]), ...form.options.map(o => o.name)]
      if (labels.some(hasHiddenCatalogText) || /\0/.test(form.description ?? '')) {
        setError('Hãy xóa ký tự ẩn khỏi tên, SKU hoặc mô tả sản phẩm.')
        return
      }
      if (form.name.trim().length < 2 || form.variants.some(v => !v.name.trim())) {
        setError('Tên sản phẩm cần ít nhất 2 ký tự và mỗi biến thể cần có tên.')
        return
      }
      if (form.variants.some(v =>
        ((!COMMERCIAL_LIVE || !v.id) && !validInventory(v.stock_quantity === '' && v.availability_type !== 'IN_STOCK' ? 0 : v.stock_quantity))
        || !validInventory(v.minimum_preorder_days || 0) || !validInventory(v.preparation_time_days || 0)
        || (v.daily_capacity != null && v.daily_capacity !== '' && !validInventory(v.daily_capacity, 1)))) {
        setError('Tồn kho và số ngày phải là số nguyên từ 0 đến 2.147.483.647. Công suất nếu nhập phải từ 1 đến 2.147.483.647.')
        return
      }
      if (!validCatalogPrice(form.base_price, product?.base_price, 0.01)) {
        setError('Giá cơ bản mới phải là số nguyên VND từ 1 đến 9.999.999.999.')
        return
      }
      if (form.variants.some(v => !validCatalogPrice(v.price, product?.variants.find(item => item.id === v.id)?.price, 0.01))) {
        setError('Giá bán mới của biến thể phải là số nguyên VND từ 1 đến 9.999.999.999.')
        return
      }
      if (form.options.some(o => !o.name.trim() || !validCatalogPrice(o.price, product?.options.find(item => item.id === o.id)?.price, 0))) {
        setError('Nhập tên và giá nguyên VND cho từng phụ kiện. Phụ kiện miễn phí có giá 0đ.')
        return
      }
      if(form.variants.some(v=>v.availability_type==='SAME_DAY'&&(form.material_type!=='FRESH'||Number(v.stock_quantity||0)!==0||Number(v.minimum_preorder_days||0)!==0||Number(v.preparation_time_days||0)!==0))){
        setError('Hoa trong ngày cần chất liệu hoa tươi, tồn trực tiếp 0 và không có lead time. Nhập số lượng bằng lô có ngày bán.');return
      }
      const codes = form.variants.map(v => v.sku?.trim()).filter(Boolean)
      if (new Set(codes).size !== codes.length) {
        setError('SKU bị trùng trong sản phẩm.')
        return
      }
      const payload = {
        ...form,
        base_price: String(form.base_price),
        material_type: form.material_type || null,
        category_id: form.category_id ? Number(form.category_id) : null,
        image_url: form.image_url || null,
        image_urls: (form.image_urls || []).slice(0, 1),
        video_urls: (form.video_urls || []).slice(0, 3),
        variants: form.variants.map(v => ({ ...(product && v.id ? { id: v.id } : {}), name: v.name.trim(), image_urls: (v.image_urls || []).slice(0, 1), price: String(v.price), sku: v.sku?.trim() || null, ...(!COMMERCIAL_LIVE || !v.id ? { stock_quantity: Number(v.stock_quantity || 0) } : {}), availability_type: v.availability_type || 'IN_STOCK', shipping_method:v.shipping_method||'INTERNAL', minimum_preorder_days: Number(v.minimum_preorder_days || 0), preparation_time_days: Number(v.preparation_time_days || 0), daily_capacity: v.daily_capacity ? Number(v.daily_capacity) : null })),
        options: form.options.filter(o => o.name.trim()).map(o => ({ ...(product && o.id ? { id: o.id } : {}), name: o.name.trim(), price: String(o.price) })),
      }
      const result = product ? await api.updateSellerProduct(product.id, payload) : await api.createSellerProduct(payload)
      onSaved(result)
    } catch (error) {
      setError([409, 422].includes(error.status) ? error.message : 'Không thể lưu sản phẩm. Thông tin đã nhập vẫn còn, bạn có thể thử lưu lại.')
    } finally {
      saveLock.current = false
      setSaving(false)
    }
  }

  const generateCopy = async () => {
    setGeneratingCopy(true); setCopyError('')
    setCopyHints(null)
    try {
      const result = await api.sellerAiProductCopy({ name: form.name, flower_type: form.flower_type, color: form.color, occasion: form.occasion, variant_names: form.variants.map(v => v.name).filter(Boolean) })
      update('description', result.description)
      if (result.highlights?.length || result.tags?.length) {
        setCopyHints({ mode: result.generation_mode, items: result.highlights || [], tags: result.tags || [] })
      }
    } catch {
      setCopyError('Chưa tạo được mô tả. Bạn có thể thử lại hoặc nhập mô tả trực tiếp.')
    } finally {
      setGeneratingCopy(false)
    }
  }

  const cancel = () => { if (dirty && !window.confirm('Bạn có thay đổi chưa lưu. Hủy chỉnh sửa?')) return; onCancel() }

  const showMediaError = mediaError && <p className="formError" role="alert">{mediaError}</p>
  return <section className="productEditor">
    <SectionHeading title={product ? 'Chỉnh sửa sản phẩm' : 'Thêm sản phẩm mới'} text={product?.name} icon={<Package size={22} />}
      actions={<button type="button" className="secondary" onClick={cancel} disabled={busy}>Về danh sách</button>} />
    <form onSubmit={save} aria-busy={busy}>
      <fieldset className="editorLayout" disabled={saving}>
        <div className="editorMain">
          <section className="dataCard editorSection">
            <h3>Thông tin cơ bản</h3>
            <div className="formGrid">
              <label className="isWide">Tên sản phẩm<input name="productName" value={form.name || ''} onChange={e => { e.target.setCustomValidity(''); update('name', e.target.value) }} required minLength={2} maxLength={180} placeholder="Ví dụ: Bó hồng đỏ 20 bông" /></label>
              {COMMERCIAL_LIVE&&<label>Chất liệu<select value={form.material_type||''} onChange={e=>update('material_type',e.target.value)} required={!product}>
                <option value="">Chưa phân loại</option><option value="FRESH">Hoa tươi</option><option value="WAX">Hoa sáp</option><option value="DRIED">Hoa khô</option><option value="ARTIFICIAL">Hoa nhân tạo</option><option value="GIFT">Quà tặng</option>
              </select></label>}
              <label>Loại hoa<input value={form.flower_type || ''} onChange={e => update('flower_type', e.target.value)} placeholder="Hoa hồng" /></label>
              <label>Màu sắc<input value={form.color || ''} onChange={e => update('color', e.target.value)} placeholder="Đỏ, pastel..." /></label>
              <label>Dịp tặng<input value={form.occasion || ''} onChange={e => update('occasion', e.target.value)} placeholder="Sinh nhật, cưới..." /></label>
              <ProductCategoryField categoryId={form.category_id} onChange={value => update('category_id', value)} />
            </div>
            <div className="fullField">
              <label htmlFor="product-description">Mô tả sản phẩm</label>
              <textarea id="product-description" rows="5" maxLength={5000} value={form.description || ''} onChange={e => update('description', e.target.value)} placeholder="Mô tả chất liệu hoa, màu sắc, kích thước..." />
              <div className="aiCopyRow">
                <button type="button" className="secondary smallBtn" onClick={generateCopy} disabled={busy || !form.name.trim()}>
                  <Sparkles size={14} /> {generatingCopy ? 'AI đang viết…' : 'AI viết mô tả'}
                </button>
              </div>
              {copyError && <p className="formError" role="alert">{copyError}</p>}
              {copyHints && <section aria-label={copyHints.mode === 'gemini_seller_hints' ? 'Gợi ý Gemini' : 'Gợi ý theo mẫu'}>
                <p>{copyHints.mode === 'gemini_seller_hints' ? 'Gợi ý Gemini' : 'Gợi ý theo mẫu'}</p>
                {copyHints.tags?.length > 0 && <p><small>Thuộc tính gợi ý: {copyHints.tags.join(' · ')}</small></p>}
                <ul>{copyHints.items.map(item => <li key={item}>{item}</li>)}</ul>
              </section>}
            </div>
          </section>
          <section className="dataCard editorSection">
            <h3>Hình ảnh và video</h3>
            <div className="imageUploadBox">
              <b>Ảnh sản phẩm chính</b>
              <small>Ảnh chính dùng chung cho các biến thể không có ảnh riêng. JPG, PNG hoặc WEBP, tối đa 5 MB.</small>
              {COMMERCIAL_LIVE && library.length > 0 && <button className="secondary smallBtn" type="button"
                aria-expanded={showLibrary} onClick={() => setShowLibrary(current => !current)} disabled={busy}>
                {showLibrary ? 'Đóng thư viện ảnh' : 'Chọn ảnh từ thư viện'}
              </button>}
              {COMMERCIAL_LIVE && showLibrary && <div className="imageThumbs" aria-label="Ảnh sản phẩm của cửa hàng">
                {library.map((url, index) => <button type="button" className="imageThumbWrap" key={url}
                  aria-label={`Dùng ảnh thư viện ${index + 1} làm ảnh chính`} disabled={busy}
                  onClick={() => {
                    setDirty(true)
                    setForm(current => ({ ...current, image_url: url, image_urls: [url] }))
                    setShowLibrary(false)
                  }}><SellerProductImage url={url} alt="" /></button>)}
              </div>}
              {form.image_urls.length > 0
                ? <div className="editorMediaRow"><div className="editorImage"><SellerProductImage url={form.image_urls[0]} alt="Ảnh đại diện sản phẩm" /></div>
                    <button type="button" className="ghostDanger smallBtn" disabled={busy} onClick={() => removeImage(0)}><X size={14} /> Xoá ảnh</button></div>
                : <label className="imageUploadBtn"><ImagePlus size={16} /> {imageUploading ? 'Đang tải ảnh…' : 'Chọn ảnh'}<input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy} onChange={uploadImage} /></label>}
            </div>
            {mediaTarget === 'image' && showMediaError}
            <div className="imageUploadBox">
              <b>Video sản phẩm</b>
              <small>Tối đa 3 video MP4, WEBM hoặc MOV, 30 MB mỗi video.</small>
              <label className="imageUploadBtn"><ImagePlus size={16} /> {videoUploading ? 'Đang tải video…' : 'Thêm video'}
                <input type="file" accept="video/mp4,video/webm,video/quicktime" multiple disabled={busy || form.video_urls?.length >= 3} onChange={uploadVideo} />
              </label>
              {form.video_urls?.length > 0 && <div className="imageThumbs">
                {form.video_urls.map((url, index) => <div className="imageThumbWrap videoThumb" key={`${url}-${index}`}>
                  <video src={absoluteMedia(url)} controls preload="metadata" />
                  <button type="button" disabled={busy} onClick={() => update('video_urls', form.video_urls.filter((_, i) => i !== index))} aria-label="Xoá video"><X size={14} /></button>
                </div>)}
              </div>}
            </div>
            {mediaTarget === 'video' && showMediaError}
          </section>
          <section className="dataCard editorSection">
            <div className="subsectionHead">
              <div><h3>Giá và tồn kho</h3><small>Mỗi biến thể có giá, tồn kho và lịch giao riêng.</small></div>
              <button type="button" className="secondary smallBtn" onClick={() => update('variants', [...form.variants, emptyVariant()])}><Plus size={13} /> Thêm biến thể</button>
            </div>
            <label>Giá cơ bản (đ)<input type="text" inputMode="numeric" required value={form.base_price ?? ''} onChange={e => update('base_price', e.target.value)} /></label>
            <div className="variantCards">
              {form.variants.map((variant, index) => <div key={index} className="variantCard">
                <div className="variantCardHead">
                  <b>Biến thể #{index + 1}</b>
                  {form.variants.length > 1 && <button type="button" className="iconBtn danger" disabled={imageUploading} onClick={() => update('variants', form.variants.filter((_, i) => i !== index))} aria-label="Xoá biến thể"><X size={14} /></button>}
                </div>
                <div className="formGrid">
                  <label>Tên biến thể<input name="variantName" maxLength={100} required value={variant.name || ''} onChange={e => { e.target.setCustomValidity(''); updateRow('variants', index, 'name', e.target.value) }} placeholder="20 bông" /></label>
                  <label>Giá (đ)<input required type="text" inputMode="numeric" value={variant.price || ''} onChange={e => updateRow('variants', index, 'price', e.target.value)} /></label>
                  {COMMERCIAL_LIVE && variant.id ? <small>Điều chỉnh số lượng trong mục Tồn kho.</small>
                    : <label>Tồn trực tiếp ban đầu<input type="text" inputMode="numeric" required={variant.availability_type === 'IN_STOCK'} value={variant.stock_quantity ?? ''} onChange={e => updateRow('variants', index, 'stock_quantity', e.target.value)} /></label>}
                  <label>Loại hàng<select value={variant.availability_type || 'IN_STOCK'} onChange={e => updateRow('variants', index, 'availability_type', e.target.value)}><option value="IN_STOCK">Có sẵn</option><option value="PRE_ORDER">Đặt trước</option><option value="MADE_TO_ORDER">Làm theo đơn</option>{COMMERCIAL_LIVE&&<option value="SAME_DAY">Hoa trong ngày · theo lô ngày bán</option>}</select></label>
                  {externalAllowed&&<label>Phương thức vận chuyển<select aria-label="Phương thức vận chuyển" value={variant.shipping_method||'INTERNAL'} onChange={e=>updateRow('variants',index,'shipping_method',e.target.value)}><option value="INTERNAL">Giao nội thành</option><option value="EXTERNAL">Chỉ qua hãng vận chuyển</option><option value="BOTH">Nội thành hoặc qua hãng</option></select></label>}
                  <label>Đặt trước tối thiểu (ngày)<input type="text" inputMode="numeric" value={variant.minimum_preorder_days ?? 0} onChange={e => updateRow('variants', index, 'minimum_preorder_days', e.target.value)} /></label>
                  <label>Ngày chuẩn bị<input type="text" inputMode="numeric" value={variant.preparation_time_days ?? 0} onChange={e => updateRow('variants', index, 'preparation_time_days', e.target.value)} /></label>
                  <label>Công suất / ngày<input type="text" inputMode="numeric" value={variant.daily_capacity ?? ''} onChange={e => updateRow('variants', index, 'daily_capacity', e.target.value)} placeholder="Tham chiếu khi tạo lịch ngày" /></label>
                  <label>SKU<input maxLength={80} value={variant.sku || ''} onChange={e => updateRow('variants', index, 'sku', e.target.value)} placeholder="Mã riêng (tuỳ chọn)" /></label>
                </div>
                <div className="imageUploadRow compact">
                  <button type="button" className="secondary smallBtn" disabled={busy || !form.image_urls?.length} onClick={() => updateRow('variants', index, 'image_urls', [])}>Dùng chung ảnh sản phẩm</button>
                  <label className="imageUploadBtn small">
                    <ImagePlus size={14} /> {imageUploading ? 'Đang tải ảnh…' : 'Thêm ảnh biến thể'}
                    <input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy || Boolean(variant.image_urls?.length)} onChange={e => uploadVariantImages(e, index)} />
                  </label>
                  <div className="imageThumbs">
                    {!variant.image_urls?.length && form.image_urls?.[0] && <div className="imageThumbWrap small"><SellerProductImage url={form.image_urls[0]} alt="Ảnh chính dùng chung" /></div>}
                    {(variant.image_urls || []).map((url, imageIndex) => <div key={`${url}-${imageIndex}`} className="imageThumbWrap small">
                      <SellerProductImage url={url} alt={`Ảnh biến thể ${index + 1}`} />
                      <button type="button" onClick={() => removeVariantImage(index, imageIndex)} disabled={busy} aria-label="Xoá ảnh biến thể"><X size={11} /></button>
                    </div>)}
                  </div>
                </div>
                <small>Không cần tải lại ảnh chính. Chỉ thêm ảnh riêng nếu mẫu hoa thực sự khác.</small>
                {mediaTarget === index && showMediaError}
              </div>)}
            </div>
          </section>
          <section className="dataCard editorSection">
            <div className="subsectionHead">
              <div><h3>Phụ kiện ({form.options.length})</h3><small>Thiệp, socola, gấu bông đi kèm.</small></div>
              <button type="button" className="secondary smallBtn" onClick={() => update('options', [...form.options, emptyOption()])}><Plus size={13} /> Thêm phụ kiện</button>
            </div>
            {form.options.length > 0 && <div className="optionRows">
              {form.options.map((option, index) => <div key={index} className="optionRow">
                <label>Tên phụ kiện<input maxLength={100} required value={option.name || ''} onChange={e => updateRow('options', index, 'name', e.target.value)} /></label>
                <label>Giá (đ)<input type="text" inputMode="numeric" required value={option.price ?? ''} onChange={e => updateRow('options', index, 'price', e.target.value)} /></label>
                {COMMERCIAL_LIVE && option.id ? <small>Phụ kiện đã lưu chưa hỗ trợ ngừng bán.</small>
                  : <button type="button" className="iconBtn danger" onClick={() => update('options', form.options.filter((_, i) => i !== index))} aria-label="Xoá phụ kiện"><X size={14} /></button>}
              </div>)}
            </div>}
          </section>
        </div>
        <aside className="editorSidebar" aria-label="Tóm tắt và lưu sản phẩm">
          <section className="dataCard editorSection">
            <h3>Trạng thái sản phẩm</h3>
            {product
              ? <label>Hiển thị với khách<select value={form.status || 'ACTIVE'} onChange={e => update('status', e.target.value)}><option value="ACTIVE">Đang bán</option><option value="INACTIVE">Đang ẩn</option></select></label>
              : <span className="sellerLifecycleBadge active">Đang bán sau khi tạo</span>}
          </section>
          <section className="dataCard editorSection editorSummary">
            <h3>Xem trước</h3>
            <div className="editorPreview"><SellerProductImage url={form.image_url || form.image_urls[0]} alt="Ảnh xem trước của sản phẩm" /></div>
            <strong title={form.name}>{form.name.trim() || 'Tên sản phẩm'}</strong>
            <div className="editorSummaryMeta"><b>{String(form.base_price ?? '').trim() && Number.isFinite(Number(form.base_price)) && Number(form.base_price)>0 ? money(form.base_price) : 'Chưa nhập giá hợp lệ'}</b><span>{form.variants.length} biến thể</span></div>
          </section>
          <div className="editorActions">
            {error && <div className="formError" role="alert">{error}</div>}
            <button className="primary" disabled={busy}>{saving ? <Loader2 size={16} className="addressInputSpin" /> : <Save size={16} />}{saving ? 'Đang lưu…' : product ? 'Lưu thay đổi' : 'Tạo sản phẩm'}</button>
            <button type="button" className="secondary" onClick={cancel} disabled={busy}>Huỷ</button>
          </div>
        </aside>
      </fieldset>
      {(imageUploading || videoUploading) && <p className="srOnly" role="status">Đang tải tệp lên</p>}
    </form>
  </section>
}

function stockOf(product) {
  return (product.variants || []).filter(v => v.is_active !== false && v.availability_type !== 'PRE_ORDER')
    .reduce((sum, variant) => sum + sellableStock(variant), 0)
}

const acceptsFutureOrders = product => (product.variants || []).some(v =>
  v.is_active !== false && ['PRE_ORDER', 'MADE_TO_ORDER'].includes(v.availability_type))
const outOfStock = product => stockOf(product) <= 0 && !acceptsFutureOrders(product)
const sellingStatus = product => product.status === 'INACTIVE' ? 'INACTIVE'
  : outOfStock(product) ? 'OUT_OF_STOCK' : stockOf(product) <= 0 ? 'FUTURE' : 'ACTIVE'

function ProductManager({ products, onReload, startCreating = false, onCloseAdd }) {
  const [editing, setEditing] = useState(null)
  const [creating, setCreating] = useState(startCreating)
  const [deleting, setDeleting] = useState(null)
  const [pendingHide, setPendingHide] = useState(null)
  const [query, setQuery] = useState('')
  const [stockFilter, setStockFilter] = useState('ALL')
  const [categoryFilter, setCategoryFilter] = useState('ALL')
  const [statusFilter, setStatusFilter] = useState('ALL')
  const [page, setPage] = useState(1)
  const pageSize = 10
  const [error, setError] = useState('')

  const stats = useMemo(() => {
    const total = products.length
    const inStock = products.filter(p => stockOf(p) > 5).length
    const low = products.filter(p => { const s = stockOf(p); return s > 0 && s <= 5 }).length
    const out = products.filter(outOfStock).length
    return { total, inStock, low, out }
  }, [products])

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return products.filter(product => {
      const skuMatch = (product.variants || []).some(variant => (variant.sku || '').toLowerCase().includes(needle))
      if (needle && !(product.name || '').toLowerCase().includes(needle) && !skuMatch) return false
      if (categoryFilter !== 'ALL' && (product.occasion || 'Khác') !== categoryFilter) return false
      const lifecycleStatus = sellingStatus(product)
      if (statusFilter !== 'ALL' && lifecycleStatus !== statusFilter) return false
      if (stockFilter === 'LOW') { const s = stockOf(product); return s > 0 && s <= 5 }
      if (stockFilter === 'OUT') return outOfStock(product)
      if (stockFilter === 'IN') return stockOf(product) > 5
      return true
    })
  }, [products, query, stockFilter, categoryFilter, statusFilter])

  const categories = useMemo(() => [...new Set(products.map(product => product.occasion || 'Khác'))].sort(), [products])
  const pageCount = Math.max(1, Math.ceil(visible.length / pageSize))
  const currentPage = Math.min(page, pageCount)
  const pageRows = visible.slice((currentPage - 1) * pageSize, currentPage * pageSize)
  useEffect(() => { setPage(1) }, [query, categoryFilter, statusFilter, stockFilter])

  const destroy = async () => {
    if (!pendingHide) return
    setDeleting(pendingHide.id); setError('')
    try {
      await api.deleteSellerProduct(pendingHide.id)
      setPendingHide(null)
      onReload()
    } catch (err) {
      setError(err.message)
      setPendingHide(null)
    } finally { setDeleting(null) }
  }

  const closeAdd = () => { setCreating(false); onCloseAdd?.() }
  const mediaLibrary = COMMERCIAL_LIVE
    ? [...new Set(products.flatMap(item => [item.image_url, ...(item.image_urls || []),
      ...(item.variants || []).flatMap(variant => variant.image_urls || [])]).filter(Boolean))] : []
  if (creating) return <ProductEditor library={mediaLibrary} onSaved={() => { closeAdd(); onReload() }} onCancel={closeAdd} />
  if (editing) return <ProductEditor product={editing} library={mediaLibrary} onSaved={() => { setEditing(null); onReload() }} onCancel={() => setEditing(null)} />

  return <section className="productManagerShell">
    <ConfirmDialog
      open={Boolean(pendingHide)}
      title="Ẩn sản phẩm này?"
      message={pendingHide ? `“${pendingHide.name}” sẽ được giữ trong danh sách INACTIVE và khách hàng sẽ không thể xem hoặc đặt sản phẩm này.` : ''}
      confirmLabel="Ẩn sản phẩm"
      confirming={Boolean(deleting)}
      onConfirm={destroy}
      onCancel={() => setPendingHide(null)}
    />
    <SectionHeading
      eyebrow="DANH MỤC"
      title="Sản phẩm của shop"
      text="Tìm kiếm, lọc theo tồn kho và cập nhật nhanh từng sản phẩm."
      actions={<button className="primary" onClick={() => setCreating(true)}><Plus size={15} /> Thêm sản phẩm</button>}
    />
    {error && <div className="formError">{error}</div>}
    <div className="sellerStatsGrid">
      <StatCard icon={<Package size={17} />} label="Tổng sản phẩm" value={stats.total} tone="default" />
      <StatCard icon={<CheckCircle2 size={17} />} label="Đủ hàng" value={stats.inStock} hint="Tồn trên 5" tone="good" />
      <StatCard icon={<Clock3 size={17} />} label="Sắp hết" value={stats.low} hint="Tồn 1–5" tone="warning" />
      <StatCard icon={<EyeOff size={17} />} label="Hết hàng" value={stats.out} hint="Tồn bằng 0" tone={stats.out > 0 ? 'critical' : 'default'} />
    </div>
    <div className="sellerToolbar">
      <div className="sellerSearch">
        <Search size={15} />
        <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Tìm theo tên hoặc SKU..." aria-label="Tìm sản phẩm theo tên hoặc SKU" />
      </div>
      <div className="sellerFilters">
        {[['ALL', 'Tất cả'], ['IN', 'Đủ hàng'], ['LOW', 'Sắp hết'], ['OUT', 'Hết hàng']].map(([value, label]) => <button key={value} type="button" className={stockFilter === value ? 'active' : ''} aria-pressed={stockFilter === value} onClick={() => setStockFilter(value)}>{label}</button>)}
      </div>
      <div className="sellerFilterSelects">
        <label>Danh mục/dịp<select value={categoryFilter} onChange={e => setCategoryFilter(e.target.value)}><option value="ALL">Tất cả</option>{categories.map(category => <option key={category} value={category}>{category}</option>)}</select></label>
        <label>Trạng thái<select value={statusFilter} onChange={e => setStatusFilter(e.target.value)}><option value="ALL">Tất cả trạng thái</option><option value="ACTIVE">Đang bán</option><option value="INACTIVE">Đang ẩn</option><option value="OUT_OF_STOCK">Hết hàng</option><option value="FUTURE">Đặt theo lịch</option></select></label>
      </div>
    </div>
    {!visible.length
      ? <EmptyState icon={<Package size={26} />} title="Chưa có sản phẩm phù hợp" text="Thử đổi từ khoá tìm kiếm, bộ lọc tồn kho hoặc thêm sản phẩm mới." action={<button className="primary" onClick={() => setCreating(true)}><Plus size={15} /> Thêm sản phẩm</button>} />
      : <>
      <div className="sellerProductTableWrap" tabIndex={0} role="region" aria-label="Danh sách sản phẩm">
        <table className="sellerProductTable">
          <thead><tr><th>Sản phẩm</th><th>SKU</th><th>Danh mục / dịp</th><th>Giá bán</th><th>Tồn kho</th><th>Trạng thái</th><th><span className="srOnly">Thao tác</span></th></tr></thead>
          <tbody>{pageRows.map(product => {
          const stock = stockOf(product)
          const price = product.status === 'INACTIVE' ? null : productPrice({
            variants: product.variants.map(variant => ({ ...variant, stock_quantity: sellableStock(variant) })),
          })
          const priceLabel = price ? (price.min !== price.max ? 'Từ ' : '') + money(price.min) : '—'
          const status = sellingStatus(product)
          return <tr key={product.id}>
            <td><div className="sellerTableProduct"><SellerProductImage url={product.image_url} /><div><b>{product.name}</b><small>{product.flower_type || 'Chưa xác định loại hoa'} · {product.variants.length} biến thể</small></div></div></td>
            <td>{product.variants.map(v => v.sku).filter(Boolean).join(', ') || '—'}</td>
            <td>{product.occasion || product.flower_type || '—'}</td>
            <td><b>{priceLabel}</b></td>
            <td><span className={`stockBadge ${stock <= 0 ? 'isOut' : stock <= 5 ? 'isLow' : 'isOk'}`}>{stock}</span></td>
            <td><span className={`sellerLifecycleBadge ${status.toLowerCase()}`}>{saleStatusLabel[status]}</span></td>
            <td><div className="rowActions"><button type="button" className="secondary smallBtn" onClick={() => setEditing(product)}><Pencil size={13}/> Sửa</button>{status !== 'INACTIVE' ? <button type="button" className="ghostDanger smallBtn" onClick={() => setPendingHide(product)} disabled={deleting === product.id}><EyeOff size={13}/>{deleting === product.id ? 'Đang ẩn...' : 'Ẩn'}</button> : <button type="button" className="secondary smallBtn" onClick={() => setEditing(product)}><Eye size={13}/> Chỉnh hiển thị</button>}</div></td>
          </tr>
          })}</tbody>
        </table>
      </div>
      <div className="sellerProductMobileGrid">
        {pageRows.map(product => {
          const stock = stockOf(product)
          const status = sellingStatus(product)
          const price = product.status === 'INACTIVE' ? null : productPrice({
            variants: product.variants.map(variant => ({ ...variant, stock_quantity: sellableStock(variant) })),
          })
          const priceLabel = price ? (price.min !== price.max ? 'Từ ' : '') + money(price.min) : '—'
          return <article key={product.id} className="sellerProductCard">
            <div className="sellerProductMedia">
              <SellerProductImage url={product.image_url} alt={product.name} />
              <span className={`stockBadge ${stock <= 0 ? 'isOut' : stock <= 5 ? 'isLow' : 'isOk'}`}>{stock <= 0 ? (acceptsFutureOrders(product) ? 'Đặt theo lịch' : 'Hết hàng') : 'Còn ' + stock}</span>
            </div>
            <div className="sellerProductBody">
              <b>{product.name}</b>
              <small>{product.flower_type || 'Chưa xác định loại hoa'}{product.occasion ? ` · ${product.occasion}` : ''}</small>
              <span className={`sellerLifecycleBadge ${status.toLowerCase()}`}>{saleStatusLabel[status]}</span>
              <div className="sellerProductMeta">
                <span className="sellerProductPrice">{priceLabel}</span>
                <span className="sellerProductVariants">{product.variants.length} biến thể</span>
              </div>
              <div className="rowActions">
                <button type="button" className="secondary smallBtn" onClick={() => setEditing(product)}><Pencil size={13} /> Sửa</button>
                {status === 'INACTIVE' ? <button type="button" className="secondary smallBtn" onClick={() => setEditing(product)}><Eye size={13}/> Chỉnh hiển thị</button> : <button type="button" className="ghostDanger smallBtn" onClick={() => setPendingHide(product)} disabled={deleting === product.id}><EyeOff size={13} /> {deleting === product.id ? 'Đang ẩn...' : 'Ẩn'}</button>}
              </div>
            </div>
          </article>
        })}
      </div>
      <div className="sellerProductPagination" aria-label="Phân trang sản phẩm"><span>{visible.length ? `${(currentPage - 1) * pageSize + 1}–${Math.min(currentPage * pageSize, visible.length)} / ${visible.length}` : '0 sản phẩm'}</span><div><button type="button" className="secondary smallBtn" disabled={currentPage <= 1} onClick={() => setPage(value => Math.max(1, value - 1))}>Trước</button><span>Trang {currentPage} / {pageCount}</span><button type="button" className="secondary smallBtn" disabled={currentPage >= pageCount} onClick={() => setPage(value => Math.min(pageCount, value + 1))}>Sau</button></div></div>
      </>}
  </section>
}

function InventoryBatchManager({ products, onReload, onAddProduct }) {
  const [variantId, setVariantId] = useState('')
  const [batches, setBatches] = useState([])
  const [batchError, setBatchError] = useState('')
  const [query, setQuery] = useState('')
  const [stockFilter, setStockFilter] = useState('ALL')
  const variantPicker = useRef(null)
  const batchRequest = useRef(0)
  const mutationLock = useRef(false)
  const [batchForm, setBatchForm] = useState(emptyBatch)
  const [loadingBatches, setLoadingBatches] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [wasting, setWasting] = useState(null)
  const [directEdit, setDirectEdit] = useState(null)
  const [notice, setNotice] = useState('')

  const variants = useMemo(() => products.flatMap(product => (product.variants || []).map(variant => ({ ...variant, productName: product.name }))), [products])
  const selected = variants.find(v => String(v.id) === String(variantId))
  const stockRows = useMemo(() => products.map(product => {
    const stock = stockOf(product)
    const status = stock <= 0 ? (acceptsFutureOrders(product) ? 'FUTURE' : 'OUT') : stock <= 5 ? 'LOW' : 'IN'
    const activeVariants = (product.variants || []).filter(variant => variant.is_active !== false)
    return { product, stock, status, activeVariants }
  }), [products])
  const counts = stockRows.reduce((totals, row) => ({ ...totals, [row.status]: totals[row.status] + 1 }), { IN: 0, LOW: 0, OUT: 0, FUTURE: 0 })
  const needle = query.trim().toLowerCase()
  const visibleRows = stockRows.filter(({ product, activeVariants, status }) =>
    (stockFilter === 'ALL' || stockFilter === status) &&
    (!needle || [product.name, ...activeVariants.map(variant => variant.sku)].some(text => text?.toLowerCase().includes(needle)))
  )

  const pickProduct = id => {
    setVariantId(String(id))
    variantPicker.current?.focus()
  }

  const loadBatches = useCallback(async id => {
    const requestId = ++batchRequest.current
    setBatchError('')
    setLoadingBatches(Boolean(id))
    if (!id) { setBatches([]); return }
    try {
      const result = await api.sellerVariantBatches(id)
      if (requestId === batchRequest.current) setBatches(result)
    } catch {
      if (requestId === batchRequest.current) {
        setBatches([])
        setBatchError('Chưa tải được lịch sử lô hàng.')
      }
    } finally {
      if (requestId === batchRequest.current) setLoadingBatches(false)
    }
  }, [])

  useEffect(() => {
    setBatches([])
    setError('')
    loadBatches(variantId)
    return () => { batchRequest.current++ }
  }, [variantId, loadBatches])

  const createBatch = async event => {
    event.preventDefault()
    if (!variantId || mutationLock.current) return
    if (!validInventory(batchForm.quantity, 1)) {
      setError('Số lượng nhập lô phải là số nguyên từ 1 đến 2.147.483.647.')
      return
    }
    mutationLock.current = true
    setSaving(true); setError('')
    try {
      setNotice('')
      await api.createSellerBatch(variantId, { batch_code: batchForm.batch_code.trim(), expires_at: batchForm.expires_at, sale_date:selected?.availability_type==='SAME_DAY'?batchForm.sale_date||null:null, quantity: Number(batchForm.quantity) })
      setNotice('Đã ghi lô. Nếu danh sách chưa cập nhật, dùng Thử lại để tải lô.')
      setBatchForm(emptyBatch())
      await loadBatches(variantId)
      onReload()
    } catch (error) {
      setError(error.status >= 400 && error.status < 500 ? error.message
        : 'Chưa rõ kết quả ghi lô. Tải lại danh sách và đối chiếu mã lô trước khi gửi lại.')
    }
    finally { mutationLock.current = false; setSaving(false) }
  }

  const wasteBatch = async batchId => {
    if (mutationLock.current || !window.confirm('Đánh dấu lô hàng này là hao hụt (hoa hỏng)?')) return
    mutationLock.current = true
    setWasting(batchId); setError('')
    try { await api.wasteSellerBatch(batchId); await loadBatches(variantId); onReload() }
    catch { setError('Chưa ghi nhận được hao hụt. Vui lòng thử lại.') }
    finally { mutationLock.current = false; setWasting(null) }
  }

  const saveDirectStock = async event => {
    event.preventDefault()
    if (mutationLock.current || !directEdit || directEdit.id !== selected?.id) return
    if (!validInventory(directEdit.value)) {
      setError('Tồn trực tiếp phải là số nguyên từ 0 đến 2.147.483.647.')
      return
    }
    mutationLock.current = true
    setSaving(true); setError(''); setNotice('')
    try {
      await api.setDirectStock(directEdit.id, { expected_quantity: directEdit.expected, quantity: Number(directEdit.value) })
      setDirectEdit(null)
      setNotice('Đã ghi tồn trực tiếp. Đang tải lại số lượng.')
      await onReload()
    } catch (error) {
      setError(error.status === 409 ? error.message : 'Chưa xác nhận tồn đã cập nhật. Tải lại trước khi thử lại.')
      setDirectEdit(null)
      await onReload()
    } finally { mutationLock.current = false; setSaving(false) }
  }

  const daysLeft = expiresAt => (Date.parse(expiresAt) - Date.parse(businessDate())) / 86400000
  const stockLabels = { ALL: 'Tất cả', IN: 'Còn hàng', LOW: 'Sắp hết', OUT: 'Hết hàng', FUTURE: 'Đặt theo lịch' }
  const busy = saving || wasting !== null
  return <section className="inventoryWorkspace">
    <SectionHeading title="Tồn kho" text="Theo dõi số lượng theo sản phẩm, xem hạn dùng và quản lý lô hàng theo biến thể." icon={<Boxes size={22} />} />
    {!products.length
      ? <EmptyState icon={<Boxes size={26} />} title="Tồn kho chưa có sản phẩm" text="Thêm sản phẩm và biến thể để bắt đầu quản lý số lượng và lô hàng."
          action={<button type="button" className="primary" onClick={onAddProduct}><Plus size={15} /> Thêm sản phẩm</button>} />
      : <>
        <div className="sellerStatsGrid">
          <StatCard icon={<Package size={17} />} label="Tổng sản phẩm" value={products.length} />
          <StatCard icon={<CheckCircle2 size={17} />} label={stockLabels.IN} value={counts.IN} hint="Trên 5" tone="good" />
          <StatCard icon={<Clock3 size={17} />} label={stockLabels.LOW} value={counts.LOW} hint="Từ 1 đến 5" tone="warning" />
          <StatCard icon={<EyeOff size={17} />} label={stockLabels.OUT} value={counts.OUT} hint="Tồn bằng 0" tone={counts.OUT ? 'critical' : 'default'} />
        </div>
        <section className="dataCard inventoryOverview">
          <div className="sellerToolbar">
            <label className="inventoryFilter">Tìm sản phẩm<input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="Tên sản phẩm hoặc SKU" /></label>
            <label className="inventoryFilter">Trạng thái tồn kho<select value={stockFilter} onChange={e => setStockFilter(e.target.value)}>
              {Object.entries(stockLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select></label>
          </div>
          {visibleRows.length > 0
            ? <div className="stockOverviewScroll" role="region" aria-label="Số lượng tồn theo sản phẩm" tabIndex={0}>
              <table className="sellerProductTable stockOverviewTable">
                <thead><tr><th scope="col">Sản phẩm</th><th scope="col">SKU</th><th scope="col">Tồn kho</th><th scope="col">Trạng thái</th><th scope="col">Thao tác</th></tr></thead>
                <tbody>{visibleRows.map(({ product, stock, status, activeVariants }) => <tr key={product.id}>
                  <td><div className="sellerTableProduct"><SellerProductImage url={product.image_url} /><div><b>{product.name}</b><small>{activeVariants.length} biến thể</small></div></div></td>
                  <td>{activeVariants.map(variant => variant.sku).filter(Boolean).join(', ') || '—'}</td>
                  <td className="stockQuantity">{stock.toLocaleString('vi-VN')}</td>
                  <td><span className={`stockBadge ${status === 'OUT' ? 'isOut' : status === 'LOW' ? 'isLow' : 'isOk'}`}>{stockLabels[status]}</span></td>
                  <td><button type="button" className="secondary smallBtn" disabled={busy || !activeVariants.length} onClick={() => pickProduct(activeVariants[0].id)} aria-label={`Quản lý lô · ${product.name}`}>Quản lý lô</button></td>
                </tr>)}</tbody>
              </table>
            </div>
            : <EmptyState icon={<Search size={24} />} title="Không tìm thấy sản phẩm" text="Thử từ khóa khác hoặc đặt lại bộ lọc."
                action={<button className="secondary" onClick={() => { setQuery(''); setStockFilter('ALL') }}>Đặt lại bộ lọc</button>} />}
        </section>
        <section className="dataCard inventoryShell" aria-label="Quản lý lô hàng">
          <div className="inventoryGrid">
            <div className="inventoryPick">
              <label className="fullField">Biến thể<select ref={variantPicker} value={variantId} disabled={busy} onChange={e => setVariantId(e.target.value)}>
                <option value="">Chọn biến thể...</option>
                {variants.map(variant => <option key={variant.id} value={variant.id}>{variant.productName} — {variant.name} (tồn {sellableStock(variant)})</option>)}
              </select></label>
              {selected && <div className="inventoryVariantCard">
                <b>{selected.productName}</b>
                <span>{selected.name} · {money(selected.price)}</span>
                <small>Tồn khả dụng: <b>{sellableStock(selected)}</b></small>
                {COMMERCIAL_LIVE && <small>Đang giữ trước bàn giao: {selected.reserved_stock_quantity ?? 'Chưa xác định'}</small>}
                {selected.daily_capacity != null && <small>Công suất tham chiếu (cần lưu lịch ngày): {selected.daily_capacity}</small>}
              </div>}
              {COMMERCIAL_LIVE&&selected&&<SellerAvailabilityCalendar key={selected.id} variant={selected}/>}
              {notice && <p role="status">{notice}</p>}
              {COMMERCIAL_LIVE && selected && !selected.has_batches && selected.availability_type!=='SAME_DAY' && (
                directEdit?.id === selected.id ? <form className="batchCreate" onSubmit={saveDirectStock}>
                  <label>Tồn trực tiếp mới<input type="text" inputMode="numeric" required value={directEdit.value}
                    onChange={event => setDirectEdit({ ...directEdit, value: event.target.value })}/></label>
                  <button className="primary" disabled={busy}>Lưu tồn đã kiểm kê</button>
                  <button type="button" className="secondary" disabled={busy} onClick={() => setDirectEdit(null)}>Hủy</button>
                </form> : <button type="button" className="secondary" disabled={busy}
                  onClick={() => setDirectEdit({id:selected.id, expected:selected.stock_quantity, value:String(selected.stock_quantity)})}>Điều chỉnh tồn trực tiếp</button>
              )}
              {COMMERCIAL_LIVE && selected?.costing_managed && <p>SKU này cần phiếu nhập trong mục Nhà cung cấp và giá vốn.</p>}
              {COMMERCIAL_LIVE && selected && !selected.has_batches && selected.stock_quantity > 0 && <p>Đối chiếu tồn trực tiếp trước khi chuyển SKU sang quản lý theo lô.</p>}
              <form className="batchCreate" onSubmit={createBatch} aria-busy={saving}>
                <h3>Nhập lô mới</h3>
                <div className="formGrid">
                  <label>Mã lô<input value={batchForm.batch_code} onChange={e => setBatchForm({ ...batchForm, batch_code: e.target.value })} required maxLength={80} placeholder="VD: HONG-0410" /></label>
                  {selected?.availability_type==='SAME_DAY'&&<label>Ngày bán duy nhất<input type="date" min={businessDate()} max={batchForm.expires_at||undefined} value={batchForm.sale_date} onChange={e=>setBatchForm({...batchForm,sale_date:e.target.value})} required/></label>}
                  <label>Ngày hết hạn<input type="date" min={businessDate()} value={batchForm.expires_at} onChange={e => setBatchForm({ ...batchForm, expires_at: e.target.value })} required /></label>
                  <label>Số lượng<input type="text" inputMode="numeric" value={batchForm.quantity} onChange={e => setBatchForm({ ...batchForm, quantity: e.target.value })} required /></label>
                </div>
                <button className="primary saveBtn" disabled={busy || !selected || (COMMERCIAL_LIVE && (selected.costing_managed || !selected.has_batches && selected.stock_quantity > 0))}><Plus size={15} /> {saving ? 'Đang nhập...' : 'Nhập lô'}</button>
                {error && <div className="formError" role="alert">{error}</div>}
              </form>
            </div>
            <div className="inventoryBatches">
              <div className="subsectionHead">
                <div><b>Lịch sử lô hàng</b><small>{batches.length} lô · ưu tiên hạn gần hoặc ngày nhập theo chính sách lô.</small></div>
              </div>
              {batchError
                ? <div className="formError" role="alert"><span>{batchError}</span><button type="button" className="secondary smallBtn" onClick={() => loadBatches(variantId)}>Thử lại</button></div>
                : loadingBatches
                ? <div className="sellerLoading"><Loader2 size={18} className="addressInputSpin" /> Đang tải lô hàng...</div>
                : !variantId
                  ? <EmptyState icon={<Boxes size={26} />} title="Chưa chọn biến thể" text="Chọn một biến thể để xem và nhập lô hàng." />
                  : !batches.length
                    ? <EmptyState icon={<Boxes size={26} />} title="Chưa có lô hàng" text="Nhập lô đầu tiên để bắt đầu theo dõi hạn dùng và hao hụt." />
                    : <div className="batchCards">
                      {batches.map(batch => {
                        const left = daysLeft(batch.expires_at)
                        const tone = batch.status === 'ACTIVE' ? (left <= 2 ? 'isDanger' : left <= 5 ? 'isWarning' : 'isOk') : 'isMuted'
                        return <div key={batch.id} className={`batchCard ${tone}`}>
                          <div>
                            <b>{batch.batch_code}</b>
                            <small>{batch.sale_date&&<>Ngày bán: {batch.sale_date} · {batch.sale_date===businessDate()?'Đang trong ngày bán':batch.sale_date<businessDate()?'Đã đóng ngày bán':'Chưa đến ngày bán'} · </>}Hạn dùng: {batch.expires_at === '9999-12-31' ? 'Dài hạn' : batch.expires_at} · tồn vật lý <b>{batch.available_quantity}</b> · có thể bán <b>{batch.status==='ACTIVE'&&batch.expires_at>=businessDate()&&(!batch.sale_date||batch.sale_date===businessDate())?batch.available_quantity:0}</b> · tổng lô {batch.quantity} · hao hụt {batch.wasted_quantity}</small>
                            <span className={`pill ${tone}`}>{batch.status === 'ACTIVE' ? (left < 0 ? 'Đã hết hạn' : left === 0 ? 'Hết hạn hôm nay' : batch.expires_at === '9999-12-31' ? 'Dài hạn' : `Còn ${left} ngày`) : batch.status === 'WASTED' ? 'Đã hao hụt' : batch.status==='SALE_CLOSED'?'Đã đóng ngày bán':batch.status}</span>
                          </div>
                          {batch.status === 'ACTIVE' && batch.available_quantity > 0 && !selected?.costing_managed && <button type="button" className="ghostDanger smallBtn" onClick={() => wasteBatch(batch.id)} disabled={busy}>{wasting === batch.id ? 'Đang xử lý...' : 'Báo hao hụt'}</button>}
                        </div>
                      })}
                    </div>}
            </div>
          </div>
        </section>
      </>}
  </section>
}

const NEXT_STATUSES = { CONFIRMED: 'PREPARING', PREPARING: 'READY' }

function SellerCODReportForm({ order, onRefresh }) {
  const { storefrontMode, storefrontModeStatus } = useStore()
  const [outcome, setOutcome] = useState('COLLECTED')
  const expected = Number(order.subtotal || 0)
  const [amount, setAmount] = useState(String(expected))
  const [file, setFile] = useState(null)
  const [note, setNote] = useState('')
  const [preview, setPreview] = useState('')
  useEffect(() => {
    if (!file) return
    const url = URL.createObjectURL(file)
    setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [file])
  const pickEvidence = event => {
    const chosen = event.target.files?.[0]
    if (chosen && (!['image/jpeg', 'image/png', 'image/webp'].includes(chosen.type) || !chosen.size || chosen.size > 10 * 1024 * 1024)) {
      setError('Chọn ảnh JPEG, PNG hoặc WebP tối đa 10 MB.')
      setFile(null)
      event.target.value = ''
      return
    }
    setError('')
    setFile(chosen || null)
  }
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const report = order.cod_collection_report
  const legacy = report?.kind === 'LEGACY_COLLECTION'
  const statusLabel = { PENDING: 'Chờ Admin duyệt', APPROVED: 'Đã duyệt', REJECTED: 'Bị từ chối' }
  const parsedAmount = businessNumber(amount, { minimum: 0.01, maximum: expected, fractionDigits: 2, wholeDigits: 12 })

  const submit = async event => {
    event.preventDefault()
    setError(''); setNotice('')
    if (!file) { setError('Hãy đính kèm ảnh bằng chứng trước khi gửi.'); return }
    if (outcome === 'COLLECTED' && !parsedAmount) {
      setError('Nhập số tiền bằng chữ số, lớn hơn 0 và không vượt tiền hoa của kiện hàng.'); return
    }
    setBusy(true)
    try {
      await api.sellerReportCODCollection(order.id, file, {
        outcome,
        amount: outcome === 'NOT_COLLECTED' ? '0' : parsedAmount.text,
        note: note.trim(),
        reason_code: outcome === 'NOT_COLLECTED' ? 'OTHER' : parsedAmount.number === expected ? 'FULL_AMOUNT_COLLECTED' : 'PARTIAL_AMOUNT',
      })
      setNotice('Đã gửi báo cáo và bằng chứng cho Admin duyệt.')
      setFile(null)
      await onRefresh()
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  if (!recordActionAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus, order, 'can_report_cod')) return null
  if (order.payment_method !== 'COD' || !['ARRIVED_AT_SHOP', 'PICKED_UP', 'DRIVER_TO_CUSTOMER', 'ARRIVED_AT_CUSTOMER', 'DELIVERED', 'RETURN_PENDING', 'FAILED'].includes(order.delivery?.job?.status) || expected <= 0) return null
  return <section className="codReportCard">
    <b>{legacy ? 'Chứng từ thu hộ cũ' : 'Biên nhận tiền hoa từ tài xế'}</b>
    {!legacy && <p>Tiền hoa tài xế ứng cho shop: {money(expected)}. Đính kèm chứng từ giao nhận tại shop.</p>}
    {order.delivery?.job?.cod && <small>Tài xế ứng shop: {deliveryStatus(order.delivery.job.cod.advance_state) || 'Chưa báo'} · Thu từ khách: {deliveryStatus(order.delivery.job.cod.collection_state) || 'Chưa báo'}</small>}
    {report && <div role="status" className={report.status === 'REJECTED' ? 'formError' : 'formSuccess'}>
      Trạng thái: {statusLabel[report.status] || report.status} · {legacy ? 'Số tiền trên chứng từ cũ' : 'Shop báo đã nhận'}: {money(report.amount)}
      {report.review_reason ? <div>Lý do Admin: {report.review_reason}</div> : null}
      {report.note && <div>Ghi chú: {report.note}</div>}
      {report.evidence_url && <AuthorizedDeliveryPhoto url={report.evidence_url} alt="Chứng từ đã gửi" className="sellerCodEvidence"/>}
    </div>}
    {notice && <div className="formSuccess" role="status">{notice}</div>}
    {!order.delivery?.job?.cod?.return_reported && report?.status !== 'PENDING' && report?.status !== 'APPROVED' && <form onSubmit={submit}>
      {legacy && <p>Biên nhận mới ghi nhận riêng số tiền hoa tài xế ứng cho shop: {money(expected)}.</p>}
      <label>Kết quả ứng tiền<select value={outcome} onChange={e => setOutcome(e.target.value)}>
        <option value="COLLECTED">Đã nhận tiền hoa từ tài xế</option><option value="NOT_COLLECTED">Chưa nhận tiền ứng</option>
      </select></label>
      {outcome === 'COLLECTED' && <label>Số tiền shop thực nhận (VND)<input type="text" inputMode="decimal" maxLength={15} value={amount} onChange={e => setAmount(e.target.value)} required /></label>}
      {outcome === 'COLLECTED' && parsedAmount && <output>{money(parsedAmount.number)}</output>}
      <label>Ghi chú<textarea maxLength={300} value={note} onChange={event => setNote(event.target.value)}/></label>
      <label>Ảnh chứng từ<input type="file" accept="image/jpeg,image/png,image/webp" onChange={pickEvidence} required/></label>
      {file && preview && <img className="sellerCodEvidence" src={preview} alt="Xem trước ảnh chứng từ"/>}
      {error && <div className="formError" role="alert">{error}</div>}
      <button type="submit" className="secondary smallBtn" disabled={busy || !file}>{busy ? 'Đang gửi…' : report?.status === 'REJECTED' ? 'Gửi lại biên nhận' : 'Gửi biên nhận'}</button>
    </form>}
  </section>
}

function SellerOrderManager({ onRefresh, initialOrders = [], initialLoaded = false, pageLoading = false, onIncident }) {
  const { storefrontMode, storefrontModeStatus } = useStore()
  const [params, setParams] = useWorkspaceSearchParams()
  const filter = ['ALL','ACTIVE','OVERDUE','DONE'].includes(params.get('orders_filter')) ? params.get('orders_filter') : 'ALL'
  const query = params.get('orders_q') || ''
  const statusFilter = Object.hasOwn(statusLabels, params.get('orders_status')) ? params.get('orders_status') : 'ALL'
  const updateFilter = (key, value) => setParams(current => { const next = new URLSearchParams(current); if (!value || value === 'ALL') next.delete(key); else next.set(key, value); return next }, { replace: true })
  const setFilter = value => updateFilter('orders_filter', value)
  const setQuery = value => updateFilter('orders_q', value)
  const [orders, setOrders] = useState(initialOrders)
  const [hasLoaded, setHasLoaded] = useState(initialLoaded)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(null)
  const [notice, setNotice] = useState('')

  useEffect(() => {
    if (!initialLoaded) return
    setOrders(initialOrders)
    setHasLoaded(true)
  }, [initialLoaded, initialOrders])

  const isOverdueOrder = order => isSellerOrderOverdue(order)
  const summary = useMemo(() => summarizeSellerOrders(orders, hasLoaded), [orders, hasLoaded])

  const visible = useMemo(() => {
    const rows = filterOrderRows(orders, query, statusFilter)
    if (filter === 'ACTIVE') return rows.filter(isSellerOrderActive)
    if (filter === 'OVERDUE') return rows.filter(isOverdueOrder)
    if (filter === 'DONE') return rows.filter(order => !isSellerOrderActive(order))
    return rows
  }, [orders, filter, query, statusFilter])

  const advanceStatus = async order => {
    const next = NEXT_STATUSES[order.status]
    if (!next || !recordActionAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus, order, 'can_prepare')) return
    if (!window.confirm(`Chuyển đơn #${order.order_id} sang “${statusLabels[next]}”?`)) return
    setBusy(order.id); setError(''); setNotice('')
    try {
      await api.sellerStatus(order.id, next)
      setOrders(list => list.map(item => (item.id === order.id ? { ...item, status: next } : item)))
      setNotice(`Đơn #${order.order_id} đã chuyển sang ${statusLabels[next]}.`)
    } catch (err) { setError(err.message) }
    finally { setBusy(null) }
  }

  return <section className="dataCard productManager sellerOrderManager">
    <div className="orderManagerHeader">
      <div>
        <span className="eyebrow">VẬN HÀNH</span>
        <h2>Đơn hàng cần xử lý</h2>
        <p>Chuẩn bị đơn và đánh dấu sẵn sàng để đội giao hàng nhận việc.</p>
      </div>
      <button type="button" className="secondary smallBtn" onClick={onRefresh} disabled={pageLoading}><RefreshCw size={13} /> Làm mới</button>
    </div>
    {error && <div className="formError">{error}</div>}
    {notice && <div className="formSuccess" role="status"><CheckCircle2 size={14} /> {notice}</div>}
    <div className="sellerStatsGrid">
      <StatCard icon={<ShoppingBag size={17} />} label="Tổng đơn" value={summary?.total ?? '—'} tone="default" />
      <StatCard icon={<Truck size={17} />} label="Đang xử lý" value={summary?.active ?? '—'} tone="warning" />
      <StatCard icon={<AlertTriangle size={17} />} label="Trễ hạn" value={summary?.overdue ?? '—'} tone={summary?.overdue > 0 ? 'critical' : 'good'} />
      <StatCard icon={<Wallet size={17} />} label="Doanh thu dự kiến (VND)" value={summary ? money(summary.revenue) : '—'} hint={summary ? money(summary.settled) + " đã quyết toán" : ''} tone="good" />
    </div>
    <div className="sellerFilters">
      {[['ALL', 'Tất cả'], ['ACTIVE', 'Đang xử lý'], ['OVERDUE', 'Trễ hạn'], ['DONE', 'Đã kết thúc']].map(([value, label]) => <button key={value} type="button" className={filter === value ? 'active' : ''} onClick={() => setFilter(value)}>{label}</button>)}
    </div>
    <OrderFilter query={query} onQuery={setQuery} status={statusFilter} onStatus={value => updateFilter('orders_status', value)} statuses={Object.entries(statusLabels)} count={visible.length}/>
    {pageLoading && !hasLoaded
      ? <div className="sellerLoading"><Loader2 size={18} className="addressInputSpin" /> Đang tải đơn hàng...</div>
      : !hasLoaded
        ? <div className="sellerLoading" role="status">Chưa có dữ liệu đơn hàng đã tải thành công. Nhấn “Làm mới” để thử lại.</div>
        : !visible.length
        ? <EmptyState icon={<ShoppingBag size={26} />} title="Không có đơn nào" text="Khi khách đặt hoa, đơn hàng sẽ hiện ở đây để bạn xác nhận và giao." />
        : <div className="sellerOrderList">{visible.map(order => {
          const legacyBooking = order.delivery?.provider === 'GRABEXPRESS'
          const cutoff = order.delivery?.dispatch_cutoff
          const next = order.fulfillment_method === 'EXTERNAL' || legacyBooking || (cutoff && cutoff.state !== 'WARNING') || !recordActionAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus, order, 'can_prepare') ? null : NEXT_STATUSES[order.status]
          const overdue = isOverdueOrder(order)
          return <article key={order.id} className={`premiumOrderCard${overdue ? ' overdueOrder' : ''}`}>
            <div className="orderCardTop">
              <div>
                {COMMERCIAL_LIVE && order.delivery?.job
                  ? <button type="button" className="incidentLink" onClick={() => onIncident(order.id)}>{order.order_code || `#${order.order_id}`}</button>
                  : <span className="eyebrow">ĐƠN {order.order_code || `#${order.order_id}`}</span>}
                <small>Shop: {order.shop_name}</small>
                <h3>{order.customer_name}</h3>
                <small><CalendarClock size={11} /> Lịch mong muốn {order.requested_delivery_date} · {order.requested_time_slot}</small>
              </div>
              <div className="orderAmount">
                {order.settled_revenue != null
                  ? <><b>{money(order.settled_revenue)}</b><small>Đã quyết toán</small></>
                  : isSellerOrderActive(order) || order.status === 'DELIVERED'
                    ? <><b>{money(order.seller_payout)}</b><small>Dự kiến</small></>
                    : <small>Không đủ điều kiện nhận doanh thu</small>}
                <span className={`sellerStatusBadge ${statusTone(order.status)}`}>{statusLabels[order.status] || order.status}</span>
              </div>
            </div>
            {order.fulfillment_method === 'EXTERNAL' && <ExternalShipment parcelId={order.id} role="SELLER" items={order.items} onChange={onRefresh}/>}
            <DispatchCutoffNotice cutoff={cutoff} seller/>
            {overdue && (!cutoff || cutoff.state === 'WARNING') && <div className="overdueBanner"><AlertTriangle size={13} /> {overdueLabel(order)} · ưu tiên xử lý ngay.</div>}
            <div className="sellerOrderItems">
              {(order.items || []).map((item, index) => <div key={index} className="dataRow">
                <b>{item.quantity}×</b>
                <div><b>{item.product_name}</b><small>{item.variant_name}{item.option_summary ? ` · ${item.option_summary}` : ''}</small></div>
                <b>{money(item.line_total)}</b>
              </div>)}
            </div>
            <div className="premiumOrderFooter">
              <div className="deliverySummary">
                <b><MapPin size={12} /> {formatDeliveryAddress(order.shipping_address, order.shipping_district, order.shipping_city)}</b>
                <small>Khách: {maskPhone(order.customer_phone)} · Đơn: {money(order.subtotal)} · Hoa hồng: {money(order.commission_amount)}</small>
                {order.delivery && <small>Tài xế: {order.delivery.job?.driver?.full_name || (legacyBooking ? 'GrabExpress (lịch sử)' : 'Chưa phân công')} · {deliveryStatus(order.delivery.job?.status || order.delivery.status)}{isSellerOrderActive(order) && order.delivery.job?.driver?.current_lat != null ? ` · GPS ${Number(order.delivery.job.driver.current_lat).toFixed(4)}, ${Number(order.delivery.job.driver.current_lng).toFixed(4)}` : ''}</small>}
                {order.delivery?.job && <small>Phân công: {vietnamDateTime(order.delivery.job.assigned_at)} · Lấy hàng: {vietnamDateTime(order.delivery.job.picked_up_at)} · Giao: {vietnamDateTime(order.delivery.job.delivered_at)}</small>}
              </div>
              <div className="orderActions">
                {next && <button type="button" className="primary smallBtn" onClick={() => advanceStatus(order)} disabled={busy === order.id}>→ {statusLabels[next]}</button>}
              </div>
            </div>
            <OrderTimeline events={[["Tạo đơn", order.created_at], ["Phân công", order.delivery?.job?.assigned_at], ["Lấy hàng", order.delivery?.job?.picked_up_at], ["Giao thành công", order.delivery?.job?.delivered_at]]}/>
            {order.operations?.locked_reason && <p className="roleLockNotice">{order.operations.locked_reason} Chỉ tra cứu hồ sơ và bằng chứng.</p>}
            <SellerCODReportForm order={order} onRefresh={onRefresh} />
            {recordActionAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus, order, 'business_write_allowed') && <AdvanceReturn cod={order.delivery?.job?.cod} id={order.id} status={order.delivery?.job?.status} seller reload={onRefresh} />}
          </article>
        })}</div>}
  </section>
}

function useSellerInsights(enabled, active) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const failures = useRef(0)

  const load = useCallback(async soft => {
    soft ? setRefreshing(true) : setLoading(true)
    try {
      setData(await api.sellerAiInsights())
      setError('')
      failures.current = 0
    } catch (err) {
      failures.current += 1
      if (failures.current < 3 || !soft) setError(err.message)
    } finally {
      soft ? setRefreshing(false) : setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!enabled || !active) return undefined
    load(false)
    const id = window.setInterval(() => load(true), 60000)
    return () => window.clearInterval(id)
  }, [enabled, active, load])

  return { data, error, loading, refreshing, refresh: () => load(true) }
}

function timeAgo(value) {
  if (!value) return ''
  const then = new Date(value).getTime()
  if (Number.isNaN(then)) return ''
  const diff = Date.now() - then
  if (diff < 60000) return 'vừa cập nhật'
  const minutes = Math.floor(diff / 60000)
  if (minutes < 60) return `${minutes} phút trước`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} giờ trước`
  return new Date(then).toLocaleDateString('vi-VN')
}

function SellerAICopilot({ insights, refreshing, onRefresh, onNavigate }) {
  const [filter, setFilter] = useState('ALL')
  const data = insights?.data
  const recs = data?.recommendations || []
  const visible = filter === 'ALL' ? recs : recs.filter(r => r.severity === filter)
  const updated = data?.generated_at ? timeAgo(data.generated_at) : ''

  return <section className="dataCard aiCopilotShell">
    <div className="aiCopilotHead">
      <div>
        <span className="eyebrow"><Sparkles size={12} /> AI COPILOT</span>
        <h2>Trợ lý kinh doanh cho shop</h2>
        <p>{data?.summary || 'AI phân tích đơn hàng, tồn kho và hồ sơ shop để đề xuất việc cần làm.'}</p>
      </div>
      <button type="button" className="secondary smallBtn" onClick={onRefresh} disabled={refreshing}>
        <RefreshCw size={13} className={refreshing ? 'addressInputSpin' : ''} /> {refreshing ? 'Đang cập nhật...' : 'Cập nhật ngay'}
      </button>
    </div>
    <div className="aiCopilotMeta">
      <span className="liveDot" aria-hidden="true" />
      <small>Tự động làm mới mỗi 60 giây{updated ? ` · ${updated}` : ''}</small>
    </div>
    {insights?.loading
      ? <div className="sellerLoading"><Loader2 size={18} className="addressInputSpin" /> AI đang phân tích dữ liệu shop...</div>
      : insights?.error
        ? <div className="formError">{insights.error}</div>
        : <>
          <div className="sellerFilters">
            {[['ALL', 'Tất cả'], ['critical', 'Khẩn cấp'], ['warning', 'Cần chú ý'], ['opportunity', 'Cơ hội']].map(([value, label]) => {
              const count = value === 'ALL' ? recs.length : recs.filter(r => r.severity === value).length
              return <button key={value} type="button" className={filter === value ? 'active' : ''} onClick={() => setFilter(value)}>{label} · {count}</button>
            })}
          </div>
          {!visible.length
            ? <div className="sellerEmpty"><CheckCircle2 size={22} /><b>Không có gợi ý nào</b><span>Mọi thứ đang vận hành tốt trong nhóm này.</span></div>
            : <div className="aiRecList">{visible.map(rec => {
              const meta = SEVERITY[rec.severity] || SEVERITY.info
              return <article key={rec.id} className={`aiRecCard ${meta.tone}`}>
                <span className="aiRecIcon">{meta.icon}</span>
                <div className="aiRecBody">
                  <div className="aiRecTop"><b>{rec.title}</b><span className="aiRecTag">{meta.label}</span></div>
                  <p>{rec.detail}</p>
                </div>
                {rec.action_tab && <button type="button" className="secondary smallBtn aiRecAction" onClick={() => onNavigate(rec.action_tab === 'messages' ? '/messages' : `/seller?tab=${rec.action_tab}${rec.parcel_id ? '&incident=' + rec.parcel_id : ''}`)}>
                  {rec.action_label || 'Xem'} <ChevronRight size={13} />
                </button>}
              </article>
            })}</div>}
        </>}
  </section>
}

function MiniBars({ data }) {
  const rows = (data || []).slice(-7)
  const max = Math.max(...rows.map(r => Number(r.revenue || 0)), 1)
  if (!rows.length) return <div className="miniBarsEmpty">Chưa có doanh thu 7 ngày gần nhất.</div>
  return <div className="miniBars">
    {rows.map(row => <div key={row.date} className="miniBar" title={`${row.date}: ${money(row.revenue)}`}>
      <span className="miniBarValue">{compactMoney(row.revenue)}</span>
      <div className="miniBarTrack"><div className="miniBarFill" style={{ height: `${(Number(row.revenue || 0) / max) * 100}%` }} /></div>
      <small>{row.date.slice(5)}</small>
    </div>)}
  </div>
}

export default function SellerDashboard() {
  const { user } = useStore()
  const [searchParams, setSearchParams] = useWorkspaceSearchParams()
  const requestedTab = searchParams.get('tab')
  const tab = TABS.find(item => item.key === requestedTab)?.key ?? 'overview'
  const incidentQueue = useIncidentQueue(COMMERCIAL_LIVE && !!user && tab === 'incidents')
  const incidentParcel = Number(searchParams.get('incident')) || null
  const openIncident = id => setSearchParams(current => {
    const next = new URLSearchParams(current)
    next.set('tab', 'orders')
    if (id) next.set('incident', String(id)); else next.delete('incident')
    return next
  })
  const [shop, setShop] = useState(null)
  const [needsShop, setNeedsShop] = useState(false)
  const [products, setProducts] = useState([])
  const [orders, setOrders] = useState([])
  const [loading, setLoading] = useState(true)
  const [loaded, setLoaded] = useState(false)
  const [ordersLoaded, setOrdersLoaded] = useState(false)
  const [feedErrors, setFeedErrors] = useState({})
  const [error, setError] = useState('')
  const loadInFlight = useRef(null)
  const insights = useSellerInsights(Boolean(user), ['overview', 'copilot'].includes(tab))

  const load = useCallback(() => {
    if (loadInFlight.current) return loadInFlight.current
    setLoading(true); setError('')
    const request = api.sellerShop().then(async sellerShop => {
      if (!sellerShop?.id) throw new Error('Hồ sơ cửa hàng không hợp lệ.')
      setShop(sellerShop)
      setNeedsShop(false)
      const getList = async (fetch, accept) => {
        const rows = await fetch()
        if (!Array.isArray(rows)) throw new Error('Phản hồi không hợp lệ.')
        accept(rows)
      }
      const [catalog, sales] = await Promise.allSettled([
        getList(api.sellerProducts, rows => { setProducts(rows); setLoaded(true) }),
        getList(api.sellerOrders, rows => { setOrders(rows); setOrdersLoaded(true) }),
      ])
      setFeedErrors({ products: catalog.status === 'rejected', orders: sales.status === 'rejected' })
    }).catch(err => {
      if (err.status === 404 && ['Shop chưa được tạo', 'Không tìm thấy shop thuộc tài khoản của bạn'].includes(err.message)) {
        setShop(null); setNeedsShop(true); setLoaded(false)
        return
      }
      setError(err.status === 401 ? 'Phiên đăng nhập đã hết hạn.' : err.status === 403
        ? 'Tài khoản không có quyền truy cập cửa hàng.' : 'Chưa tải được dữ liệu cửa hàng.')
    }).finally(() => { setLoading(false); loadInFlight.current = null })
    loadInFlight.current = request
    return request
  }, [])

  useEffect(() => { if (user) load() }, [user, load])
  useEffect(() => {
    if (!COMMERCIAL_LIVE || !user || tab !== 'orders' || !ordersLoaded || needsShop) return undefined
    let active = true
    let pending = false
    const timer = window.setInterval(async () => {
      if (document.hidden || pending || loadInFlight.current) return
      pending = true
      try {
        const rows = await api.sellerOrders()
        if (active && !loadInFlight.current && Array.isArray(rows)) {
          setOrders(rows)
          setFeedErrors(errors => ({ ...errors, orders: false }))
        }
      } catch {
        if (active) setFeedErrors(errors => ({ ...errors, orders: true }))
      } finally {
        pending = false
      }
    }, 30000)
    return () => { active = false; window.clearInterval(timer) }
  }, [user, tab, ordersLoaded, needsShop])
  const setTab = (key, options) => setSearchParams(current => workspaceParams(current, key), options)


  const financeSnapshot = sellerFinanceSnapshot(orders, ordersLoaded)
  const orderSummary = summarizeSellerOrders(orders, ordersLoaded)
  const pendingIncidents = incidentQueue.rows == null ? null : incidentQueue.rows.filter(row => row.pending).length
  const metrics = insights.data?.metrics

  if (!user) return <main className="page sellerDashboard"><div className="empty"><div>🏪</div><h2>Đăng nhập để quản lý shop</h2><p>Kênh người bán chỉ dành cho tài khoản seller.</p><Link className="primary" to="/login">Đăng nhập</Link></div></main>

  return <main className={`page sellerDashboard sellerCenter roleWorkspace${tab === 'overview' ? '' : ' sellerWorkTab'}`}>
    <div className="sellerHero">
      <div>
        <span className="eyebrow">TRUNG TÂM NGƯỜI BÁN</span>
        <h1>{shop?.name || 'Shop của bạn'}</h1>
        <p>
          {shop?.city || ''}{shop?.district ? ` · ${shop.district}` : ''}
          {shop?.status ? ` · ${shop.status === 'ACTIVE' ? 'Đang hoạt động' : shop.status}` : ''}
        </p>
        {shop?.code && <span className="sellerCodeBadge">Mã shop: {shop.code}</span>}
      </div>
      <div className="sellerHeroActions">
        <Link className="secondary" to="/messages"><MessageCircle size={15} /> Hộp thư</Link>
        <button type="button" className="ghostLight" onClick={() => { load(); insights.refresh() }}><RefreshCw size={15} /> Làm mới</button>
      </div>
    </div>
    <div className="roleWorkGrid">
    <WorkspaceNav groups={SELLER_GROUPS} tab={tab} onChange={setTab} role="seller" counts={{ incidents: pendingIncidents }}/>
    <div className="workDashboardMain roleMain" id="seller-workspace-panel" role="tabpanel" aria-labelledby={`seller-tab-${tab}`} tabIndex={0}>
    <WorkspaceHeading groups={SELLER_GROUPS} tab={tab}/>
    {(tab === 'products' || tab === 'inventory') && feedErrors.products && <p className="formError" role="alert">
      Chưa tải được danh mục mới nhất. <button type="button" className="secondary" onClick={load}>Thử lại danh mục</button>
    </p>}
    {tab === 'orders' && feedErrors.orders && <p className="formError" role="alert">
      Chưa tải được đơn hàng mới nhất. <button type="button" className="secondary" onClick={load}>Thử lại đơn hàng</button>
    </p>}
    {error && <div className="formError sellerPageError" role="alert"><span>{error}</span><button type="button" className="secondary smallBtn" onClick={load}>Thử lại</button></div>}
    {needsShop && tab !== 'shop' && tab !== 'settings' && <section className="dataCard"><h2>Tạo cửa hàng để bắt đầu</h2><button type="button" className="primary" onClick={() => setTab('shop')}>Khởi tạo cửa hàng</button></section>}
    {tab === 'overview' && !needsShop && <>
      {loading && !loaded && <p role="status">Đang tải dữ liệu cửa hàng…</p>}
      {(feedErrors.products || feedErrors.orders || insights.error) && <p className="roleLockNotice" role="alert">Một số số liệu chưa tải được hoặc đang thuộc lần tải trước. <button type="button" className="secondary" onClick={() => { load(); insights.refresh() }}>Thử lại dữ liệu</button></p>}
      <div className="roleMetrics">
        <WorkspaceMetric label="Doanh thu dự kiến" value={financeSnapshot.expected == null ? null : money(financeSnapshot.expected)} unit="VND" period="Toàn bộ đơn đã tải" source="Đơn hàng của shop / seller_payout" definition="Khoản dự kiến của đơn đang xử lý hoặc đã giao chưa quyết toán, loại đơn đã hoàn tiền. Đây chưa phải tiền đã ghi nhận quyết toán." onClick={() => setTab('finance')}/>
        <WorkspaceMetric label="Đã quyết toán" value={financeSnapshot.settled == null ? null : money(financeSnapshot.settled)} unit="VND" period="Toàn bộ đơn đã tải" source="Đơn hàng của shop / settled_revenue" definition="Chỉ cộng khoản quyết toán được Backend trả về cho từng đơn. Không suy ra từ trạng thái giao hàng hoặc số dư ví." onClick={() => setTab('finance')}/>
        <WorkspaceMetric label="Cần đối soát" value={financeSnapshot.unresolved} unit="Đơn" period="Trạng thái hiện tại" source="Đơn hàng của shop" definition="Đơn đã giao còn nằm trong khoản dự kiến và chưa có settled_revenue; cần mở hồ sơ để xác định nghĩa vụ." onClick={() => setTab('finance')}/>
        <WorkspaceMetric label="Đơn đang xử lý" value={orderSummary?.active} unit="Đơn" period="Trạng thái hiện tại" source="Đơn hàng của shop / trạng thái đơn và chuyến" definition="Đơn chưa thuộc trạng thái kết thúc theo hợp đồng vận hành." onClick={() => setSearchParams({ tab:'orders', orders_filter:'ACTIVE' })}/>
        <WorkspaceMetric label="Sản phẩm trong danh mục" value={loaded ? products.length : null} unit="Sản phẩm" period="Lần tải hiện tại" source="Danh mục Seller" definition="Số sản phẩm Backend trả về cho shop, gồm cả sản phẩm đang ẩn; không đồng nghĩa tất cả đều đang bán." onClick={() => setTab('products')}/>
        <WorkspaceMetric label="Sản phẩm hết hàng" value={metrics?.out_of_stock_count} unit="Sản phẩm" period="Ảnh chụp insights hiện tại" source="Seller insights / out_of_stock_count" definition="Theo tính khả dụng được Backend tổng hợp. Chọn Tồn kho để kiểm tra từng biến thể và lô." onClick={() => setTab('inventory')}/>
      </div>
      <PriorityWork note="Số liệu phản ánh dữ liệu đã tải; khoản tiền dự kiến và quyết toán được tách riêng." items={[
        { label:'Đơn trễ hạn', count:orderSummary?.overdue, text:'Xem hạn giao và bước xử lý của từng đơn.', onClick:() => setSearchParams({tab:'orders',orders_filter:'OVERDUE'}) },
        { label:'Đơn đang xử lý', count:orderSummary?.active, text:'Chuẩn bị hàng, theo dõi bàn giao và cập nhật trạng thái.', onClick:() => setSearchParams({tab:'orders',orders_filter:'ACTIVE'}) },
        ...(COMMERCIAL_LIVE ? [{label:'Sự cố cần tiếp nhận',count:pendingIncidents,text:'Mở hồ sơ để xác minh nguyên nhân và vai trò xử lý.',onClick:() => setTab('incidents')}] : []),
        { label:'Đã giao cần đối soát', count:financeSnapshot.unresolved, text:'Đối chiếu doanh thu và nghĩa vụ trong workspace Tài chính.', onClick:() => setTab('finance') },
      ]}/>
      <section className="roleCard"><header><div><span className="roleEyebrow">CỬA HÀNG</span><h3>Đi tới công việc</h3></div></header><div className="quickLinks">
        <button type="button" onClick={() => setTab('inventory')}><Boxes size={15}/> Kiểm tra tồn kho và lô hàng <ChevronRight size={14}/></button>
        <button type="button" onClick={() => setTab('products')}><Package size={15}/> Quản lý sản phẩm và biến thể <ChevronRight size={14}/></button>
        <button type="button" onClick={() => setTab('copilot')}><Sparkles size={15}/> Xem cảnh báo AI Copilot <ChevronRight size={14}/></button>
        <Link to="/messages"><MessageCircle size={15}/> Trả lời khách <ChevronRight size={14}/></Link>
      </div></section>
    </>}
    {tab === 'copilot' && !needsShop && <>
      <div className="roleMetrics">
        <WorkspaceMetric label={COMMERCIAL_LIVE ? 'Doanh thu đã đối soát' : 'Doanh thu ước tính'} value={metrics?.revenue == null ? null : money(metrics.revenue)} unit="VND" period="Toàn bộ lịch sử trong insights" source="Seller insights / revenue" definition={COMMERCIAL_LIVE ? 'Tổng seller_net từ các quyết toán mà Backend tổng hợp cho Seller; không đồng nghĩa số dư hiện có trong ví.' : 'Tổng seller_payout được hệ thống Academic tổng hợp theo trạng thái đơn.'}/>
        <WorkspaceMetric label="Tỷ lệ giao thành công" value={metrics?.delivery_rate == null ? null : `${metrics.delivery_rate.toLocaleString('vi-VN')}%`} unit="Phần trăm" period="Toàn bộ kết quả giao trong insights" source="Seller insights / delivery_rate" definition={COMMERCIAL_LIVE ? "Số kiện đã giao chia cho tổng kiện đã giao, giao thất bại, hết hạn hoặc đã trả hàng; không gồm kiện đang giao hay đã hủy. Đây không phải tỷ lệ đúng hạn SLA." : "Số đơn đã giao chia cho tổng số đơn trong Seller insights của môi trường Academic."}/>
        <WorkspaceMetric label="Tỷ lệ hủy" value={metrics?.cancellation_rate == null ? null : `${metrics.cancellation_rate.toLocaleString('vi-VN')}%`} unit="Phần trăm" period="Toàn bộ đơn trong insights" source="Seller insights / cancellation_rate" definition="Tỷ lệ đơn có trạng thái hủy trên tổng số đơn trong tập dữ liệu của Seller insights."/>
      </div>
      <SellerAICopilot insights={insights} refreshing={insights.refreshing} onRefresh={insights.refresh} onNavigate={path => window.location.assign(path)}/>
      <section className="roleCard"><header><div><span className="roleEyebrow">7 NGÀY GẦN ĐÂY · VND</span><h3>{COMMERCIAL_LIVE ? 'Doanh thu đã đối soát' : 'Doanh thu ước tính'}</h3></div></header>
        <p className="roleMuted">Nguồn: Seller insights / revenue_7d. Mỗi cột theo ngày; chỉ đọc số liệu Backend trả về.</p><MiniBars data={insights.data?.revenue_7d}/>
      </section>
    </>}
    {tab === 'shop' && (shop || needsShop
      ? <><ShopForm shop={shop} onSaved={savedShop => { setShop(savedShop); setNeedsShop(false); load() }} />
        {shop && <ShopDecorEditor shop={shop} products={products} onSaved={setShop} />}
        {shop && <SellerDeliveryClosures key={shop.id} shop={shop} />}
        {shop && <SellerPackingProfiles products={products} />}</>
      : loading && <div className="sellerLoading" role="status">Đang tải hồ sơ cửa hàng…</div>)}
    {tab === 'settings' && <SellerSettings user={user} />}
    {tab === 'finance' && <SellerFinance />}
    {tab === 'crm' && COMMERCIAL_LIVE && !needsShop && <CRMWorkspace role="SELLER" />}
    {tab === 'products' && (loading && !loaded
      ? <div className="sellerLoading"><Loader2 size={18} className="addressInputSpin" /> Đang tải sản phẩm...</div>
      : loaded && !feedErrors.products && <ProductManager products={products} onReload={load} startCreating={searchParams.get('action') === 'add'} onCloseAdd={searchParams.has('action') ? () => setSearchParams({ tab: 'products' }, { replace: true }) : undefined} />)}
    {tab === 'vouchers' && COMMERCIAL_LIVE && <VoucherWorkspace role="SELLER" sellerShop={shop} sellerProducts={products} sellerCatalogReady={loaded && !feedErrors.products} />}
    {tab === 'inventory' && (loading && !loaded
      ? <div className="sellerLoading"><Loader2 size={18} className="addressInputSpin" /> Đang tải tồn kho...</div>
      : loaded && !feedErrors.products && <><InventoryBatchManager products={products} onReload={load} onAddProduct={() => setSearchParams({ tab: 'products', action: 'add' })} />
          {COMMERCIAL_LIVE && shop?.id && <><InventoryCosting key={shop.id} shopId={shop.id} products={products}/><SellerExternalTariffs shopId={shop.id} products={products}/></>}</>)}
    {tab === 'incidents' && !needsShop && <IncidentQueue queue={incidentQueue}/>}
    {tab === 'orders' && !needsShop && <SellerOrderManager onRefresh={load} initialOrders={orders} initialLoaded={ordersLoaded} pageLoading={loading} onIncident={openIncident} />}
    {tab === 'orders' && incidentParcel != null && <DeliveryIncident key={incidentParcel} parcelId={incidentParcel} onClose={() => openIncident(null)} onChange={incidentQueue.load}/>}
    </div>
    </div>
  </main>
}
