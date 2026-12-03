import { useEffect, useState } from 'react'
import { api } from '../services/api'
import DeliveryIncident from './DeliveryIncident'
import { money, status } from './FinanceMISParts'
import './financialMIS.css'

const filters = [
  ['ALL', 'Tất cả'], ['PENDING', 'Chờ tiếp nhận'], ['WAIT_REVIEW', 'Chờ duyệt'],
  ['NEEDS_EVIDENCE', 'Cần bổ sung'], ['OVERDUE', 'Quá hạn'], ['FAILED', 'Giao thất bại'],
  ['REDELIVER', 'Giao lại'], ['CANCEL_REFUND', 'Hủy hoặc hoàn'], ['WAIT_REFUND', 'Chờ hoàn tiền'],
  ['NO_DRIVER_AVAILABLE', 'Dừng giao do thiếu tài xế'], ['COD_ADVANCE', 'Hoàn ứng'], ['COMPLETED', 'Đã xử lý'], ['REJECTED', 'Từ chối'],
]

export function useIncidentQueue(enabled) {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState('')
  const load = () => {
    if (enabled) api.deliveryIncidentQueue().then(data => { setRows(data); setError('') }).catch(err => setError(err.message))
  }
  useEffect(() => { load() }, [enabled])
  return { rows, error, load }
}

export default function IncidentQueue({ queue, admin = false, onDispatch }) {
  const [filter, setFilter] = useState('ALL')
  const [selected, select] = useState(null)
  useEffect(() => { queue.load() }, [])
  const rows = queue.rows?.filter(row => filter === 'ALL' || row.flags.includes(filter)) || []
  const current = rows.find(row => row.parcel_id === selected) || rows[0]
  return <section className="financeMISCard incidentWork" aria-label="Yêu cầu đơn hàng">
    <header><div><h2>Yêu cầu đơn hàng</h2><p>{queue.rows?.filter(row => row.pending).length ?? '—'} kiện cần xử lý</p></div>
      <button type="button" className="secondary smallBtn" onClick={queue.load}>Làm mới</button></header>
    <label>Trạng thái <select value={filter} onChange={e => { setFilter(e.target.value); select(null) }}>
      {filters.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    {queue.error && <p role="alert">{queue.error}</p>}
    {queue.rows == null && !queue.error && <p role="status">Đang tải hàng đợi…</p>}
    {queue.rows != null && rows.length === 0 && <p>Không có kiện phù hợp.</p>}
    {current && <div className="incidentWorkGrid">
      <div className="incidentQueueList" aria-label="Kiện cần xử lý">
        {rows.map(row => <button key={row.parcel_id} type="button" aria-pressed={current.parcel_id === row.parcel_id}
          onClick={() => select(row.parcel_id)}>
          <strong>{row.order_code}</strong><span>Kiện #{row.parcel_id} · {row.shop}</span>
          <small>{row.flags.includes('NO_DRIVER_AVAILABLE') ? 'Dừng giao do thiếu tài xế' : status(row.job_status)} · {money(row.amount_vnd)}</small>
        </button>)}
      </div>
      <DeliveryIncident key={current.parcel_id} parcelId={current.parcel_id} admin={admin} embedded
        onDispatch={onDispatch} onChange={queue.load}/>
    </div>}
  </section>
}
