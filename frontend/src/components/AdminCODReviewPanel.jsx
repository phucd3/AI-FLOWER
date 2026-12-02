import { useEffect, useRef, useState } from 'react'
import { Check, ClipboardCheck, Image, RefreshCw, X } from 'lucide-react'
import { api } from '../services/api'
import AuthorizedDeliveryPhoto from './AuthorizedDeliveryPhoto'
import '../admin-workflow.css'

const kinds = {
  DRIVER_ADVANCE: 'Tài xế ứng tiền hoa cho shop',
  SELLER_ADVANCE_RECEIPT: 'Shop báo nhận tiền ứng',
  DRIVER_COLLECTION: 'Tài xế thu tiền khách',
  LEGACY_COLLECTION: 'Chứng từ thu hộ cũ',
}
const outcomes = { COLLECTED: 'Đã nhận tiền', NOT_COLLECTED: 'Chưa nhận tiền' }
const reasons = {
  FULL_AMOUNT_COLLECTED: 'Đã nhận đủ tiền',
  RECIPIENT_DID_NOT_PAY: 'Người nhận chưa thanh toán',
  PARTIAL_AMOUNT: 'Chỉ nhận một phần',
  OTHER: 'Lý do khác',
}
const labels = { PENDING: 'Chờ duyệt', APPROVED: 'Đã duyệt', REJECTED: 'Bị từ chối' }
const money = value => value == null ? '—' : Number(value).toLocaleString('vi-VN') + ' ₫'
const reviewedTime = value => new Intl.DateTimeFormat('vi-VN', {
  dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Ho_Chi_Minh',
}).format(new Date(/[zZ]|[+-]\d{2}:\d{2}$/.test(value) ? value : value + 'Z'))

function EvidenceDialog({ report, close }) {
  const ref = useRef(null)
  useEffect(() => {
    const dialog = ref.current
    dialog.showModal()
    return () => { if (dialog.open) dialog.close() }
  }, [])

  return <dialog ref={ref} className="codEvidenceDialog" aria-labelledby="cod-evidence-title" onClose={() => { if (!ref.current?.open) close() }}>
    <div className="codDialogHead">
      <h3 id="cod-evidence-title">Chứng từ báo cáo #{report.report_id}</h3>
      <button autoFocus type="button" className="secondary workflowButton" aria-label="Đóng chứng từ" onClick={() => ref.current.close()}>
        <X size={17} aria-hidden="true"/> Đóng
      </button>
    </div>
    <AuthorizedDeliveryPhoto url={report.evidence_url} alt={'Chứng từ gốc #' + report.report_id}
      className="codEvidenceFull"/>
  </dialog>
}

function CODAmounts({ report }) {
  const difference = report.amount != null && report.expected_amount != null
    ? Number(report.amount) - Number(report.expected_amount) : null
  return <dl className="codAmounts">
    <div><dt>Tiền báo cáo</dt><dd>{money(report.amount)}</dd></div>
    <div><dt>Cần đối chiếu</dt><dd>{money(report.expected_amount)}</dd></div>
    <div data-difference={difference == null || difference === 0 ? undefined : true}>
      <dt>Chênh lệch</dt><dd>{difference == null ? '—' : (difference > 0 ? '+' : '') + money(difference)}</dd>
    </div>
  </dl>
}

export default function AdminCODReviewPanel({ focusReport }) {
  const [reports, setReports] = useState([])
  const [filter, setFilter] = useState('ALL')
  const [drafts, setDrafts] = useState({})
  const [loading, setLoading] = useState(true)
  const [loadFailed, setLoadFailed] = useState(false)
  const [busyId, setBusyId] = useState(null)
  const [invalidId, setInvalidId] = useState(null)
  const [decisionError, setDecisionError] = useState(null)
  const [notice, setNotice] = useState('')
  const [evidence, setEvidence] = useState(null)

  const load = async () => {
    setLoading(true)
    try { setReports(await api.adminCODCollectionReports()); setLoadFailed(false) }
    catch { setLoadFailed(true) }
    finally { setLoading(false) }
  }
  useEffect(() => { load() }, [])
  useEffect(() => {
    if (focusReport != null) document.getElementById('cod-report-' + focusReport)?.scrollIntoView({ block: 'center' })
  }, [focusReport, reports])

  async function review(reportId, approved) {
    if (busyId !== null || loading || loadFailed) return
    const reason = (drafts[reportId] || '').trim()
    if (reason.length < 5) {
      setInvalidId(reportId)
      document.getElementById('cod-review-reason-' + reportId)?.focus()
      return
    }
    setInvalidId(null)
    setBusyId(reportId)
    setDecisionError(null)
    setNotice('')
    try {
      const report = reports.find(item => item.report_id === reportId)
      await api.adminReviewCODCollection(reportId, { approved, reason }, {
        title: approved ? 'Duyệt chứng từ thu COD' : 'Từ chối chứng từ thu COD',
        reference: '#' + reportId, amount: report.amount, recipient: 'Kiện #' + report.seller_order_id,
      })
      setReports(current => current.map(row => row.report_id === reportId
        ? { ...row, status: approved ? 'APPROVED' : 'REJECTED', review_reason: reason } : row))
      setDrafts(current => ({ ...current, [reportId]: '' }))
      setNotice((approved ? 'Đã duyệt báo cáo #' : 'Đã từ chối báo cáo #') + reportId + '.')
      await load()
    } catch { setDecisionError(reportId) }
    finally { setBusyId(null) }
  }

  const pending = reports.filter(row => row.status === 'PENDING')
  const history = reports.filter(row => row.status !== 'PENDING')
  const visible = filter === 'PENDING' ? pending : filter === 'HISTORY' ? history : [...pending, ...history]

  return <section className="admin-card codReview adminWorkflow" aria-labelledby="cod-review-title">
    <div className="admin-card-header">
      <div>
        <h3 id="cod-review-title" className="admin-card-title"><ClipboardCheck size={19} aria-hidden="true"/> Đối soát COD</h3>
        <p className="admin-card-sub">Kiểm tra tiền ứng và tiền thu từ khách theo từng chứng từ.</p>
      </div>
      <button type="button" className="secondary workflowButton" onClick={load} disabled={loading || busyId !== null}>
        <RefreshCw size={16} aria-hidden="true"/> Làm mới
      </button>
    </div>
    <div className="admin-card-body codReviewBody">
      {loadFailed && <p className="formError" role="alert">Chưa tải được báo cáo COD. Chọn Làm mới để thử lại.</p>}
      {notice && <p className="formSuccess" role="status">{notice}</p>}
      {reports.length > 0 && <div className="codFilters" role="group" aria-label="Lọc báo cáo COD">
        {[['ALL', 'Tất cả', reports.length], ['PENDING', 'Chờ duyệt', pending.length],
          ['HISTORY', 'Đã xử lý', history.length]].map(([value, label, total]) =>
          <button type="button" key={value} aria-pressed={filter === value} onClick={() => setFilter(value)}>
            {label} <span>{total}</span>
          </button>
        )}
      </div>}
      {loading && !reports.length ? <p role="status">Đang tải báo cáo…</p>
        : visible.length === 0 && !loadFailed ? <p className="workflowEmpty">
          {reports.length ? 'Không có báo cáo ở trạng thái này.' : 'Chưa có báo cáo COD.'}
        </p> : visible.map(report => <article className="codReport" key={report.report_id} id={`cod-report-${report.report_id}`}>
          <div className="codReportMain">
            <div className="codReportContent">
              <div className="codReportHead">
                <span className="codReportId">Báo cáo #{report.report_id} · {report.seller_order_id
                  ? 'Kiện hàng #' + report.seller_order_id : 'Chuyến #' + (report.delivery_job_id ?? '—')}</span>
                <span className={'codStatus codStatus-' + report.status}>
                  <span className="workflowSrOnly">Trạng thái: </span>{labels[report.status] || 'Chưa rõ'}
                </span>
              </div>
              <h4>{kinds[report.kind] || 'Chứng từ chưa phân loại'}</h4>
              <CODAmounts report={report}/>
              {(report.outcome || report.reason_code) && <p className="codOutcome">
                {[outcomes[report.outcome] || (report.outcome ? 'Kết quả khác' : ''),
                  reasons[report.reason_code] || (report.reason_code ? 'Lý do khác' : '')].filter(Boolean).join(' · ')}
              </p>}
            </div>
            {report.evidence_url && <div className="codEvidence">
              <AuthorizedDeliveryPhoto url={report.evidence_url} alt={'Bằng chứng COD #' + report.report_id} className="codEvidenceThumb"/>
              <button type="button" className="secondary workflowButton" onClick={() => setEvidence(report)}>
                <Image size={15} aria-hidden="true"/> Xem chứng từ
              </button>
            </div>}
          </div>
          {report.status === 'PENDING' ? <div className="codDecision">
            <label htmlFor={'cod-review-reason-' + report.report_id}>Lý do quyết định</label>
            <textarea id={'cod-review-reason-' + report.report_id} aria-label={'Lý do duyệt báo cáo ' + report.report_id}
              rows={2} maxLength={500} disabled={busyId !== null}
              aria-invalid={invalidId === report.report_id || undefined}
              aria-describedby={invalidId === report.report_id ? 'cod-review-error-' + report.report_id : undefined}
              value={drafts[report.report_id] || ''}
              placeholder="Ghi căn cứ đối chiếu hoặc lý do từ chối"
              onChange={event => {
                if (invalidId === report.report_id) setInvalidId(null)
                setDrafts(current => ({ ...current, [report.report_id]: event.target.value }))
              }}/>
            {invalidId === report.report_id && <small id={'cod-review-error-' + report.report_id} role="alert">
              Nhập lý do ít nhất 5 ký tự cho quyết định.
            </small>}
            {decisionError === report.report_id && <p className="formError" role="alert">Chưa lưu được quyết định. Làm mới để kiểm tra trạng thái trước khi thử lại.</p>}
            <div className="workflowActions">
              <button type="button" className="secondary workflowButton" disabled={loading || loadFailed || busyId !== null}
                onClick={() => review(report.report_id, false)}>Từ chối</button>
              <button type="button" className="primary workflowButton" disabled={loading || loadFailed || busyId !== null}
                onClick={() => review(report.report_id, true)}>
                <Check size={16} aria-hidden="true"/>{busyId === report.report_id ? 'Đang xử lý…' : 'Duyệt'}
              </button>
            </div>
          </div> : (report.review_reason || report.reviewed_at) && <div className="codHistory">
            {report.review_reason && <p><strong>Lý do quyết định</strong> {report.review_reason}</p>}
            {report.reviewed_at && <small>{reviewedTime(report.reviewed_at)}</small>}
          </div>}
        </article>)}
    </div>
    {evidence && <EvidenceDialog report={evidence} close={() => setEvidence(null)}/>}
  </section>
}
