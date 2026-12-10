export const CASE_BUCKETS = [
  ['ALL','Tất cả'], ['PENDING','Chờ xử lý'], ['IN_PROGRESS','Đang xử lý'],
  ['NEEDS_EVIDENCE','Cần bổ sung'], ['OVERDUE','Quá hạn'],
  ['COMPLETED','Đã giải quyết'], ['READ_ONLY','Lịch sử / chỉ xem'],
]
export function isIncidentQueue(value) {
  return Array.isArray(value) && value.every(row => row && Number.isSafeInteger(row.parcel_id) && row.parcel_id > 0
    && typeof row.order_code === 'string' && row.order_code.length > 0 && typeof row.pending === 'boolean'
    && Array.isArray(row.flags) && row.flags.every(flag => typeof flag === 'string')
    && (row.request_types == null || (Array.isArray(row.request_types) && row.request_types.every(type => typeof type === 'string'))))
}
export function incidentBucket(row) {
  if (row?.operations?.business_write_allowed !== true) return 'READ_ONLY'
  const flags = Array.isArray(row.flags) ? row.flags : []
  if (!row.pending && ['DELIVERED','RETURNED','CANCELLED'].includes(row.job_status)) return 'COMPLETED'
  if (flags.includes('OVERDUE')) return 'OVERDUE'
  if (flags.includes('NEEDS_EVIDENCE')) return 'NEEDS_EVIDENCE'
  if (flags.some(x=>['EXECUTED','IN_PROGRESS','WAIT_CUSTOMER','WAIT_REVIEW','WAIT_REFUND','APPROVED'].includes(x))) return 'IN_PROGRESS'
  if (['RETURN_PENDING','PICKED_UP','DELIVERING'].includes(row.job_status)) return 'IN_PROGRESS'
  return 'PENDING'
}
export function filterIncidentRows(rows, { bucket='ALL', type='ALL', query='' }={}) {
  if (!Array.isArray(rows)) return []
  const normalize = value => String(value??'').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/đ/g,'d')
  const needle = normalize(query.trim()).slice(0,200)
  return rows.filter(row => (bucket==='ALL'||incidentBucket(row)===bucket)
    &&(type==='ALL'||row.flags?.includes(type)||row.request_types?.includes(type))
    &&(!needle||normalize([row.parcel_id,row.order_code,row.shop].join(' ')).includes(needle)))
}
