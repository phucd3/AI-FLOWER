import { CheckCircle2, ClipboardList, Clock3, RefreshCw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../services/api'
import { toast } from '../../utils/toast'
import ToastHost from '../ToastHost'
import ApprovalDecisionPanel from './ApprovalDecisionPanel'
import ApprovalDetailCard from './ApprovalDetailCard'
import ApprovalQueueList from './ApprovalQueueList'
import EmptyState from './EmptyState'
import './approval.css'

const pageSize = 25
const initialFilters = { search: '', role: '', status: 'PENDING' }
const metrics = [
  ['Hồ sơ trên trang', ClipboardList, null],
  ['Chờ xét duyệt', Clock3, 'PENDING'],
  ['Đã phê duyệt', CheckCircle2, 'APPROVED'],
]

function normalize(value) {
  return value.trim().toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '').replace(/đ/g, 'd')
}

export default function AdminOnboarding() {
  const [cursors, setCursors] = useState([0])
  const [queue, setQueue] = useState({ rows: [], loading: true, error: '' })
  const [filters, setFilters] = useState(initialFilters)
  const [selection, setSelection] = useState(null)
  const [view, setView] = useState({ id: null, detail: null, error: '' })
  const [queueRevision, setQueueRevision] = useState(0)
  const [detailRevision, setDetailRevision] = useState(0)
  const detailPanel = useRef(null)
  const queuePanel = useRef(null)
  const cursor = cursors.at(-1)
  const search = normalize(filters.search)
  const visibleRows = queue.rows.filter(row => (
    (!filters.role || row.role === filters.role) && (!filters.status || row.status === filters.status) &&
    normalize(row.name ?? '').includes(search)
  ))
  const selectedId = queue.loading ? null : (visibleRows.find(row => row.id === selection) ?? visibleRows[0])?.id
  const detail = view.id === selectedId ? view.detail : null
  const canAdvance = queue.rows.length === pageSize

  useEffect(() => {
    let live = true
    setQueue({ rows: [], loading: true, error: '' })
    api.listOnboarding(cursor)
      .then(rows => { if (live) setQueue({ rows, loading: false, error: '' }) })
      .catch(error => { if (live) setQueue({ rows: [], loading: false, error: error.message || 'Không tải được danh sách hồ sơ.' }) })
    return () => { live = false }
  }, [cursor, queueRevision])

  useEffect(() => {
    if (!selectedId) return
    let live = true
    setView({ id: selectedId, detail: null, error: '' })
    api.onboardingDetail(selectedId)
      .then(fresh => {
        if (!live) return
        setView({ id: selectedId, detail: fresh, error: '' })
        setQueue(previous => ({ ...previous, rows: previous.rows.map(row => row.id === fresh.id
          ? { ...row, status: fresh.status, reason: fresh.reason } : row) }))
      })
      .catch(error => { if (live) setView({ id: selectedId, detail: null, error: error.message || 'Không tải được hồ sơ.' }) })
    return () => { live = false }
  }, [selectedId, detailRevision])

  function refreshQueue() {
    setQueueRevision(value => value + 1)
  }

  function changeFilter(key, value) {
    setFilters(current => ({ ...current, [key]: value }))
    setSelection(null)
  }

  function changePage(forward) {
    setSelection(null)
    setView({ id: null, detail: null, error: '' })
    setQueue({ rows: [], loading: true, error: '' })
    setCursors(previous => forward ? [...previous, queue.rows.at(-1).id] : previous.slice(0, -1))
  }

  function jumpTo(panel) {
    panel.current?.focus({ preventScroll: true })
    panel.current?.scrollIntoView({ block: 'start' })
  }

  function select(id) {
    setSelection(id)
    if (window.matchMedia('(max-width: 760px)').matches) jumpTo(detailPanel)
  }

  async function save(payload) {
    let updated
    try {
      updated = await api.reviewOnboarding(detail.id, payload)
    } catch (error) {
      if (error.status !== 409) throw error
      toast.info('Hồ sơ đã thay đổi', 'Kiểm tra trạng thái mới trước khi đưa ra quyết định.')
      setDetailRevision(value => value + 1)
      return
    }
    const index = visibleRows.findIndex(row => row.id === updated.id)
    const remaining = [...visibleRows.slice(index + 1), ...visibleRows.slice(0, index)]
    const next = remaining.find(row => row.status === 'PENDING') ?? remaining[0]
    toast.success('Đã lưu quyết định', updated.name)
    if (!next && canAdvance && filters.status && filters.status !== updated.status) {
      changePage(true)
      return
    }
    setQueue(previous => ({ ...previous, rows: previous.rows.map(row => row.id === updated.id ? { ...row, ...updated } : row) }))
    setSelection(next?.id ?? updated.id)
    setDetailRevision(value => value + 1)
    detailPanel.current?.focus({ preventScroll: true })
  }

  return <section className="approval-workspace" aria-labelledby="approval-heading">
    <div className="approval-header">
      <div>
        <h2 id="approval-heading">Duyệt hồ sơ</h2>
        <p>Xem thông tin và quản lý hồ sơ Người bán, Tài xế.</p>
      </div>
      <button type="button" className="admin-btn admin-btn-secondary" onClick={refreshQueue} disabled={queue.loading}>
        <RefreshCw size={16} aria-hidden="true" /> Làm mới
      </button>
    </div>
    <div className="approval-metrics" aria-label="Thống kê trang hiện tại">
      {metrics.map(([label, Icon, status]) => <div className="approval-surface approval-metric" key={label}>
        <span className="approval-icon"><Icon size={18} aria-hidden="true" /></span>
        <div><span>{label}</span><strong>{queue.loading || queue.error ? '—' : (status ? queue.rows.filter(row => row.status === status).length : queue.rows.length)}</strong></div>
      </div>)}
    </div>
    <div className="approval-layout">
      <div ref={queuePanel} tabIndex={-1} className="approval-column">
        <ApprovalQueueList rows={visibleRows} selectedId={selectedId} onSelect={select} filters={filters}
          onFilter={changeFilter} page={cursors.length} loading={queue.loading} error={queue.error}
          canAdvance={canAdvance} onPrevious={() => changePage(false)} onNext={() => changePage(true)} onReload={refreshQueue} />
      </div>
      <section className="approval-detail approval-column" ref={detailPanel} tabIndex={-1} aria-label="Chi tiết hồ sơ">
        {detail ? <>
          <ApprovalDetailCard detail={detail} onBack={() => jumpTo(queuePanel)} />
          <ApprovalDecisionPanel key={`${detail.id}:${detail.status}`} detail={detail} onSave={save} />
        </> : <div className="approval-surface approval-section">
          {selectedId && view.id === selectedId && view.error
            ? <div role="alert"><p>{view.error}</p><button type="button" className="admin-btn admin-btn-secondary" onClick={() => setDetailRevision(value => value + 1)}>Tải lại hồ sơ</button></div>
            : selectedId ? <p className="approval-muted" role="status">Đang tải hồ sơ…</p> : <EmptyState title="Chọn hồ sơ để xem chi tiết" />}
        </div>}
      </section>
    </div>
    <ToastHost />
  </section>
}
