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
  const [loadError, setLoadError] = useState('')
  const loadFailed = Boolean(loadError)
  const [busyId, setBusyId] = useState(null)
  const [invalidId, setInvalidId] = useState(null)
  const [decisionError, setDecisionError] = useState(null)
  const [notice, setNotice] = useState('')
  const [evidence, setEvidence] = useState(null)
  const reportRequest = useRef(null)

  const load = async () => {
    if (!reportRequest.current) return
    reportRequest.current.abort()
    const controller = new AbortController()
    reportRequest.current = controller
    const { signal } = controller
    setLoading(true)
    try {
      const data = await api.adminCODCollectionReports(signal)
      if (!signal.aborted) {
        setReports(data)
        setLoadError('')
      }
    } catch (error) {
      if (!signal.aborted) setLoadError(error.status === 429 ? error.message : 'Chưa tải được báo cáo COD. Chọn Làm mới để thử lại.')
    } finally {
      if (!signal.aborted) setLoading(false)
    }
  }
  useEffect(() => {
    reportRequest.current = new AbortController()
    load()
    return () => {
      reportRequest.current?.abort()
      reportRequest.current = null
    }
  }, [])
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

  async function settleDirect(event, report) {
    event.preventDefault()
    if (busyId !== null || loading || loadFailed || report.can_direct_settle !== true) return
    const fields = Object.fromEntries(new FormData(event.currentTarget))
    setBusyId(report.report_id); setDecisionError(null); setNotice('')
    try {
      const result = await api.adminSettleParcel(report.seller_order_id, {
        custody: 'DIRECT', evidence_ref: fields.evidence_ref,
        shipping_cost: fields.shipping_cost, confirmed_amount: report.amount,
      }, { title: 'Đối soát COD trực tiếp', reference: 'Kiện #' + report.seller_order_id,
           amount: report.amount, recipient: 'Seller của kiện #' + report.seller_order_id })
      if (Number(result.credit) !== 0 || result.custody !== 'DIRECT') throw new Error('Unexpected COD custody')
      setNotice('Đã đối soát COD trực tiếp. Không ghi có ví hoặc tạo chuyển khoản.')
      await load()
    } catch { setDecisionError(report.report_id) }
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
      {loadFailed && <p className="formError" role="alert">{loadError}{reports.length > 0 && ' Danh sách bên dưới thuộc lần tải trước.'}</p>}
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
              <button type="button" className="secondary workflowButton" onClick={() => setEvidence(report)}>
                <Image size={15} aria-hidden="true"/> Xem chứng từ
              </button>
            </div>}
          </div>
          {report.status === 'PENDING' && report.business_write_allowed === false ? <p role="status">Hồ sơ lịch sử đang chờ đối soát; chưa cho phép thay đổi.</p> : report.status === 'PENDING' ? <div className="codDecision">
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
          {report.can_direct_settle === true && <form className="codDecision" aria-label={'Đối soát COD trực tiếp kiện ' + report.seller_order_id}
            onSubmit={event => settleDirect(event, report)}>
            <p>Chỉ ghi nhận tiền đã được đối chiếu ngoài ví. Thao tác không chuyển tiền.</p>
            <label>Chi phí giao đã xác minh (VND)<input name="shipping_cost" type="number" min="0" step="1" required
              defaultValue={report.shipping_charge} disabled={busyId !== null}/></label>
            <label>Mã chứng từ đối soát<input name="evidence_ref" required minLength={3} maxLength={100}
              autoComplete="off" disabled={busyId !== null}/></label>
            <button type="submit" className="secondary workflowButton" disabled={busyId !== null || loading || loadFailed}>Ghi nhận đối soát COD</button>
            {decisionError === report.report_id && <p className="formError" role="alert">Chưa ghi nhận đối soát. Làm mới để kiểm tra trạng thái trước khi thử lại.</p>}
          </form>}
          {report.direct_settled === true && <p role="status">Đã đối soát COD trực tiếp · Không ghi có ví.</p>}
        </article>)}
    </div>
    {evidence && <EvidenceDialog report={evidence} close={() => setEvidence(null)}/>}
  </section>
}
