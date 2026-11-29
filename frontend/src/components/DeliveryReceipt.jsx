import { useEffect, useState } from 'react'
import { api } from '../services/api'
import AuthorizedDeliveryPhoto from './AuthorizedDeliveryPhoto'
import { useStore } from '../context/StoreContext'
import './DeliveryReceipt.css'

const stateLabels = {PENDING_BUYER:'Chờ khách xác nhận', CONFLICT:'Chờ đối soát', VERIFIED:'Đã xác minh', REJECTED:'Đã bác bỏ'}
const formatTime = value => new Date(value).toLocaleString('vi-VN')
function localTime(value) {
  const date = new Date(value)
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 23)
}
function timestamp(input, original) {
  if (original && localTime(original) === localTime(new Date(input))) return original
  return new Date(input).toISOString()
}

function ActionForm({ title, children, submit, done }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function send(event) {
    event.preventDefault()
    if (busy) return
    const values = Object.fromEntries(new FormData(event.currentTarget))
    setBusy(true)
    setError('')
    try {
      await submit(values)
      done()
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  return <form className="receiptForm" aria-label={title} onSubmit={send}>
    {children}
    {error && <p role="alert">{error}</p>}
    <button type="submit" className="secondary smallBtn" disabled={busy}>{busy ? 'Đang lưu…' : title}</button>
  </form>
}

function TimeField({value}) {
  return <label>Thời điểm bàn giao thực tế (giờ địa phương)
    <input name="time" type="datetime-local" step="0.001" defaultValue={value ? localTime(value) : ''} required />
  </label>
}
function Qty({max, value, min = 0, onChange}) {
  return <label>Số lượng<input type="number" name="qty" defaultValue={value} onChange={onChange} min={min} max={max} step={1} required /></label>
}
function Reason() {
  return <label>Lý do<textarea name="reason" minLength={5} maxLength={500} required /></label>
}
function Evidence({photos}) {
  const [selected, setSelected] = useState('')
  const match = photos.find(photo => String(photo.id) === selected)
  return <>
    <label>Ảnh bàn giao<select aria-label="Ảnh bàn giao" name="photo" value={selected} onChange={e => setSelected(e.target.value)} required>
      <option value="">Chọn ảnh đã tải lên</option>
      {photos.map(p => <option key={p.id} value={p.id}>Ảnh #{p.id} · {formatTime(p.uploaded_at)}</option>)}
    </select></label>
    {match && <AuthorizedDeliveryPhoto url={match.content_url} alt="Ảnh bàn giao đã chọn" width={120} />}
  </>
}

function Handoff({item, leg, parcel, role, refresh, actor}) {
  const pending = leg.corrections.find(p => p.status === 'PENDING')
  const reported = leg.confirmation
  const original = parcel.photos.find(p => p.id === leg.photo_id)
  const [received, setReceived] = useState(leg.quantity)
  const mayPropose = role === 'ADMIN' || (role === 'DRIVER' && leg.actor_id === actor)
  const propose = body => role === 'DRIVER' ? api.proposeDriverReceiptTime(parcel.job_id, leg.id, body) : api.proposeReceiptTime(leg.id, body)
  return <article className="receiptLeg">
    <b>{stateLabels[leg.status] || leg.status}</b>
    <p>Tài xế giao {leg.quantity} · {formatTime(leg.handoff_at)}</p>
    {reported && <p>Khách nhận {reported.quantity}{reported.handoff_at && ' · ' + formatTime(reported.handoff_at)}</p>}
    {leg.effective_at && <p>Thời điểm đã xác minh: {formatTime(leg.effective_at)}</p>}
    {leg.decision && <p>Quyết định đối soát: {leg.decision.reason}</p>}
    {original && <AuthorizedDeliveryPhoto url={original.content_url} alt={'Bằng chứng bàn giao #' + leg.id} width={120} />}
    {role === 'CUSTOMER' && leg.status === 'PENDING_BUYER' && !['FAILED','CANCELLED'].includes(parcel.status) &&
      <ActionForm title="Xác nhận lượng hàng thực nhận" done={refresh} submit={v => api.confirmReceipt(parcel.order_id, leg.id, {quantity:Number(v.qty), handoff_at:Number(v.qty) ? timestamp(v.time, leg.handoff_at) : null})}>
        <Qty max={item.quantity} value={leg.quantity} onChange={e => setReceived(Number(e.target.value))} />{received > 0 && <TimeField value={leg.handoff_at} />}
      </ActionForm>}
    {role === 'ADMIN' && leg.status === 'CONFLICT' && <ActionForm title="Lưu quyết định đối soát" done={refresh} submit={v => api.resolveReceipt(leg.id, {decision:v.decision, reason:v.reason})}>
      <label>Kết luận<select name="decision" defaultValue="" required><option value="">Chọn kết luận</option><option value="BUYER">Theo thông tin khách nhận</option><option value="DRIVER">Theo chứng từ của tài xế</option><option value="REJECT">Bác bỏ lần bàn giao</option></select></label><Reason />
    </ActionForm>}
    {mayPropose && leg.status === 'VERIFIED' && !pending && parcel.photos.length > 0 &&
      <details><summary>Đề xuất sửa thời điểm</summary>
        <ActionForm title="Gửi đề xuất điều chỉnh" done={refresh} submit={v => propose({handoff_at:timestamp(v.time), photo_id:Number(v.photo), reason_code:v.code, reason:v.reason})}>
          <TimeField value={leg.effective_at} /><Evidence photos={parcel.photos} />
          <label>Mã lý do<input name="code" maxLength={60} required /></label><Reason />
        </ActionForm>
      </details>}
    {leg.corrections.map(p => <div key={p.id}>
      <p>Điều chỉnh {formatTime(p.old_handoff_at)} → {formatTime(p.handoff_at)} · {p.reason_code} · {p.reason}</p>
      <p>{({PENDING:'Chờ quản trị viên khác duyệt', APPROVED:'Điều chỉnh đã được duyệt', REJECTED:'Điều chỉnh bị từ chối'})[p.status]}</p>
      {role === 'ADMIN' && p.status === 'PENDING' && actor !== p.actor_id && <ActionForm title="Lưu quyết định điều chỉnh" done={refresh} submit={v => api.decideReceiptTime(p.id, {approved:v.choice === 'approve', reason:v.reason})}>
        <AuthorizedDeliveryPhoto url={`/api/v1/delivery-photos/${p.photo_id}/content`} alt="Ảnh đối chiếu điều chỉnh" width={120}/>
        <label>Quyết định<select name="choice" defaultValue="" required><option value="">Chọn quyết định</option><option value="approve">Duyệt đề xuất</option><option value="reject">Từ chối đề xuất</option></select></label><Reason />
      </ActionForm>}
    </div>)}
  </article>
}

function ReceiptLine({item, parcel, role, refresh, actor}) {
  const reserved = item.handoffs.reduce((n, leg) => n + (leg.status === 'REJECTED' ? 0 : leg.status === 'VERIFIED' ? leg.verified_quantity : leg.quantity), 0)
  const remaining = item.quantity - reserved
  const photos = parcel.photos.filter(p => !item.handoffs.some(h => h.photo_id === p.id))
  return <section className="receiptLine" aria-label={'Dòng hàng ' + item.order_item_id}>
    <h4>{item.product_name} · Dòng #{item.order_item_id}</h4>
    <p>Đã xác minh {item.verified_quantity}/{item.quantity}</p>
    {item.handoffs.map(leg => <Handoff key={leg.id} {...{leg, item, parcel, role, actor, refresh}} />)}
    {role === 'DRIVER' && remaining > 0 && ['ARRIVED_AT_CUSTOMER','DELIVERED'].includes(parcel.status) && (photos.length ?
      <ActionForm title="Ghi nhận bàn giao" done={refresh} submit={v => api.recordHandoff(parcel.job_id,{order_item_id:item.order_item_id, quantity:Number(v.qty), photo_id:Number(v.photo), handoff_at:timestamp(v.time)})}>
        <Qty min={1} max={remaining} value={remaining} /><TimeField /><Evidence photos={photos} />
      </ActionForm> : <p>Cần ảnh giao hàng của chuyến này để ghi nhận số lượng.</p>)}
  </section>
}

function ReceiptPanel({id, role, onChanged}) {
  const {user} = useStore()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const refresh = () => { setData(null); setError(''); setAttempt(n => n + 1) }
  const afterChange = () => { refresh(); onChanged?.() }
  useEffect(() => {
    let active = true
    setData(null); setError('')
    const read = {DRIVER:api.driverReceipt, CUSTOMER:api.buyerReceipt, ADMIN:api.adminReceipt}[role]
    read(id).then(row => { if (active) setData(row) }).catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [id, role, attempt])
  const parcels = role === 'CUSTOMER' ? data?.parcels : data ? [data] : []
  return <div>
    <button type="button" className="secondary smallBtn" onClick={refresh}>Cập nhật biên nhận</button>
    {error && <p role="alert">{error}</p>}
    {!error && !data && <p role="status">Đang tải biên nhận…</p>}
    {data && !parcels.some(p => p.items.length) && <p>Chưa có dòng hàng để xác nhận.</p>}
    {parcels?.map(parcel => parcel.items.map(item => <ReceiptLine key={item.order_item_id} {...{item,parcel,role,refresh:afterChange,actor:user?.id}} />))}
  </div>
}

export default function DeliveryReceipt({id, role, onChanged, elementId}) {
  const [open, setOpen] = useState(false)
  return <details id={elementId} className="receiptDetails" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>Biên nhận theo sản phẩm</summary>
    {open && <ReceiptPanel {...{id,role,onChanged}} />}
  </details>
}

export function ReceiptQueue() {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let live = true
    setRows(null); setError('')
    api.receiptConflicts().then(v => { if (live) setRows(v) }).catch(e => { if (live) setError(e.message) })
    return () => { live = false }
  }, [attempt])
  return <section className="admin-card receiptQueue" aria-label="Biên nhận cần đối soát">
    <h3>Biên nhận cần đối soát</h3>
    <button className="secondary smallBtn" onClick={() => setAttempt(n => n + 1)}>Cập nhật danh sách</button>
    {error ? <p role="alert">{error}</p> : !rows ? <p>Đang tải…</p> : !rows.length ? <p>Không có biên nhận chờ xử lý.</p> :
      [...new Set(rows.map(row => row.job_id))].map(id => <div key={id}><b>Chuyến #{id}</b><DeliveryReceipt id={id} role="ADMIN" /></div>)}
  </section>
}
