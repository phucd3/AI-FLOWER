import { formatDeliveryAddress } from '../utils/deliveryAddress'
import { useEffect, useRef, useState } from 'react'
import { MapPin } from 'lucide-react'
import { api } from '../services/api'
import '../admin-catalog.css'

export default function AdminRoutingLocations() {
  const [kind, setKind] = useState('shop')
  const [id, setId] = useState('')
  const [point, setPoint] = useState(null)
  const [evidence, setEvidence] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState([])
  const [pendingError, setPendingError] = useState('')
  const operation = useRef(false)

  async function loadPending() {
    try {
      const result = await api.adminPendingRoutingLocations()
      setPending(result.items || [])
      setPendingError('')
    } catch {
      setPendingError('Chưa tải được hàng đợi. Bạn có thể thử lại; tra cứu thủ công vẫn dùng được.')
    }
  }

  useEffect(() => { loadPending() }, [])

  function clearReview() {
    setPoint(null)
    setEvidence('')
    setConfirmed(false)
    setError('')
    setNotice('')
  }

  async function run(action) {
    if (operation.current) return
    operation.current = true
    setBusy(true)
    setError('')
    try { await action() }
    catch (failure) { setError(failure.message) }
    finally { operation.current = false; setBusy(false) }
  }

  function load(event) {
    event.preventDefault()
    if (!Number.isSafeInteger(Number(id)) || Number(id) < 1) return
    run(async () => {
      clearReview()
      setPoint(await api.adminRoutingLocation(kind, Number(id)))
    })
  }

  function verify(event) {
    event.preventDefault()
    if (point?.verified || !point?.fingerprint || !confirmed || evidence.trim().length < 5) return
    run(async () => {
      try {
        setPoint(await api.verifyAdminRoutingLocation(point.kind, point.id, {
          fingerprint: point.fingerprint,
          evidence_reference: evidence.trim(),
        }))
        setConfirmed(false)
        setEvidence('')
        setNotice('Đã xác minh điểm giao nhận.')
        await loadPending()
      } catch (failure) {
        if (failure.status !== 409) throw failure
        clearReview()
        setError('Điểm giao nhận đã thay đổi. Tải lại điểm và đối chiếu trước khi xác minh.')
      }
    })
  }

  return <section className="admin-card catalog-admin" aria-labelledby="routing-location-heading">
    <div className="admin-card-header catalog-admin-header">
      <div><h3 id="routing-location-heading" className="admin-card-title"><MapPin size={19} aria-hidden="true" /> Xác minh điểm giao nhận</h3>
        <p className="admin-card-sub">Đối chiếu tọa độ trước khi dùng điểm lấy và điểm giao để báo phí.</p></div>
    </div>
    <div className="admin-card-body catalog-admin-body">
      <section className="routingReviewQueue" aria-label="Hàng đợi địa chỉ cần kiểm tra">
        <div className="routingReviewQueueHead"><b>Địa chỉ cần Admin xem lại</b><button type="button" className="admin-btn admin-btn-secondary" disabled={busy} onClick={loadPending}>Làm mới</button></div>
        {pendingError ? <p role="alert">{pendingError}</p> : pending.length ? <ul>{pending.map(item => <li key={`${item.kind}-${item.id}`}>
          <span><b>{item.kind === 'shop' ? 'Cửa hàng' : 'Khách hàng'} · #{item.id}</b><small>{formatDeliveryAddress(item.address, item.district, item.city) || 'Thiếu địa chỉ'}</small></span>
          <button type="button" className="admin-btn admin-btn-secondary" disabled={busy} onClick={() => {
            setKind(item.kind); setId(String(item.id)); setPoint(null); setEvidence(''); setConfirmed(false)
            run(async () => setPoint(await api.adminRoutingLocation(item.kind, item.id)))
          }}>Mở hồ sơ</button>
        </li>)}</ul> : <p role="status">Không có địa chỉ nào đang chờ rà soát.</p>}
      </section>
      <form className="catalog-admin-form" onSubmit={load} aria-busy={busy}>
        <label>Loại điểm<select value={kind} disabled={busy} onChange={event => { setKind(event.target.value); clearReview() }}>
          <option value="shop">Điểm lấy của cửa hàng</option><option value="customer-address">Địa chỉ giao của khách hàng</option>
        </select></label>
        <label>ID điểm<input type="number" min="1" step="1" required disabled={busy} value={id}
          onChange={event => { setId(event.target.value); clearReview() }} /></label>
        <div><button className="admin-btn admin-btn-secondary" disabled={busy}>Tải điểm</button></div>
      </form>
      {error && <p className="formError" role="alert">{error}</p>}
      {notice && <p className="formSuccess" role="status">{notice}</p>}
      {point && <form className="catalog-admin-form" onSubmit={verify} aria-busy={busy}>
        <h4>{point.verified ? 'Đã xác minh' : 'Chưa xác minh'}</h4>
        {point.verified && <p role="status">Nguồn xác minh: {point.verification_source === 'ADMIN' ? 'Admin' : point.verification_source || 'Hệ thống'}</p>}
        <p>{formatDeliveryAddress(point.address, point.district, point.city)}</p>
        {point.fingerprint ? <p>{point.latitude}, {point.longitude}</p> : <p>Điểm chưa có đủ địa chỉ và tọa độ.</p>}
        {point.fingerprint && !point.verified && <>
          <label>Mã phiếu xác minh<input required minLength={5} maxLength={255} value={evidence} disabled={busy}
            onChange={event => setEvidence(event.target.value)} /></label>
          <label className="routing-confirm check-card"><input type="checkbox" required checked={confirmed} disabled={busy}
            onChange={event => setConfirmed(event.target.checked)} /> Tôi đã đối chiếu với điểm giao nhận thực tế</label>
          <div><button className="admin-btn admin-btn-primary" disabled={busy || !confirmed || evidence.trim().length < 5}>Xác minh điểm</button></div>
        </>}
      </form>}
    </div>
  </section>
}
