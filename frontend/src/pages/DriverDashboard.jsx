import { vietnamDateTime } from '../utils/vietnamTime'
import { formatDeliveryAddress } from '../utils/deliveryAddress'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Bike, Camera, CheckCircle2, Clock3, Image, MapPin, PackageCheck,
  Power, RefreshCw, Wallet, AlertCircle, Navigation, Trash2, Upload,
  Store, User, Phone, Ruler, DollarSign, ChevronRight,
  History, LayoutDashboard, Briefcase, ShieldCheck
} from 'lucide-react'
import { COMMERCIAL_LIVE, api } from '../services/api'
import { deliveryMethodLabel } from '../utils/deliveryMethod'
import { vehicleTypeLabel } from '../utils/vehicleType'
import { maskPhone } from '../utils/privacy'
import AuthorizedDeliveryPhoto from '../components/AuthorizedDeliveryPhoto'
import { driverCashStep } from '../utils/codHandoff'
import AdvanceReturn from '../components/AdvanceReturn'
import DeliveryReceipt from '../components/DeliveryReceipt'
import { DriverWallet } from './SellerFinance'
import '../premium-driver.css'
import '../premium-driver-photo.css'

/* ── helpers ───────────────────────────────────────────────────── */
const money = v => `${Number(v || 0).toLocaleString('vi-VN')}đ`
const MIN_DELIVERY_DISTANCE_METERS = 1000
const DEFAULT_PHOTO_LIMIT = 5
const resultUncertain = error => !error.status || error.status >= 500 || error.status === 408
const driverReadError = error => error.status === 401 ? 'Phiên đăng nhập đã hết hạn.'
  : error.status === 403 ? 'Tài khoản không có quyền hoặc đã bị khóa.'
    : !navigator.onLine ? 'Thiết bị đang mất kết nối.' : 'Không tải được dữ liệu từ máy chủ.'
const locateDriver = () => new Promise((resolve, reject) => {
  if (!navigator.geolocation) return reject(new Error('Trình duyệt không hỗ trợ GPS.'))
  navigator.geolocation.getCurrentPosition(position => {
    const { latitude, longitude } = position.coords
    if (!Number.isFinite(latitude) || !Number.isFinite(longitude)
      || latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) {
      reject(new Error('Thiết bị trả về tọa độ GPS không hợp lệ.'))
      return
    }
    resolve({ latitude, longitude })
  }, error => reject(new Error(error.code === 1
    ? 'Chưa cấp quyền vị trí. Hãy bật GPS và cho phép trình duyệt truy cập vị trí.'
    : error.code === 3 ? 'Yêu cầu GPS hết thời gian chờ. Hãy thử lại.' : 'Không lấy được vị trí GPS hiện tại.')),
  { enableHighAccuracy: true, maximumAge: 0, timeout: 15000 })
})

const distanceToPointMeters = (coordinates, pointLatitude, pointLongitude) => {
  if (pointLatitude == null || pointLongitude == null) return null
  const latitude = Number(pointLatitude)
  const longitude = Number(pointLongitude)
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return null
  const radians = value => value * Math.PI / 180
  const dLat = radians(latitude - coordinates.latitude)
  const dLon = radians(longitude - coordinates.longitude)
  const hav = Math.sin(dLat / 2) ** 2 + Math.cos(radians(coordinates.latitude))
    * Math.cos(radians(latitude)) * Math.sin(dLon / 2) ** 2
  return 2 * 6371008.8 * Math.asin(Math.sqrt(Math.min(1, hav)))
}

const STATUS_LABELS = {
  CREATED: 'Mới tạo',
  SEARCHING_DRIVER: 'Đang tìm tài xế',
  DRIVER_ASSIGNED: 'Chờ tài xế nhận',
  DRIVER_ACCEPTED: 'Đã nhận đơn',
  DRIVER_TO_SHOP: 'Đang tới shop',
  ARRIVED_AT_SHOP: 'Đã đến cửa hàng',
  PICKED_UP: 'Đã lấy hàng',
  DRIVER_TO_CUSTOMER: 'Đang giao tới khách',
  ARRIVED_AT_CUSTOMER: 'Đã đến nơi',
  RETURN_PENDING: 'Đang trả hoa về shop',
  DELIVERED: 'Đã giao',
  CANCELLED: 'Đã hủy',
  FAILED: 'Giao thất bại',
  EXPIRED: 'Hết thời gian',
}

/** Map a job status → pill variant */
function statusVariant(s) {
  if (s === 'DELIVERED') return 'delivered'
  if (['DRIVER_TO_SHOP', 'ARRIVED_AT_SHOP', 'PICKED_UP', 'DRIVER_TO_CUSTOMER', 'ARRIVED_AT_CUSTOMER', 'RETURN_PENDING', 'DRIVER_ACCEPTED'].includes(s)) return 'active'
  if (['DRIVER_ASSIGNED', 'CREATED', 'SEARCHING_DRIVER'].includes(s)) return 'pending'
  if (['FAILED', 'EXPIRED', 'CANCELLED'].includes(s)) return 'failed'
  return 'default'
}

/** 3-step progress mapping */
function progressStep(status) {
  const steps = [
    { key: 'pickup',   label: 'Lấy hàng',  doneStatuses: ['PICKED_UP','DRIVER_TO_CUSTOMER','ARRIVED_AT_CUSTOMER','DELIVERED'] },
    { key: 'deliver',  label: 'Đang giao',  doneStatuses: ['ARRIVED_AT_CUSTOMER','DELIVERED'] },
    { key: 'done',     label: 'Đã giao',    doneStatuses: ['DELIVERED'] },
  ]
  const activeIdx =
    ['DRIVER_TO_SHOP','ARRIVED_AT_SHOP'].includes(status) ? 0 :
    ['PICKED_UP','DRIVER_TO_CUSTOMER'].includes(status) ? 1 :
    status === 'ARRIVED_AT_CUSTOMER' ? 2 :
    status === 'DELIVERED' ? 3 : -1
  return { steps, activeIdx }
}

/* ── Photo Upload Panel (replaces OTP) ──────────────────────────── */
function PhotoUploadPanel({ job, onCompleted, busy, setBusy, setError, mode = 'delivery' }) {
  const [otp, setOtp] = useState('')
  const jobId = job.id
  const [photos, setPhotos] = useState([])   // { id, url, name, uploading, error }
  const [readingPhotos, setReadingPhotos] = useState(true)
  const [completing, setCompleting] = useState(false)
  const [failedReason, setFailedReason] = useState('RECIPIENT_UNAVAILABLE')
  const [contactOutcome, setContactOutcome] = useState('CONTACTED')
  const [gpsStatus, setGpsStatus] = useState(mode !== 'delivery' ? 'GPS không bắt buộc cho bước này.' : 'Đang kiểm tra GPS…')
  const [gpsReady, setGpsReady] = useState(false)
  const fileRef = useRef(null)
  const uploading = useRef(false)
  const gpsRequest = useRef(null)
  const previewUrls = useRef(new Set())
  const [photoRefresh, setPhotoRefresh] = useState(0)
  const [photoReadError, setPhotoReadError] = useState(false)
  const [photoReview, setPhotoReview] = useState(false)
  const [maxPhotos, setMaxPhotos] = useState(DEFAULT_PHOTO_LIMIT)
  useEffect(() => {
    const urls = previewUrls.current
    return () => { for (const url of urls) URL.revokeObjectURL(url); urls.clear() }
  }, [])
  const MIN = mode === 'failed_call' || mode === 'return' ? 1 : 2
  const phase = ({ pickup: 'PICKUP', delivery: 'DELIVERY', failed_call: 'FAILED_CALL', return: 'RETURN_TO_SHOP' })[mode]

  const radius = job.delivery?.photo_radius_meters
  const useRecipient = radius != null
  const point = useRecipient ? job.delivery : job.delivery?.shop
  const latitude = point?.latitude
  const longitude = point?.longitude

  const updateGpsStatus = useCallback(async () => {
    let coordinates
    try {
      coordinates = await locateDriver()
    } catch (err) {
      setGpsReady(false)
      setGpsStatus(err.message)
      throw err
    }
    const distance = distanceToPointMeters(coordinates, latitude, longitude)
    let ready = false
    if (distance == null) {
      setGpsReady(false)
      setGpsStatus(useRecipient ? 'Đơn thiếu tọa độ điểm giao. Hãy liên hệ điều phối.' : 'Shop chưa có tọa độ hợp lệ.')
    } else if (useRecipient) {
      ready = distance <= radius
      const meters = Math.round(distance).toLocaleString('vi-VN')
      setGpsReady(ready)
      setGpsStatus(ready
        ? `Đã xác nhận GPS tại điểm giao (cách ${meters} m).`
        : `GPS cách điểm giao ${meters} m. Hãy đến trong phạm vi ${radius} m rồi cập nhật GPS.`)
    } else {
      ready = distance >= MIN_DELIVERY_DISTANCE_METERS
      const kilometers = (distance / 1000).toFixed(2)
      setGpsReady(ready)
      setGpsStatus(ready
        ? `Đủ khoảng cách tới điểm lấy hàng (${kilometers} km).`
        : `Cần di chuyển xa điểm lấy hàng ít nhất 1 km (hiện tại ${kilometers} km).`)
    }
    return { coordinates, ready }
  }, [latitude, longitude, radius, useRecipient])

  useEffect(() => {
    if (mode !== 'delivery') return undefined
    const refresh = () => {
      if (gpsRequest.current) return
      gpsRequest.current = updateGpsStatus().catch(() => {}).finally(() => { gpsRequest.current = null })
    }
    refresh()
    const timer = window.setInterval(refresh, 20000)
    return () => window.clearInterval(timer)
  }, [jobId, mode, updateGpsStatus])

  useEffect(() => {
    let active = true
    setReadingPhotos(true)
    setPhotoReadError(false)
    api.driverGetPhotos(jobId).then(result => {
      if (!active) return
      const existing = (result?.photos || []).filter(photo => photo.phase === phase).map(photo => ({
        id: photo.id,
        url: photo.url,
        name: photo.original_filename || 'Ảnh bằng chứng',
        uploading: false,
        error: photo.available === false ? 'Ảnh chứng từ không khả dụng.' : null,
      }))
      setPhotos(existing)
      setMaxPhotos(result?.max_per_phase ?? DEFAULT_PHOTO_LIMIT)
      if (photoRefresh) setPhotoReview(false)
    }).catch(() => { if (active) setPhotoReadError(true) })
      .finally(() => { if (active) setReadingPhotos(false) })
    return () => { active = false }
  }, [jobId, phase, photoRefresh])

  const handleFiles = async files => {
    if (uploading.current || busy || readingPhotos || photoReview || photoReadError) return
    const list = Array.from(files)
    if (!list.length) return
    if (list.length > maxPhotos - photos.length) {
      setError('Mỗi bước được gửi tối đa ' + maxPhotos + ' ảnh.')
      return
    }
    uploading.current = true
    setBusy(true)
    setError('')
    try {
      for (const file of list) {
        if (!['image/jpeg', 'image/jpg', 'image/png', 'image/webp'].includes(file.type) || !file.size || file.size > 10 * 1024 * 1024) {
          setError('Chọn ảnh JPG, PNG hoặc WebP có dữ liệu, tối đa 10 MB.')
          continue
        }
        let coordinates
        if (mode === 'delivery') {
          const fix = await updateGpsStatus().catch(() => null)
          if (!fix?.ready) return
          coordinates = fix.coordinates
        }
        const key = crypto.randomUUID()
        const preview = URL.createObjectURL(file)
        previewUrls.current.add(preview)
        setPhotos(rows => [...rows, { id: key, url: preview, name: file.name, uploading: true }])
        try {
          const result = await api.driverUploadPhoto(jobId, file, { ...coordinates, phase }, key)
          setPhotos(rows => rows.map(photo => photo.id === key
            ? { id: result.id, url: result.url, name: file.name } : photo))
        } catch (error) {
          setPhotos(rows => rows.filter(photo => photo.id !== key))
          if (resultUncertain(error)) {
            setPhotoReview(true)
            setError('Chưa rõ kết quả tải ảnh. Hãy tải lại danh sách ảnh để xác nhận.')
            return
          }
          setError(error.message)
        } finally {
          URL.revokeObjectURL(preview)
          previewUrls.current.delete(preview)
        }
      }
    } finally {
      uploading.current = false
      setBusy(false)
    }
  }

  const handleDelete = async photo => {
    if (uploading.current || busy || photoReview || photoReadError) return
    uploading.current = true
    setBusy(true)
    try {
      await api.driverDeletePhoto(jobId, photo.id)
      setPhotos(rows => rows.filter(row => row.id !== photo.id))
      setError('')
    } catch (error) {
      if (resultUncertain(error)) setPhotoReview(true)
      setError(resultUncertain(error) ? 'Chưa rõ kết quả xóa. Hãy tải lại danh sách ảnh.' : error.message)
    } finally {
      uploading.current = false
      setBusy(false)
    }
  }

  const handleComplete = async () => {
    if (!canComplete || uploading.current) return
    uploading.current = true
    setCompleting(true)
    try {
      if (mode === 'failed_call') {
        await onCompleted({ reason_code: failedReason, contact_outcome: contactOutcome })
      } else if (mode === 'delivery') {
        const fix = await updateGpsStatus().catch(() => null)
        if (fix?.ready) await onCompleted({ ...fix.coordinates, ...(COMMERCIAL_LIVE ? { otp } : {}) })
      } else {
        await onCompleted()
      }
    } finally {
      uploading.current = false
      setCompleting(false)
    }
  }

  const uploadedCount = photos.filter(p => !p.uploading && !p.error && typeof p.id === 'number').length
  const needsAdvance = mode === 'pickup' && Number(job.cod?.goods_amount) > 0 && !job.cod.advance_reported
  const needsOTP = COMMERCIAL_LIVE && mode === 'delivery'
  const canComplete = uploadedCount >= MIN && !busy && !completing && !readingPhotos && !photoReadError && !photoReview
    && !needsAdvance && (mode !== 'delivery' || gpsReady) && (!needsOTP || /^[0-9]{6}$/.test(otp))

  return (
    <div className="photoUploadPanel">
      <div className="photoUploadHeader">
        <ShieldCheck size={18} style={{ color: 'var(--c-primary)' }} />
        <span>{{ pickup: 'Ảnh hàng hóa tại shop trước khi giao', delivery: 'Bằng chứng giao hàng', failed_call: 'Bằng chứng đã liên hệ người nhận', return: 'Bằng chứng trả hoa về shop' }[mode]}</span>
        <span className={`photoCount ${uploadedCount >= MIN ? 'ready' : ''}`}>
          {uploadedCount}/{MIN} ảnh tối thiểu
        </span>
      </div>
      {mode === 'delivery' && (
        <div className={`driverGeofenceStatus ${gpsReady ? 'isReady' : 'isBlocked'}`} role="status">
          <MapPin size={16} />
          <span>{gpsStatus}</span>
          <button type="button" className="btnAction secondary" onClick={() => updateGpsStatus().catch(() => {})}>Cập nhật GPS</button>
        </div>
      )}
      {needsOTP && <label>Mã giao hàng từ người nhận <input value={otp} onChange={event => setOtp(event.target.value.replace(/\D/g, '').slice(0, 6))}
        inputMode="numeric" autoComplete="off" maxLength={6} /></label>}
      {mode === 'failed_call' && (
        <div className="driverGeofenceStatus" style={{ display: 'grid', gap: 8 }}>
          <label>Lý do giao thất bại<select value={failedReason} onChange={e => setFailedReason(e.target.value)}>
            <option value="RECIPIENT_UNAVAILABLE">Không gặp được người nhận</option><option value="ADDRESS_NOT_FOUND">Không tìm thấy địa chỉ</option><option value="DELIVERY_REFUSED">Người nhận từ chối</option><option value="ACCESS_BLOCKED">Không thể vào khu vực giao</option><option value="OTHER">Lý do khác</option>
          </select></label>
          <label>Kết quả liên hệ<select value={contactOutcome} onChange={e => setContactOutcome(e.target.value)}>
            <option value="CONTACTED">Đã liên hệ người nhận</option><option value="NO_ANSWER">Không nghe máy</option><option value="UNREACHABLE">Không liên lạc được</option>
          </select></label>
        </div>
      )}

      {(photoReview || photoReadError) && <p role="alert">Cần xác minh lại ảnh trên máy chủ.
        <button type="button" className="btnAction secondary" disabled={readingPhotos} onClick={() => setPhotoRefresh(value => value + 1)}>Tải lại ảnh</button>
      </p>}

      {/* Preview grid */}
      {photos.length > 0 && (
        <div className="photoGrid">
          {photos.map(photo => (
            <div key={photo.id} className={`photoThumb ${photo.uploading ? 'uploading' : ''} ${photo.error ? 'error' : ''}`}>
              {photo.url.startsWith('blob:')
                ? <img src={photo.url} alt={photo.name} />
                : photo.error ? <span role="status">Ảnh không khả dụng</span>
                  : <AuthorizedDeliveryPhoto url={photo.url} alt={photo.name} onError={() =>
                      setPhotos(rows => rows.map(row => row.id === photo.id ? { ...row, error: 'Ảnh không khả dụng.' } : row))} />}
              {photo.uploading && <div className="photoOverlay"><div className="photoSpinner" /></div>}
              {photo.error && <div className="photoOverlay error" title={photo.error} aria-label={photo.error}>⚠</div>}
              {!photo.uploading && (
                <button
                  type="button"
                  className="photoDelete"
                  disabled={busy || photoReview || photoReadError}
                  onClick={() => handleDelete(photo)}
                  aria-label={'Xóa ' + photo.name}
                >
                  ×
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Upload button */}
      {!readingPhotos && <input
        ref={fileRef}
        type="file"
        accept="image/jpeg,image/jpg,image/png,image/webp"
        multiple
        style={{ display: 'none' }}
        onChange={e => { handleFiles(e.target.files); e.target.value = '' }}
      />}
      <button
        className="btnAction secondary"
        onClick={() => fileRef.current?.click()}
        disabled={readingPhotos || busy || photoReadError || photoReview || photos.length >= maxPhotos}
        style={{ width: '100%', marginBottom: 8 }}
      >
        📷 Chụp / Chọn ảnh
        {photos.length > 0 && ` (${photos.length}/${maxPhotos})`}
      </button>

      {/* Complete button */}
      <button
        className="btnAction primary"
        disabled={!canComplete || completing}
        onClick={handleComplete}
        style={{ width: '100%' }}
      >
        {completing
          ? '⏳ Đang xác nhận...'
          : needsAdvance ? 'Gửi chứng từ ứng tiền trước khi lấy hàng'
          : uploadedCount >= MIN
          ? mode === 'pickup' ? `✅ Xác nhận đã lấy hàng (${uploadedCount} ảnh)` : mode === 'failed_call' ? 'Báo giao thất bại và bắt đầu trả hoa' : mode === 'return' ? 'Hoàn tất trả hoa về shop' : `✅ Xác nhận đã giao hàng (${uploadedCount} ảnh)`
            : `🔒 Cần thêm ${MIN - uploadedCount} ảnh nữa`}
      </button>
    </div>
  )
}

/* ── Status pill ───────────────────────────────────────────────── */
function StatusPill({ status }) {
  return (
    <span className={`jobStatusPill ${statusVariant(status)}`}>
      {STATUS_LABELS[status] || status}
    </span>
  )
}

/* ── Delivery progress bar ─────────────────────────────────────── */
function DeliveryProgress({ status }) {
  const { steps, activeIdx } = progressStep(status)
  if (activeIdx === -1) return null
  return (
    <div className="deliveryProgress">
      {steps.map((step, i) => {
        const done = step.doneStatuses.includes(status)
        const active = i === activeIdx && !done
        return (
          <div key={step.key} className={`dpStep ${done ? 'done' : active ? 'active' : ''}`}>
            <div className="dpDot">
              {done ? <CheckCircle2 size={14} /> : i + 1}
            </div>
            <div className="dpLabel">{step.label}</div>
          </div>
        )
      })}
    </div>
  )
}

/* ── Active Job card (high-visibility) ─────────────────────────── */
function DriverCashForm({ job, advance, onAction, busy }) {
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState('')
  const [invalidFile, setInvalidFile] = useState('')
  useEffect(() => {
    if (!file) return
    const url = URL.createObjectURL(file)
    setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [file])
  const selectImage = event => {
    const selected = event.target.files?.[0]
    if (selected && (!['image/jpeg', 'image/png', 'image/webp'].includes(selected.type)
        || selected.size === 0 || selected.size > 10 * 1024 * 1024)) {
      setFile(null)
      setInvalidFile('Chọn ảnh JPEG, PNG hoặc WebP, tối đa 10 MB.')
      event.target.value = ''
      return
    }
    setInvalidFile('')
    setFile(selected || null)
  }
  const cod = job.cod
  const step = driverCashStep(job, advance)
  if (!step) return null
  const {amount, state, canSubmit} = step
  const submit = async event => {
    event.preventDefault()
    if (!file || busy) return
    await onAction(() => (advance ? api.driverCODAdvance : api.driverCODCollection)(job.id, file, amount))
  }
  return <section className="driverCashForm" aria-label={advance ? 'Ứng tiền hoa' : 'Thu tiền khách'}>
    <h3>{advance ? 'Ứng tiền hoa cho shop' : 'Thu COD từ khách'}</h3>
    <p>{advance ? `Tiền hoa cần ứng: ${money(amount)}.` : `Tiền hoa ${money(cod.goods_amount)} + phí giao ${money(cod.delivery_fee)} = ${money(amount)}. Thu một lần khi giao thành công.`}</p>
    {state && <p role="status">{({PENDING: 'Chờ Admin duyệt', APPROVED: 'Đã duyệt', REJECTED: 'Bị từ chối'})[state]}</p>}
    {canSubmit && <form onSubmit={submit}>
      <label>Ảnh chứng từ<input type="file" accept="image/jpeg,image/png,image/webp" required
        aria-invalid={!!invalidFile} onChange={selectImage}/></label>
      {invalidFile && <p role="alert" className="cashFormError">{invalidFile}</p>}
      {file && preview && <img src={preview} alt="Xem trước ảnh chứng từ COD"/>}
      <button className="btnAction primary" disabled={busy || !file}>{state === 'REJECTED' ? 'Gửi lại chứng từ' : 'Gửi chứng từ'}</button>
    </form>}
  </section>
}

function DriverRemittance({ job, onAction, busy }) {
  const freight = job.cod?.local_freight
  if (!freight) return null
  const { remittance_due_vnd: remittance, driver_support_due_vnd: support, transfer_status: status } = freight
  const remittanceOpen = remittance > 0 && (status === null || status === 'REJECTED')
  const submit = event => {
    event.preventDefault()
    if (busy || !remittanceOpen) return
    const fields = new FormData(event.currentTarget)
    return onAction(() => api.driverReportLocalCODRemittance(job.id, {
      amount_vnd: remittance, evidence_ref: String(fields.get('reference')).trim(),
    }))
  }
  return <section className="driverCashForm" aria-label="Đối soát cước nội thành">
    <h3>Đối soát cước nội thành</h3>
    <p>Cước gốc {money(freight.original_shipping_vnd)} · Khách trả cước {money(freight.customer_shipping_vnd)}
      {' · '}Quyền lợi giao hàng {money(freight.driver_entitlement_vnd)}</p>
    {remittance === null && <p role="status">Chờ xác minh tiền ứng và tiền khách đã trả.</p>}
    {support > 0 && <p role="status">
      {status === 'SUPPORT_PAID' ? 'Đã xác minh khoản bù cước' : 'Khoản bù cước chờ xác minh'} {money(support)}.
    </p>}
    {remittance > 0 && <p role="status">
      {status === 'APPROVED' ? 'Đã xác minh tiền nộp' : 'Tiền cước cần nộp'} {money(remittance)}
      {status === 'REPORTED' && ' · Chờ Admin duyệt'}{status === 'REJECTED' && ' · Cần bổ sung chứng từ'}
    </p>}
    {freight.settled && <p role="status">Đã quyết toán cước của chuyến giao.</p>}
    {remittanceOpen && <form onSubmit={submit}>
      <label>Mã chứng từ đã nộp tiền<input name="reference" required minLength={6} maxLength={100}
        pattern={'[A-Za-z0-9][A-Za-z0-9_.:\\-]{5,99}'} autoComplete="off" disabled={busy}/></label>
      <button type="submit" className="btnAction primary" disabled={busy}>Báo chứng từ nộp tiền</button>
    </form>}
  </section>
}

function ActiveJobCard({ job, onAction, busy, setBusy, setError }) {
  const addr = formatDeliveryAddress(job.delivery?.address, job.delivery?.district, job.delivery?.city)

  const handleAction = async (fn) => {
    await onAction(fn)
  }

  const renderButtons = () => {
    if (job.payment_review_return === true) {
      return <>
        <p role="status">Thanh toán đang đối soát. Giữ nguyên hàng và bàn giao lại cho cửa hàng.</p>
        <button type="button" className="btnAction primary" disabled={busy}
          onClick={() => handleAction(() => api.driverPayosReviewReturn(job.id))}>Trả hàng về cửa hàng</button>
      </>
    }
    if (job.status === 'DRIVER_ASSIGNED') {
      return (
        <>
          <button className="btnAction primary" disabled={busy} onClick={() => handleAction(() => api.driverAccept(job.id))}>
            <CheckCircle2 size={18} /> Nhận đơn
          </button>
          <button className="btnAction danger" disabled={busy} onClick={() => handleAction(() => api.driverReject(job.id))}>
            Từ chối
          </button>
        </>
      )
    }
    if (job.status === 'DRIVER_TO_SHOP') {
      return <button className="btnAction primary" disabled={busy} onClick={() => handleAction(() => api.driverArrivedShop(job.id))}>
        <Store size={18} /> Đã đến cửa hàng
      </button>
    }
    if (job.status === 'ARRIVED_AT_SHOP') {
      return <PhotoUploadPanel
        key={job.id + '-pickup'}
        job={job}
        mode="pickup"
        onCompleted={() => handleAction(() => api.driverPickedUp(job.id))}
        busy={busy}
        setBusy={setBusy}
        setError={setError}
      />
    }
    if (job.status === 'DRIVER_TO_CUSTOMER') {
      return <button className="btnAction primary" disabled={busy} onClick={() => handleAction(() => api.driverArrivedCustomer(job.id))}>
        <Navigation size={18} /> Đã đến nơi
      </button>
    }
    if (job.status === 'ARRIVED_AT_CUSTOMER') {
      return (
        <>
          <PhotoUploadPanel key={job.id + '-delivery'} job={job} onCompleted={data => handleAction(() => api.driverComplete(job.id, data))} busy={busy} setBusy={setBusy} setError={setError} />
          <div style={{ marginTop: 16, paddingTop: 16, borderTop: '1px solid var(--c-border)' }}>
            <h3>Không thể giao hàng?</h3>
            <PhotoUploadPanel job={job} mode="failed_call" onCompleted={details => handleAction(() => api.driverReportFailedAttempt(job.id, details))} busy={busy} setBusy={setBusy} setError={setError} />
          </div>
        </>
      )
    }
    if (job.status === 'RETURN_PENDING') {
      return <PhotoUploadPanel key={job.id + '-return'} job={job} mode="return" onCompleted={() => handleAction(() => api.driverCompleteReturn(job.id))} busy={busy} setBusy={setBusy} setError={setError} />
    }
    return null
  }

  return (
    <div className="activeJobCard">
      <div className="activeJobBadge">
        <span>🚚 Chuyến hiện tại</span>
        <StatusPill status={job.status} />
      </div>
      <div className="activeJobBody">
        <h2 className="activeJobTitle">Chuyến #{job.id}</h2>

        <DeliveryProgress status={job.status} />

        <div className="jobInfoGrid">
          <div className="jobInfoItem">
            <small>Cửa hàng</small>
            <b>{job.delivery?.shop?.name || '—'}</b>
            <span>{formatDeliveryAddress(job.delivery?.shop?.address, job.delivery?.shop?.district, job.delivery?.shop?.city)}</span>
          </div>
          <div className="jobInfoItem">
            <small>Người nhận</small>
            <b>{job.delivery?.recipient_name || '—'}</b>
            <span>{job.delivery?.recipient_phone || ''}</span>
          </div>
          <div className="jobInfoItem fullWidth">
            <small>Địa chỉ giao</small>
            <b style={{ fontSize: 16 }}>{addr || '—'}</b>
            {job.delivery?.latitude != null && job.delivery?.longitude != null && (
              <span style={{ fontSize: 11, color: 'var(--c-muted)' }}>
                {Number(job.delivery.latitude).toFixed(5)}, {Number(job.delivery.longitude).toFixed(5)}
              </span>
            )}
          </div>
          <div className="jobInfoItem">
            <small>Phí giao</small>
            <b style={{ color: 'var(--c-success)', fontSize: 18 }}>{money(job.delivery?.fee)}</b>
          </div>
          <div className="jobInfoItem">
            <small>Khoảng cách</small>
            <span>{job.delivery?.distance_km != null ? `${Number(job.delivery.distance_km).toFixed(2)} km` : '—'}</span>
            {job.delivery?.eta_min != null && (
              <span style={{ fontSize: 11 }}>ETA {job.delivery.eta_min}–{job.delivery.eta_max} phút</span>
            )}
          </div>
          <div className="jobInfoItem">
            <small>Hình thức</small>
            <span>{deliveryMethodLabel(job.delivery?.type)}</span>
          </div>
          {job.delivery?.date && (
            <div className="jobInfoItem">
              <small>Ngày · Khung giờ</small>
              <span>{job.delivery.date} · {job.delivery.slot || '—'}</span>
            </div>
          )}
          {job.location_status === 'LOCATION_UNAVAILABLE' && (
            <div className="jobInfoItem fullWidth">
              <span style={{ color: 'var(--c-warning)', fontSize: 12 }}>
                Thiếu tọa độ điểm giao hoặc điểm lấy hàng
              </span>
            </div>
          )}
        </div>

        <DriverCashForm key={job.id} job={job} advance onAction={onAction} busy={busy} />
        {job.status === 'ARRIVED_AT_CUSTOMER' && !job.payment_review_return && <DeliveryReceipt role="DRIVER" id={job.id} />}
        <AdvanceReturn key={'return-' + job.id} cod={job.cod} id={job.id} status={job.status} reload={() => onAction(async () => {})} />
        <div className="driverActions">
          {renderButtons()}
        </div>
      </div>
    </div>
  )
}

/* ── Standard job card ─────────────────────────────────────────── */
function JobCard({ job, showActions = false, onAction, busy, setBusy, setError }) {
  if (showActions) {
    return <ActiveJobCard job={job} onAction={onAction} busy={busy} setBusy={setBusy} setError={setError} />
  }
  // History / read-only card
  const addr = formatDeliveryAddress(job.delivery?.address, job.delivery?.district, job.delivery?.city)
  return (
    <div className="jobCard">
      <div className="jobCardHead">
        <span className="jobCardId">Chuyến #{job.id}{job.attempt && ` · lần ${job.attempt}`}</span>
        <StatusPill status={job.status} />
      </div>
      <div className="jobCardBody">
        <div className="jobCardRow">
          <Store size={14} />
          <div className="jobCardText">
            <small>Cửa hàng</small>
            <b>{job.delivery?.shop?.name || '—'}</b>
          </div>
        </div>
        <div className="jobCardRow">
          <User size={14} />
          <div className="jobCardText">
            <small>Người nhận</small>
            <span>{job.delivery?.recipient_name || '—'} · {maskPhone(job.delivery?.recipient_phone)}</span>
          </div>
        </div>
        <div className="jobCardRow">
          <MapPin size={14} />
          <div className="jobCardText">
            <small>Địa chỉ giao</small>
            <span>{addr || '—'}</span>
          </div>
        </div>
      </div>
      <div className="jobCardFooter">
        {job.delivery?.fee != null && (
          <span className="earningBadge">
            <DollarSign size={12} /> {money(job.delivery.fee)}
          </span>
        )}
        {job.delivery?.distance_km != null && (
          <span className="distanceBadge">
            <Ruler size={12} /> {Number(job.delivery.distance_km).toFixed(2)} km
          </span>
        )}
        <span style={{ fontSize: 11, color: 'var(--c-muted)' }}>{deliveryMethodLabel(job.delivery?.type)}</span>
      </div>
    </div>
  )
}

/* ── GPS Banner ────────────────────────────────────────────────── */
function GpsBanner({ gpsState, gpsMessage, updatedAt }) {
  const icons = {
    available: <Navigation size={13} />,
    permission: <AlertCircle size={13} />,
    timeout: <Clock3 size={13} />,
    error: <AlertCircle size={13} />,
    offline: <Power size={13} />,
    unsupported: <AlertCircle size={13} />,
    waiting: <Clock3 size={13} />,
  }
  const labels = {
    available: 'GPS đang hoạt động',
    permission: 'Chưa cấp quyền GPS',
    timeout: 'GPS hết thời gian chờ',
    error: 'GPS có lỗi',
    offline: 'GPS ngoại tuyến',
    unsupported: 'Trình duyệt không hỗ trợ',
    waiting: 'Đang chờ GPS…',
  }
  return (
    <div className={`driverGpsBanner gps-${gpsState}`} role="status">
      {icons[gpsState] || null}
      <strong>{labels[gpsState] || gpsState}</strong>
      <span style={{ fontWeight: 400, opacity: .8, fontSize: 11, marginLeft: 4 }}>{gpsMessage}</span>
      {updatedAt && (
        <small>{gpsState === 'available' ? 'Cập nhật' : 'Lần gửi trước'} {vietnamDateTime(updatedAt, { timeStyle: 'short' })}</small>
      )}
    </div>
  )
}

/* ── Main Dashboard ────────────────────────────────────────────── */
export default function DriverDashboard() {
  const [profile, setProfile] = useState(null)
  const [jobData, setJobs] = useState(null)
  const [historyData, setHistory] = useState(null)
  const [earnings, setEarnings] = useState(null)
  const [tab, setTab] = useState('dashboard')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [gpsState, setGpsState] = useState('waiting')
  const [gpsMessage, setGpsMessage] = useState('')
  const [loadErrors, setLoadErrors] = useState({})
  const [needsReview, setNeedsReview] = useState(false)
  const poll = useRef(null)
  const actionPending = useRef(false)

  const load = useCallback((refresh = false) => {
    if (poll.current && !refresh) return poll.current.promise
    poll.current?.controller.abort()
    const controller = new AbortController()
    const { signal } = controller
    const read = async (key, request, setData) => {
      try {
        const value = await request(signal)
        if (signal.aborted) return false
        setData(value)
        setLoadErrors(old => ({ ...old, [key]: null }))
        return true
      } catch (error) {
        if (!signal.aborted) setLoadErrors(old => ({ ...old, [key]: error }))
        return false
      }
    }
    const promise = Promise.all([
      read('profile', api.driverMe, setProfile),
      read('jobs', signal => api.driverJobs(false, signal), setJobs),
      read('history', signal => api.driverJobs(true, signal), setHistory),
    ]).then(results => results.every(Boolean))
    Promise.all([promise, read('earnings', api.driverEarnings, setEarnings)])
      .finally(() => { if (poll.current?.controller === controller) poll.current = null })
    poll.current = { controller, promise }
    return promise
  }, [])

  useEffect(() => {
    load()
    const timer = window.setInterval(() => { if (!document.hidden) load() }, 10000)
    return () => { poll.current?.controller.abort(); poll.current = null; window.clearInterval(timer) }
  }, [load])

  /* GPS tracking */
  useEffect(() => {
    if (!profile) return undefined
    if (!['AVAILABLE', 'BUSY'].includes(profile.status)) {
      setGpsState('offline')
      setGpsMessage('GPS chỉ được gửi khi sẵn sàng hoặc đang giao.')
      return undefined
    }
    if (!navigator.geolocation) {
      setGpsState('unsupported')
      setGpsMessage('Trình duyệt này không hỗ trợ định vị.')
      return undefined
    }
    let live = true
    let pending = false
    const disconnected = () => {
      setGpsState('offline')
      setGpsMessage('Thiết bị mất kết nối. Vị trí hiển thị là lần gửi trước.')
    }
    const update = () => {
      if (!navigator.onLine) { disconnected(); return }
      if (pending) return
      pending = true
      navigator.geolocation.getCurrentPosition(async position => {
        try {
          if (!live || !navigator.onLine) return
          const { latitude, longitude } = position.coords
          if (!Number.isFinite(latitude) || !Number.isFinite(longitude) || latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) {
            setGpsState('error')
            setGpsMessage('Thiết bị trả về tọa độ không hợp lệ.')
            return
          }
          const location = await api.driverLocation({ latitude, longitude })
          if (!live || !navigator.onLine) return
          setGpsState('available')
          setGpsMessage('')
          setProfile(current => current && { ...current, location_updated_at: location.location_updated_at })
        } catch (error) {
          if (live) { setGpsState('error'); setGpsMessage(driverReadError(error)) }
        } finally { pending = false }
      }, error => {
        pending = false
        if (!live) return
        const messages = { 1: 'Hãy cấp quyền vị trí cho trình duyệt.', 2: 'Kiểm tra thiết bị định vị.', 3: 'Hệ thống sẽ thử lại.' }
        setGpsState(error.code === 1 ? 'permission' : error.code === 3 ? 'timeout' : 'error')
        setGpsMessage(messages[error.code] || 'Không lấy được vị trí.')
      }, { enableHighAccuracy: true, maximumAge: 10000, timeout: 12000 })
    }
    update()
    window.addEventListener('offline', disconnected)
    window.addEventListener('online', update)
    const timer = window.setInterval(update, 20000)
    return () => {
      live = false
      window.clearInterval(timer)
      window.removeEventListener('offline', disconnected)
      window.removeEventListener('online', update)
    }
  }, [profile?.status])

  const run = async action => {
    if (actionPending.current || busy || needsReview || loadErrors.profile || loadErrors.jobs) return false
    actionPending.current = true
    setBusy(true)
    setError('')
    try {
      await action()
      if (!await load(true)) {
        setError('Đã ghi nhận thao tác. Hãy tải lại để xác minh trạng thái mới nhất.')
        setNeedsReview(true)
      }
      return true
    } catch (error) {
      const uncertain = resultUncertain(error)
      if (error.status === 409 || error.status === 404) await load(true)
      setNeedsReview(uncertain)
      setError(uncertain ? 'Chưa rõ kết quả thao tác. Hãy kiểm tra lại trạng thái trên máy chủ.' : error.message)
      return false
    } finally {
      actionPending.current = false
      setBusy(false)
    }
  }

  const refresh = async () => {
    if (await load(true)) { setNeedsReview(false); setError('') }
  }
  const setAvailability = () =>
    run(() => api.driverStatus({ status: profile.status === 'AVAILABLE' ? 'OFFLINE' : 'AVAILABLE' }))

  if (!profile || [401, 403].includes(loadErrors.profile?.status)) {
    return (
      <div className="driverLoadingScreen">
        <div className="driverLoadingCard">
          {loadErrors.profile
            ? <><AlertCircle size={32} aria-hidden="true" /><p role="alert">{driverReadError(loadErrors.profile)}</p><button type="button" className="btnAction secondary" onClick={refresh}>Thử lại</button></>
            : <><div className="driverSpinner" /><p role="status">Đang tải hồ sơ tài xế…</p></>}
        </div>
      </div>
    )
  }

  const jobs = jobData || []
  const history = historyData || []
  const actionsBlocked = busy || needsReview || Boolean(loadErrors.profile || loadErrors.jobs)
  const channel = tab === 'earnings' ? 'earnings' : tab === 'history' ? 'history' : 'jobs'
  const channelData = channel === 'jobs' ? jobData : channel === 'history' ? historyData : earnings
  const channelLabel = { jobs: 'công việc', history: 'lịch sử', earnings: 'thu nhập' }[channel]
  const channelError = tab !== 'profile' && loadErrors[channel]
  const activeJob = jobs.find(j => j.status !== 'DRIVER_ASSIGNED') || jobs[0]
  const isOnline = profile.status === 'AVAILABLE'
  const isBusy   = profile.status === 'BUSY'

  const tabs = [
    { key: 'dashboard', label: 'Tổng quan', Icon: LayoutDashboard },
    { key: 'jobs',      label: 'Công việc', Icon: Briefcase },
    { key: 'history',   label: 'Lịch sử',   Icon: History },
    { key: 'earnings',  label: 'Thu nhập',  Icon: Wallet },
    { key: 'profile',   label: 'Hồ sơ',     Icon: User },
  ]

  return (
    <main className="driverDashboard">
      {/* Header */}
      <div className="driverHeader">
        <div className="driverHeaderInner">
          <div className="driverHeaderInfo">
            <span className="driverHeaderLabel">Trung tâm tài xế</span>
            <h1 className="driverHeaderName">Xin chào, {profile.full_name}</h1>
          </div>
          <div>
            <span className={`driverStatusBadge ${isOnline ? 'available' : isBusy ? 'busy' : 'offline'}`}>
              <span className="driverStatusDot" />
              {isOnline ? 'Sẵn sàng' : isBusy ? 'Đang giao' : 'Ngoại tuyến'}
            </span>
          </div>
        </div>
      </div>

      {/* GPS banner */}
      <GpsBanner gpsState={gpsState} gpsMessage={gpsMessage} updatedAt={profile.location_updated_at} />

      {/* Tabs */}
      <nav className="driverTabs" aria-label="Điều hướng tài xế">
        {tabs.map(({ key, label, Icon }) => (
          <button
            key={key}
            className={`driverTabBtn${tab === key ? ' active' : ''}`}
            onClick={() => setTab(key)}
            aria-current={tab === key ? 'page' : undefined}
          >
            <Icon size={18} />
            {label}
          </button>
        ))}
      </nav>

      {/* Body */}
      <div className="driverBody">
        {error && <div className="driverError" role="alert">
          <AlertCircle size={16} aria-hidden="true" /> {error}
          {needsReview && <button type="button" className="btnAction secondary" onClick={refresh} disabled={busy}>Kiểm tra lại</button>}
        </div>}
        {loadErrors.profile && <p role="alert">Hồ sơ từ lần tải trước. {driverReadError(loadErrors.profile)}</p>}
        {channelError && <p role="alert">
          {channelData ? 'Dữ liệu ' + channelLabel + ' từ lần tải trước. ' : 'Chưa tải được ' + channelLabel + '. '}
          {driverReadError(channelError)} <button type="button" className="btnAction secondary" onClick={refresh}>Tải lại</button>
        </p>}
        {tab !== 'profile' && !channelData && !channelError && <p role="status">Đang tải {channelLabel}…</p>}

        {/* ── DASHBOARD ─────────────────────────────────────────── */}
        {tab === 'dashboard' && (
          <>
            {/* Stats */}
            <div className="driverStatsRow">
              <div className="driverStatCard">
                <small>Trạng thái</small>
                <strong>{isOnline ? 'Sẵn sàng' : isBusy ? 'Đang giao' : 'Ngoại tuyến'}</strong>
              </div>
              <div className="driverStatCard">
                <small>Đơn đã giao</small>
                <strong>{profile.total_deliveries ?? 0}</strong>
              </div>
              <div className="driverStatCard">
                <small>Tổng thu nhập</small>
                <strong>{money(profile.total_earnings)}</strong>
              </div>
              <div className="driverStatCard">
                <small>Đơn đang chờ</small>
                <strong>{jobData ? jobs.length : 'Chưa xác định'}</strong>
              </div>
            </div>

            {/* Controls */}
            <div className="driverToolbar">
              <button
                className={`btnAvailable ${isOnline ? 'goOffline' : 'goOnline'}`}
                onClick={setAvailability}
                disabled={actionsBlocked || isBusy || profile.status === 'SUSPENDED'}
              >
                <Power size={16} />
                {isOnline ? 'Chuyển ngoại tuyến' : 'Sẵn sàng nhận đơn'}
              </button>
              <button className="btnRefresh" onClick={refresh} disabled={busy}>
                <RefreshCw size={15} /> Làm mới
              </button>
            </div>

            {/* Active job */}
            <h2 className="driverSectionHead"><Bike size={20} /> Chuyến hiện tại</h2>
            {history.some(job => job.cod && job.status === 'DELIVERED' && Number(job.cod.total) > 0 && (!job.cod.collection_reported || job.cod.advance_state === 'REJECTED')) && <button type="button" className="btnAction secondary" onClick={() => setTab('history')}>Bổ sung chứng từ COD cho chuyến đã giao</button>}
            {activeJob
              ? <ActiveJobCard job={activeJob} onAction={run} busy={actionsBlocked} setBusy={setBusy} setError={setError} />
              : jobData && <div className="driverEmpty"><Bike size={32} />Chưa có chuyến được giao.</div>
            }
          </>
        )}

        {/* ── JOBS ──────────────────────────────────────────────── */}
        {tab === 'jobs' && (
          <>
            <h2 className="driverSectionHead"><Briefcase size={20} /> Công việc ({jobs.length})</h2>
            {jobs.length
              ? jobs.map(job => (
                  <JobCard
                    key={job.id}
                    job={job}
                    showActions
                    onAction={run}
                    busy={actionsBlocked}
                    setBusy={setBusy}
                    setError={setError}
                  />
                ))
              : jobData && <div className="driverEmpty"><Briefcase size={32} />Chưa có công việc đang mở.</div>
            }
          </>
        )}

        {/* ── HISTORY ───────────────────────────────────────────── */}
        {tab === 'history' && (
          <>
            <h2 className="driverSectionHead"><History size={20} /> Lịch sử giao</h2>
            {history.length
              ? history.map(job => {
                  const addr = formatDeliveryAddress(job.delivery?.address, job.delivery?.district, job.delivery?.city)
                  return (
                    <div key={job.archive_id ?? job.id} className="historyCard">
                      <DriverCashForm job={job} advance onAction={run} busy={actionsBlocked} />
                      <DriverCashForm job={job} advance={false} onAction={run} busy={actionsBlocked} />
                      <DriverRemittance job={job} onAction={run} busy={actionsBlocked} />
                      {job.status === 'DELIVERED' && <DeliveryReceipt role="DRIVER" id={job.id} />}
                      <AdvanceReturn cod={job.cod} id={job.id} status={job.status} reload={load} />
                      <div className="historyCardHead">
                        <span className="jobCardId">Chuyến #{job.id}{job.attempt && ` · lần ${job.attempt}`}</span>
                        <StatusPill status={job.status} />
                      </div>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                        {job.delivery?.shop?.name && (
                          <span style={{ fontSize: 12, color: 'var(--c-sage)', fontWeight: 700 }}>
                            <Store size={11} style={{ verticalAlign: -2 }} /> {job.delivery.shop.name}
                          </span>
                        )}
                        {job.delivery?.recipient_name && (
                          <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>
                            → {job.delivery.recipient_name}
                          </span>
                        )}
                      </div>
                      {addr && (
                        <div style={{ fontSize: 12, color: 'var(--c-muted)', display: 'flex', gap: 5, alignItems: 'flex-start' }}>
                          <MapPin size={12} style={{ flexShrink: 0, marginTop: 2, color: 'var(--c-sage)' }} />
                          {addr}
                        </div>
                      )}
                      <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 4 }}>
                        {job.delivery?.fee != null && (
                          <span className="earningBadge">
                            <DollarSign size={11} /> {money(job.delivery.fee)}
                          </span>
                        )}
                        {job.delivery?.date && (
                          <span className="historyDate">
                            <Clock3 size={11} style={{ verticalAlign: -2 }} /> {job.delivery.date}
                          </span>
                        )}
                      </div>
                    </div>
                  )
                })
              : historyData && <div className="driverEmpty"><History size={32} />Chưa có chuyến hoàn tất.</div>
            }
          </>
        )}

        {/* ── EARNINGS ──────────────────────────────────────────── */}
        {tab === 'earnings' && (
          <>
            <h2 className="driverSectionHead"><Wallet size={20} /> Thu nhập</h2>

            {/* Summary card */}
            <div className="earningsSummaryCard">
              <div className="earningStat">
                <small>Tổng thu nhập</small>
                <strong>{earnings ? money(earnings.total_earnings) : 'Chưa xác định'}</strong>
              </div>
              <div className="earningStat">
                <small>Số chuyến</small>
                <strong>{earnings?.entries.length ?? 'Chưa xác định'}</strong>
              </div>
              <div className="earningStat">
                <small>Đơn đã giao</small>
                <strong>{profile.total_deliveries ?? 0}</strong>
              </div>
            </div>

            <p className="earningsHint">
              Xem khoản thu nhập và trạng thái thanh toán của từng chuyến.
            </p>
            {COMMERCIAL_LIVE && <DriverWallet />}

            {earnings?.entries.length
              ? earnings.entries.map(row => (
                  <div key={row.id} className="earningEntryCard">
                    <span className="entryId">Chuyến #{row.delivery_job_id}</span>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 2, alignItems: 'flex-end' }}>
                      <span className="entryDriver">{money(row.driver_amount)}</span>
                      {row.payment_method && <span className="entryFee">
                        {row.payment_method === 'COD' ? 'COD · Thu trực tiếp' :
                          ['PAYOS', 'WALLET'].includes(row.payment_method) ? 'Trả trước · Ví tài xế' : row.payment_method}
                      </span>}
                      <span className="entryFee">Phí giao: {money(row.delivery_fee)} · Nền tảng: {money(row.platform_amount)}</span>
                    </div>
                  </div>
                ))
              : earnings && <div className="driverEmpty"><Wallet size={32} />Chưa có khoản thu nhập nào.</div>
            }
          </>
        )}

        {/* ── PROFILE ───────────────────────────────────────────── */}
        {tab === 'profile' && (
          <>
            <h2 className="driverSectionHead"><User size={20} /> Hồ sơ tài xế</h2>
            <div className="driverProfileCard">
              <div className="driverAvatar">
                <Bike size={32} />
              </div>
              <h2 className="driverProfileName">{profile.full_name}</h2>
              <div className="driverProfileMeta">
                {profile.phone && <span><Phone size={11} style={{ verticalAlign: -2 }} /> {profile.phone}</span>}
                {profile.vehicle_type && <span>{vehicleTypeLabel(profile.vehicle_type)}</span>}
                {profile.vehicle_number && <span>{profile.vehicle_number}</span>}
                {!profile.vehicle_type && <span style={{ opacity: .6 }}>Chưa cập nhật phương tiện</span>}
              </div>
              <p className="driverGpsNote">
                GPS được gửi khoảng mỗi 20 giây khi sẵn sàng hoặc đang giao. Chỉ thao tác khi đã dừng xe an toàn.
              </p>
            </div>

            {/* Stats summary */}
            <div className="driverStatsRow">
              <div className="driverStatCard">
                <small>Đơn đã giao</small>
                <strong>{profile.total_deliveries ?? 0}</strong>
              </div>
              <div className="driverStatCard">
                <small>Tổng thu nhập</small>
                <strong>{money(profile.total_earnings)}</strong>
              </div>
            </div>
          </>
        )}
      </div>
    </main>
  )
}
