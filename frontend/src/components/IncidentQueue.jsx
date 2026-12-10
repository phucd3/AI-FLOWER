import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../services/api'
import DeliveryIncident from './DeliveryIncident'
import { money, status } from './FinanceMISParts'
import './financialMIS.css'
import { CASE_BUCKETS, filterIncidentRows, incidentBucket, isIncidentQueue } from '../utils/incidentQueueView'
import { vietnamDateTime } from '../utils/vietnamTime'
import './incident-queue.css'

const filters = [
  ['ALL', 'Tất cả'], ['PENDING', 'Chờ tiếp nhận'], ['WAIT_REVIEW', 'Chờ duyệt'],
  ['NEEDS_EVIDENCE', 'Cần bổ sung'], ['OVERDUE', 'Quá hạn'], ['FAILED', 'Giao thất bại'],
  ['REDELIVER', 'Giao lại'], ['CANCEL_REFUND', 'Hủy hoặc hoàn'], ['WAIT_REFUND', 'Chờ hoàn tiền'],
  ['NO_DRIVER_AVAILABLE', 'Dừng giao do thiếu tài xế'], ['COD_ADVANCE', 'Hoàn ứng'], ['COMPLETED', 'Đã xử lý'], ['REJECTED', 'Từ chối'],
]

export function useIncidentQueue(enabled) {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(enabled)
  const pending = useRef(null)
  const load = useCallback(() => {
    if (!enabled) return Promise.resolve()
    pending.current?.abort()
    const controller = new AbortController();pending.current=controller
    setLoading(true);setError('')
    return api.deliveryIncidentQueue(controller.signal).then(data => {
      if (pending.current !== controller || controller.signal.aborted) return
      if (!isIncidentQueue(data)) throw new Error('Danh sách hồ sơ chưa hợp lệ. Hãy tải lại.')
      setRows(data)
    }).catch(err => { if (pending.current === controller && !controller.signal.aborted) setError(err.message || 'Chưa tải được hàng đợi.') })
      .finally(()=>{if(pending.current===controller&&!controller.signal.aborted)setLoading(false)})
  }, [enabled])
  useEffect(() => { load(); return () => { pending.current?.abort();pending.current=null } }, [load])
  return { rows, error, loading, load }
}

export default function IncidentQueue({ queue, admin = false, onDispatch }) {
  const [filter, setFilter] = useState('ALL')
  const [bucket, setBucket] = useState('ALL')
  const [query, setQuery] = useState('')
  const [selected, select] = useState(null)
  const rows = filterIncidentRows(queue.rows, { bucket, type:filter, query })
  const current = rows.find(row => row.parcel_id === selected) || rows[0]
  return <section className="financeMISCard incidentWork" aria-label="Yêu cầu đơn hàng">
    <header><div><h2>Yêu cầu đơn hàng</h2><p>{queue.rows?.filter(row => row.pending).length ?? '—'} kiện có công việc đang mở · Mở chi tiết để xem từng hồ sơ.</p></div>
      <button type="button" className="secondary smallBtn" disabled={queue.loading} onClick={queue.load}>{queue.loading ? 'Đang tải…' : 'Làm mới'}</button></header>
    <div className="caseBucketFilters" aria-label="Nhóm hồ sơ">{CASE_BUCKETS.map(([key,label])=><button type="button" key={key} aria-pressed={bucket===key} onClick={()=>{setBucket(key);select(null)}}>{label}<span>{queue.rows?.filter(row=>key==='ALL'||incidentBucket(row)===key).length??'—'}</span></button>)}</div>
    <div className="caseQueueFilters"><label>Tìm mã đơn, kiện hoặc cửa hàng<input type="search" value={query} maxLength={200} onChange={e=>{setQuery(e.target.value);select(null)}} placeholder="Mã đơn, kiện, cửa hàng…"/></label>
    <label>Loại yêu cầu / tình trạng <select value={filter} onChange={e => { setFilter(e.target.value); select(null) }}>
      {filters.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label><p role="status">{rows.length} kiện phù hợp trong danh sách đã tải</p></div>
    {queue.error && <p role="alert">{queue.error}</p>}
    {queue.error && queue.rows && <p>Đang hiển thị danh sách cũ; mở chi tiết để kiểm tra trạng thái mới trước khi xử lý.</p>}
    {queue.rows == null && !queue.error && <p role="status">Đang tải hàng đợi…</p>}
    {queue.rows != null && rows.length === 0 && <p>Không có kiện phù hợp.</p>}
    {current && <div className="incidentWorkGrid">
      <div className="incidentQueueList" aria-label="Kiện cần xử lý">
        {rows.map(row => <button key={row.parcel_id} type="button" aria-pressed={current.parcel_id === row.parcel_id}
          onClick={() => select(row.parcel_id)}>
          <strong>{row.order_code}</strong><span>Kiện #{row.parcel_id} · {row.shop}</span>
          <small className="caseBucket" data-bucket={incidentBucket(row)}>{CASE_BUCKETS.find(([key])=>key===incidentBucket(row))?.[1]}</small>
          <small>{row.flags?.includes('NO_DRIVER_AVAILABLE') ? 'Dừng giao do thiếu tài xế' : status(row.job_status)} · Giá trị kiện {money(row.amount_vnd)}</small>
          <small>Yêu cầu đầu tiên: {row.created_at ? vietnamDateTime(row.created_at) : 'Chưa ghi nhận'}</small>
          <small>Hạn giao: {row.due_at ? vietnamDateTime(row.due_at) : 'Chưa xác định'}</small>
          <small>{row.operations?.locked_reason || row.operations?.incident_locked_reason || row.next_step || 'Mở hồ sơ để xác định người xử lý và bước tiếp theo.'}</small>
        </button>)}
      </div>
      <DeliveryIncident key={current.parcel_id} parcelId={current.parcel_id} admin={admin} embedded
        onDispatch={onDispatch} onChange={queue.load}/>
    </div>}
  </section>
}
