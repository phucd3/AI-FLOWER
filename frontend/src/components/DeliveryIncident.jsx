import { useEffect, useRef, useState } from 'react'
import { api } from '../services/api'
import { vietnamDateTime } from '../utils/vietnamTime'
import { money, status } from './FinanceMISParts'
import './financialMIS.css'

const kinds = {
  REPORT: 'Báo sự cố', CHANGE_DRIVER: 'Đề nghị đổi tài xế', RESCHEDULE: 'Đề nghị đổi lịch',
  REDELIVER: 'Đề nghị giao lại', CANCEL_REFUND: 'Yêu cầu hủy hoặc hoàn tiền',
}
const reasons = {
  ASSIGNMENT_TIMEOUT: 'Tài xế hết thời gian nhận chuyến', RECIPIENT_UNAVAILABLE: 'Khách chưa có mặt',
  ADDRESS_NOT_FOUND: 'Chưa tìm được địa chỉ', DELIVERY_REFUSED: 'Khách từ chối nhận',
  ACCESS_BLOCKED: 'Không vào được điểm giao', OTHER: 'Lý do khác',
}
const states = { REFUND_APPROVED: 'Đã xác nhận hồ sơ hoàn', PENDING: 'Chờ Admin xử lý', REFERRED: 'Đã tiếp nhận để xử lý', REJECTED: 'Đã từ chối' }

export default function DeliveryIncident({ parcelId, onClose, onDispatch, admin = false, onChange }) {
  const dialog = useRef(null)
  const [data, setData] = useState(null)
  const [kind, setKind] = useState('REPORT')
  const [reason, setReason] = useState('')
  const [schedule, setSchedule] = useState({ day: '', slot: '09:00-10:00' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let active = true
    dialog.current?.showModal()
    api.deliveryIncident(parcelId).then(value => { if (active) setData(value) })
      .catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [parcelId])
  const submit = async operation => {
    const note = reason.trim()
    if (busy) return
    if (note.length < 5) { setError('Nhập lý do từ 5 ký tự.'); return }
    setBusy(true); setError('')
    try {
      await operation(note)
      setReason('')
      setData(await api.deliveryIncident(parcelId))
      onChange?.()
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  return <dialog ref={dialog} className="deliveryIncident" aria-label="Xử lý sự cố giao hàng" onCancel={onClose}>
    <header><h3>{data?.order_code || 'Sự cố giao hàng'} · kiện #{parcelId}</h3><button type="button" className="secondary" onClick={onClose}>Đóng</button></header>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Đang tải chuyến giao…</p>}
    {data && <>
      <dl>
        <div><dt>Chuyến</dt><dd>{data.job_id ? '#' + data.job_id + ' · ' + status(data.job_status) : 'Chưa có'}</dd></div>
        <div><dt>Tài xế và ETA</dt><dd>{data.driver || 'Chưa phân công'} · {data.eta_minutes == null ? 'Chưa có ETA' : data.eta_minutes + ' phút'}</dd></div>
        <div><dt>Hạn giao</dt><dd>{vietnamDateTime(data.sla_end_at)} · {status(data.sla_status)}{data.sla_minutes != null && ' ' + data.sla_minutes + ' phút'}</dd></div>
        <div><dt>Nguyên nhân</dt><dd>{reasons[data.reason_code] || 'Chưa có ghi nhận'} · {data.failed_attempts} lần giao lỗi · {data.assignment_timeouts} lần hết hạn nhận chuyến</dd></div>
        <div><dt>Tiền ảnh hưởng</dt><dd>{money(Number(data.goods_vnd || 0) + Number(data.fee_vnd || 0))} · {status(data.payment_method)} · {status(data.payment_status)}</dd></div>
        {data.refund && <div><dt>Hoàn tiền</dt><dd>{data.refund.status === 'REFUNDED' ? 'Đã hoàn ' + money(data.refund.amount)
          : data.refund.eligible ? 'Đủ điều kiện ' + money(data.refund.amount) + (data.refund.pending_approval ? ' · Chờ người thứ hai xác nhận' : '') : data.refund.reason || 'Cần đối soát trước khi hoàn'}</dd></div>}
      </dl>
      {admin && data.job_id && <div className="financeMISDrill">
        {(data.can_assign || (data.refund?.eligible && !data.refund?.pending_approval)) && onDispatch && <button type="button" onClick={() => onDispatch(data.job_id, data.can_assign)}>
          {data.can_assign ? 'Mở phân công tài xế' : 'Mở hồ sơ hoàn ví'}</button>}
      </div>}
      {data.schedule_proposal && <p role="status">Đang chờ khách xác nhận khung {data.schedule_proposal.day} · {data.schedule_proposal.slot}.</p>}
      {data.job_id && !['DELIVERED', 'CANCELLED'].includes(data.parcel_status) && <form onSubmit={event => {
        event.preventDefault()
        submit(note => api.requestDeliveryIncident(parcelId, kind, note))
      }}>
        <label>Loại yêu cầu<select value={kind} onChange={event => setKind(event.target.value)}>
          {Object.entries(kinds).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <label>Lý do<textarea value={reason} minLength={5} maxLength={300} required onChange={event => setReason(event.target.value)}/></label>
        {data.can_schedule && kind === 'RESCHEDULE' && <fieldset>
          <legend>Khung giờ đề xuất cho khách</legend>
          <label>Ngày giao mới<input type="date" value={schedule.day} onChange={event => setSchedule({...schedule,day:event.target.value})}/></label>
          <label>Khung một giờ (giờ Việt Nam)<input value={schedule.slot} pattern="[0-9]{2}:[0-9]{2}-[0-9]{2}:[0-9]{2}" onChange={event => setSchedule({...schedule,slot:event.target.value})}/></label>
          <button type="button" disabled={busy || !schedule.day} onClick={() =>
            submit(note => api.proposeIncidentSchedule(parcelId,schedule.day,schedule.slot,note))}>Đề xuất cho khách xác nhận</button>
        </fieldset>}
        <div className="financeMISDrill">
          <button type="submit" disabled={busy}>Gửi yêu cầu</button>
          {data.can_cancel_unpaid && <button type="button" disabled={busy} onClick={() => {
            if (window.confirm('Hủy kiện COD chưa thanh toán và giải phóng tồn đã giữ?'))
              submit(note => api.cancelUnpaidIncident(parcelId,note))
          }}>Hủy kiện COD chưa thu tiền</button>}
          {data.can_release && <button type="button" disabled={busy} onClick={() => {
            if (window.confirm('Đưa chuyến về hàng chờ phân công?')) submit(note => api.adminReleaseDriver(data.job_id, note))
          }}>Đưa về hàng chờ phân công</button>}
        </div>
      </form>}
      {!!data.requests.length && <ul className="incidentHistory">{data.requests.map(item => <li key={item.id}>
        <strong>{kinds[item.kind]} · {states[item.status]}</strong><span>{item.reason} · {vietnamDateTime(item.created_at)}</span>
        {admin && item.status === 'PENDING' && <div className="financeMISDrill">
          {item.kind === 'CANCEL_REFUND' && data.refund?.eligible
            ? <button type="button" disabled={busy} onClick={() => submit(note => api.reviewDeliveryIncident(parcelId,item.id,'REFUND_APPROVED',note))}>Xác nhận hồ sơ hoàn</button>
            : <button type="button" disabled={busy} onClick={() => submit(note => api.reviewDeliveryIncident(parcelId,item.id,'REFERRED',note))}>Tiếp nhận</button>}
          <button type="button" disabled={busy} onClick={() => submit(note => api.reviewDeliveryIncident(parcelId,item.id,'REJECTED',note))}>Từ chối</button>
        </div>}
      </li>)}</ul>}
    </>}
  </dialog>
}
