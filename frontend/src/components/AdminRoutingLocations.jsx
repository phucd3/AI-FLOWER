import { useRef, useState } from 'react'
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
  const operation = useRef(false)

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
        <p>{[point.address, point.district, point.city].filter(Boolean).join(', ')}</p>
        {point.fingerprint ? <p>{point.latitude}, {point.longitude}</p> : <p>Điểm chưa có đủ địa chỉ và tọa độ.</p>}
        {point.fingerprint && !point.verified && <>
          <label>Mã phiếu xác minh<input required minLength={5} maxLength={255} value={evidence} disabled={busy}
            onChange={event => setEvidence(event.target.value)} /></label>
          <label className="routing-confirm"><input type="checkbox" required checked={confirmed} disabled={busy}
            onChange={event => setConfirmed(event.target.checked)} /> Tôi đã đối chiếu với điểm giao nhận thực tế</label>
          <div><button className="admin-btn admin-btn-primary" disabled={busy || !confirmed || evidence.trim().length < 5}>Xác minh điểm</button></div>
        </>}
      </form>}
    </div>
  </section>
}
