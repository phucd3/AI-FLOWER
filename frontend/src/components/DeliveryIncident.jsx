import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, COMMERCIAL_LIVE } from '../services/api'
import { useStore } from '../context/StoreContext'
import { durationMinutes, recordActionAvailable } from '../utils/roleWorkspace'
import { vietnamDateTime } from '../utils/vietnamTime'
import { money, status } from './FinanceMISParts'
import AuthorizedDeliveryPhoto from './AuthorizedDeliveryPhoto'
import './financialMIS.css'

const kinds = {
  REPORT: 'Báo sự cố', CHANGE_DRIVER: 'Đề nghị đổi tài xế', RESCHEDULE: 'Đề nghị đổi lịch',
  REDELIVER: 'Đề nghị giao lại', CANCEL_REFUND: 'Yêu cầu hủy hoặc hoàn tiền',
  COD_ADVANCE: 'Xử lý khoản ứng tài xế', DAMAGED: 'Báo hàng hư hỏng',
}
const reasons = {
  NO_DRIVER_AVAILABLE: 'Không có tài xế nhận trước hạn điều phối',
  ASSIGNMENT_TIMEOUT: 'Tài xế hết thời gian nhận chuyến', RECIPIENT_UNAVAILABLE: 'Khách chưa có mặt',
  ADDRESS_NOT_FOUND: 'Chưa tìm được địa chỉ', DELIVERY_REFUSED: 'Khách từ chối nhận',
  ACCESS_BLOCKED: 'Không vào được điểm giao', OTHER: 'Lý do khác',
}
const states = {
  PENDING: 'Chờ tiếp nhận', IN_PROGRESS: 'Đang xử lý', WAIT_CUSTOMER: 'Chờ khách', WAIT_REVIEW: 'Chờ duyệt',
  SUPERSEDED: 'Đã có hồ sơ bổ sung', NEEDS_EVIDENCE: 'Cần bổ sung chứng từ', APPROVED: 'Đã duyệt, chờ thực hiện', EXECUTED: 'Đã thực hiện', COMPLETED: 'Hoàn tất', REJECTED: 'Đã từ chối',
  APPLIED: 'Đã thực hiện', REFUND_APPROVED: 'Đã xác nhận hồ sơ hoàn', REFERRED: 'Đang xử lý',
}
const historyLabels = {
  INCIDENT_SCHEDULE_PROPOSED: 'Đề xuất lịch', INCIDENT_SCHEDULE_ACCEPTED: 'Khách xác nhận lịch',
  DELIVERY_RETRY_STARTED: 'Mở lần giao mới', FAILED_DELIVERY_RETURN_STARTED: 'Báo giao thất bại',
  FAILED_DELIVERY_RETURNED: 'Đã trả hàng', FAILED_RETURN_REFUNDED: 'Đã hoàn ví', ADMIN_PREPAID_CANCELLED: 'Hủy trả trước',
  ADMIN_INCIDENT_CANCELLED: 'Hủy COD', ADMIN_DRIVER_RELEASED: 'Trả chuyến về hàng chờ',
  ADMIN_INCIDENT_DRIVER_ASSIGNED: 'Phân công tài xế', INCIDENT_RETURN_INSPECTED: 'Nhà bán kiểm hàng trả',
}

function ActionForm({ title, action, busy, submit, children, maxLength = 300 }) {
  return <details className="incidentAction">
    <summary>{title}</summary>
    <form onSubmit={event => {
      event.preventDefault()
      if (busy) return
      const form = event.currentTarget
      submit(new FormData(form), form)
    }}>
      {children}
      <label>Lý do<textarea name="reason" minLength={5} maxLength={maxLength} required/></label>
      <button type="submit" className="secondary smallBtn" disabled={busy}>{action || title}</button>
    </form>
  </details>
}

function ProposalForm({ data, item, busy, run }) {
  const retry = item.kind === 'REDELIVER'
  if (retry ? !data.can_prepare_redelivery : !data.can_schedule) return null
  return <ActionForm title={retry ? 'Lập lịch giao lại' : 'Lập lịch mới'} action="Gửi khách xác nhận" busy={busy} submit={(values, form) =>
    run(() => api.proposeIncidentSchedule(data.parcel_id, {
      day: values.get('day'), slot: values.get('slot'), reason: values.get('reason').trim(), request_id: item.id,
      return_photo_id: retry ? Number(values.get('photo')) : undefined,
      reuse_verified: retry && values.has('reuse'),
    }), form)}>
    <label>Ngày giao mới<input type="date" name="day" required/></label>
    <label>Khung một giờ (giờ Việt Nam)<input name="slot" defaultValue="09:00-10:00"
      pattern="[0-9]{2}:[0-9]{2}-[0-9]{2}:[0-9]{2}" required/></label>
    {['EXPRESS', 'FAST'].includes(data.delivery_mode) && <small>Hạn Express tính 120 phút từ đầu khung khách chọn.</small>}
    {retry && <>
      <label>Ảnh trả tại shop<select name="photo" required defaultValue="">
        <option value="">Chọn chứng từ</option>{data.return_evidence.map(photo => <option key={photo.id} value={photo.id}>Ảnh #{photo.id}</option>)}
      </select></label>
      <label className="incidentCheck check-card"><input name="reuse" type="checkbox" required/> Đã đối chiếu đủ số lượng và hoa trả về đạt chất lượng để dùng lại.</label>
      <small>Tiền thu thêm từ khách {money(0)}. Lần giao mới dùng hàng đã giữ và phần phí giao đã thanh toán.</small>
    </>}
  </ActionForm>
}

const caseMoney = value => value == null ? 'Chưa xác minh' : money(value)

function PrepaidCases({ cases, busy, run }) {
  const submit = (item, state, values, form) => run(() => api.adminDecideReconciliation(item.id, {
    status: state, reason: state === 'APPLIED' ? 'EVIDENCE_VERIFIED' : 'EVIDENCE_REJECTED',
    evidence_ref: values.get('reason').trim(),
    ...(state === 'APPLIED' ? { verified_amount: values.get('amount'),
      ...(item.channel === 'PAYOS' ? { movement_ref: values.get('movement').trim() } : {}) } : {}),
  }), form)
  return cases.map(item => <div className="incidentCase" key={item.id}>
    <p>{item.channel ? status(item.channel) : 'Chưa xác minh phương thức'} · {caseMoney(item.amount)} ({caseMoney(item.goods)} hàng + {caseMoney(item.freight)} phí giao) · {states[item.status] || 'Chưa xác minh trạng thái'} · Lập bởi #{item.maker_id}{item.reviewer_id && ' · Duyệt bởi #' + item.reviewer_id}</p>
    {item.read_only_reason && <p role="status">{item.read_only_reason}</p>}
    {item.evidence_ref && <small>Chứng từ lập hồ sơ: {item.evidence_ref}</small>}
    {item.can_decide && item.staged_payos && <Link to={`/admin?tab=sellerFinance&case=${item.id}`}>Mở hồ sơ duyệt và xác nhận chuyển tiền</Link>}
    {item.can_decide && !item.staged_payos && <>
      <ActionForm title="Đối chiếu hoàn và hủy kiện" action="Xác nhận thực hiện" busy={busy} maxLength={100}
        submit={(values,form) => {
          if (window.confirm('Xác nhận hồ sơ ' + money(item.amount) + ' và hủy kiện?')) submit(item, 'APPLIED', values, form)
        }}>
        <label>Số tiền kiểm chứng (VND)<input type="number" name="amount" min="0.01" step="0.01" required/></label>
        {item.channel === 'PAYOS' && <>
          <small>Nhập mã giao dịch hoàn đã kiểm trên chứng từ ngoài hệ thống.</small>
          <label>Mã giao dịch đã hoàn<input name="movement" minLength={5} maxLength={100} required/></label>
        </>}
      </ActionForm>
      <ActionForm title="Từ chối hồ sơ tài chính" busy={busy} maxLength={100}
        submit={(values,form) => submit(item,'REJECTED',values,form)}/>
    </>}
  </div>)
}

export default function DeliveryIncident({ parcelId, onClose, onDispatch, admin = false, onChange, embedded = false }) {
  const { storefrontMode, storefrontModeStatus } = useStore()
  const dialog = useRef(null)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const operationPending = useRef(false)
  const [needsReview, setNeedsReview] = useState(false)
  const writeAllowed = recordActionAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus, data, 'business_write_allowed')
  const pendingRequest = data?.requests?.find(item => !['COMPLETED','EXECUTED','REJECTED','SUPERSEDED','APPLIED'].includes(item.status))
  const reload = async () => {
    try {
      setData(await api.deliveryIncident(parcelId))
      setNeedsReview(false)
      setError('')
    } catch {
      setError('Chưa tải được trạng thái hồ sơ. Hãy kiểm tra lại.')
    }
  }
  useEffect(() => {
    let active = true
    if (!embedded) dialog.current?.showModal()
    api.deliveryIncident(parcelId).then(value => { if (active) setData(value) })
      .catch(err => { if (active) setError(err.message) })
    return () => { active = false }
  }, [parcelId, embedded])
  const run = async (operation, form) => {
    if (operationPending.current || needsReview || !writeAllowed) return
    operationPending.current = true
    setBusy(true); setError('')
    let committed = false
    try {
      await operation()
      committed = true
      form?.reset()
      setData(await api.deliveryIncident(parcelId))
      onChange?.()
    } catch (error) {
      if (committed || !error.status || error.status >= 500 || error.status === 408) {
        setNeedsReview(true)
        setError(committed ? 'Đã ghi nhận thao tác. Hãy tải lại hồ sơ để kiểm tra.'
          : 'Chưa rõ kết quả thao tác. Hãy kiểm tra hồ sơ trước khi thử lại.')
      } else {
        setError(error.message)
      }
    } finally {
      operationPending.current = false
      setBusy(false)
    }
  }
  const review = (item, decision, values, form) => run(
    () => api.reviewDeliveryIncident(parcelId,item.id,decision,values.get('reason').trim()), form)
  const Container = embedded ? 'article' : 'dialog'
  return <Container ref={dialog} className={embedded ? 'deliveryIncident deliveryIncidentEmbedded' : 'deliveryIncident'} aria-label="Xử lý sự cố giao hàng" onCancel={onClose}>
    <header><h3>{data?.order_code || 'Sự cố giao hàng'} · kiện #{parcelId}</h3>{!embedded && <button type="button" className="secondary" onClick={onClose}>Đóng</button>}</header>
    {error && <p role="alert">{error}</p>}
    {needsReview && <button type="button" className="secondary" onClick={reload}>Kiểm tra lại hồ sơ</button>}
    {!data && !error && <p role="status">Đang tải chuyến giao…</p>}
    {data && <>
      {data.operations?.locked_reason && <p className="roleLockNotice">{data.operations.locked_reason} Chỉ tra cứu hồ sơ và bằng chứng.</p>}
      {data.operations?.incident_locked_reason && <p className="roleLockNotice">{data.operations.incident_locked_reason}</p>}
      <dl>
        <div><dt>Chuyến</dt><dd>{data.job_id ? '#' + data.job_id + ' · Lần ' + data.attempt_count + ' · ' + status(data.job_status) : 'Chưa có'}</dd></div>
        <div><dt>Cửa hàng / Khách</dt><dd>{data.shop || '—'} · {data.customer || '—'}</dd></div>
        <div><dt>Tài xế và ETA</dt><dd>{data.driver || 'Chưa phân công'}{data.eta_minutes == null ? '' : ' · ' + durationMinutes(data.eta_minutes)}</dd></div>
        <div><dt>Hạn giao</dt><dd>{vietnamDateTime(data.sla_end_at)} · {status(data.sla_status)}{data.sla_minutes != null && ' · ' + durationMinutes(data.sla_minutes)}</dd></div>
        <div><dt>Nguyên nhân</dt><dd>{reasons[data.reason_code] || 'Chưa có ghi nhận'} · {data.failed_attempts} lần giao lỗi · {data.assignment_timeouts} lần hết hạn nhận chuyến</dd></div>
        <div><dt>Phụ trách xử lý</dt><dd>{pendingRequest?.reviewer_id ? `Người tiếp nhận #${pendingRequest.reviewer_id}` : pendingRequest?.status === 'NEEDS_EVIDENCE' ? 'Nhà bán bổ sung chứng từ' : pendingRequest?.status === 'WAIT_CUSTOMER' ? 'Khách hàng xác nhận lịch' : pendingRequest ? 'Admin tiếp nhận hồ sơ' : 'Chưa ghi nhận người tiếp nhận'}</dd></div>
        <div><dt>Bước tiếp theo</dt><dd>{data.operations?.locked_reason || pendingRequest?.next_step || 'Đối chiếu trạng thái, lịch sử và chứng từ trước khi chọn thao tác được phép.'}</dd></div>
        <div><dt>Tiền ảnh hưởng</dt><dd>{money(Number(data.goods_vnd || 0) + Number(data.fee_vnd || 0))} · {status(data.payment_method)} · {status(data.payment_status)}</dd></div>
        {data.refund && <div><dt>Hoàn tiền</dt><dd>{data.refund.status === 'REFUNDED' ? 'Đã hoàn ' + money(data.refund.amount)
          : data.refund.eligible ? (data.use_explicit_failed_refund ? 'Trần xem xét ' : 'Đủ điều kiện ') + money(data.refund.amount)
            + (data.use_explicit_failed_refund ? ' · Tính riêng tiền hàng và phí giao theo hồ sơ' : data.refund.pending_approval ? ' · Chờ người thứ hai xác nhận' : '') : data.refund.reason || 'Cần đối soát trước khi hoàn'}</dd></div>}
      </dl>
      {data.return_evidence?.length > 0 && <details className="incidentAction"><summary>Ảnh trả hàng ({data.return_evidence.length})</summary>
        <div className="incidentProofs">{data.return_evidence.map(photo => <AuthorizedDeliveryPhoto key={photo.id}
          url={photo.url} alt={'Ảnh trả hàng #' + photo.id} className="sellerCodEvidence"/>)}</div>
      </details>}
      {data.cod && <p>Ứng hoa {money(data.cod.advance_amount)} · {data.cod.return_confirmed ? 'Tài xế đã xác nhận nhận hoàn ứng' : data.cod.return_reported ? 'Chờ tài xế xác nhận' : data.cod.return_due ? 'Còn phải hoàn ứng ' + money(data.cod.return_amount) : 'Chưa đến bước hoàn ứng'} · Thu khách: {status(data.cod.collection_state) || 'Chưa báo'}</p>}
      {data.return_inspection && <p>Kiểm hàng #{data.return_inspection.id} · {({GOOD:'Đạt',DAMAGED:'Hư hỏng',INCOMPLETE:'Thiếu hàng'})[data.return_inspection.condition]} · {data.return_inspection.reason}</p>}
      {data.can_inspect_return && <ActionForm title="Xác nhận tình trạng hàng trả" busy={busy || needsReview} submit={(values,form) =>
        run(() => api.inspectIncidentReturn(parcelId,{photo_id:Number(values.get('photo')),condition:values.get('condition'),reason:values.get('reason')}),form)}>
        <label>Ảnh trả hàng<select name="photo">{data.return_evidence.map(item => <option value={item.id} key={item.id}>Ảnh #{item.id}</option>)}</select></label>
        <label>Tình trạng<select name="condition"><option value="GOOD">Đủ và đạt chất lượng</option><option value="DAMAGED">Hư hỏng</option><option value="INCOMPLETE">Thiếu hàng</option></select></label>
      </ActionForm>}
      {data.schedule_proposal && <p role="status">Chờ khách xác nhận {data.schedule_proposal.day} · {data.schedule_proposal.slot}.</p>}
      {admin && data.can_assign && onDispatch && <button type="button" className="secondary smallBtn" onClick={() => onDispatch(data.job_id, true)}>Mở phân công tài xế</button>}
      {writeAllowed && data.can_request_incident === true && data.job_id && !['DELIVERED', 'CANCELLED'].includes(data.parcel_status) && <ActionForm title="Tạo yêu cầu" action="Gửi yêu cầu" busy={busy || needsReview}
        submit={(values,form) => run(() => api.requestDeliveryIncident(parcelId,values.get('kind'),values.get('reason').trim()),form)}>
        <label>Loại yêu cầu<select name="kind">{Object.entries(kinds).map(([key,label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      </ActionForm>}
      {data.can_release && <ActionForm title="Đưa về hàng chờ phân công" busy={busy || needsReview} submit={(values,form) =>
        run(() => api.adminReleaseDriver(data.job_id,values.get('reason').trim()),form)}/>}
      {data.can_cancel_unpaid && <ActionForm title="Hủy COD chưa thu tiền" busy={busy || needsReview} submit={(values,form) => {
        if (window.confirm('Hủy và giải phóng hàng đã giữ?')) run(() => api.cancelUnpaidIncident(parcelId,values.get('reason').trim()),form)
      }}/>}
      {admin && data.can_finance_review && data.refund?.eligible && !data.refund.pending_approval && <ActionForm title="Thực hiện hoàn ví" busy={busy || needsReview} submit={(values,form) => {
        if (window.confirm('Hoàn ' + money(data.refund.amount) + ' về ví khách?'))
          run(() => api.adminRefundFailedReturn(data.job_id,values.get('reason').trim()),form)
      }}/>}
      {!!data.requests.length && <ul className="incidentHistory">{data.requests.map(item => <li key={item.id}>
        <strong>{kinds[item.kind]} · {states[item.status] || item.status}</strong>
        <span>Người gửi #{item.actor_user_id} · {vietnamDateTime(item.created_at)} · {item.reason}</span>
        {item.reviewer_id && <span>Người xét #{item.reviewer_id} · {vietnamDateTime(item.reviewed_at)} · {item.review_reason}</span>}
        <small>{item.next_step}</small>
        {writeAllowed && data.can_request_incident === true && !admin && item.status === 'NEEDS_EVIDENCE' && <ActionForm title="Gửi thông tin bổ sung" busy={busy || needsReview}
          submit={(values,form) => run(() => api.requestDeliveryIncident(parcelId,item.kind,values.get('reason').trim(),item.id),form)}/>}

        {admin && ['PENDING','IN_PROGRESS','WAIT_CUSTOMER'].includes(item.status) && <>
          {item.can_review && <ActionForm title="Tiếp nhận" busy={busy || needsReview} submit={(values,form) => review(item,'REFERRED',values,form)}/>}
          {item.can_review && <ActionForm title="Yêu cầu bổ sung chứng từ" busy={busy || needsReview} submit={(values,form) => review(item,'NEEDS_EVIDENCE',values,form)}/>}
          {item.can_reject && <ActionForm title="Từ chối yêu cầu" busy={busy || needsReview} submit={(values,form) => review(item,'REJECTED',values,form)}/>}
          {item.kind === 'CANCEL_REFUND' && item.different_reviewer && data.can_finance_review && !data.use_explicit_failed_refund && ['PENDING','IN_PROGRESS'].includes(item.status) && data.refund?.eligible && data.refund.pending_approval && <ActionForm title="Duyệt hoàn ví" busy={busy || needsReview}
            submit={(values,form) => review(item,'REFUND_APPROVED',values,form)}/>}
          {item.kind === 'CANCEL_REFUND' && data.can_prepare_failed_refund && <ActionForm title="Lập hồ sơ hoàn sau trả hàng" busy={busy || needsReview} maxLength={40}
            submit={(values,form) => run(() => api.submitFailedIncidentRefund(parcelId,{request_id:item.id,
              goods:values.get('goods'), freight:values.get('freight'), reason:values.get('reason'), evidence:values.get('evidence')}),form)}>
            <small>Đối chiếu trách nhiệm và chính sách trước khi xác định phần phí giao được hoàn.</small>
            <label>Tiền hàng hoàn (VND)<input name="goods" type="number" min="0" max={data.goods_vnd} step=".01" required/></label>
            <label>Phí giao hoàn (VND)<input name="freight" type="number" min="0" max={data.fee_vnd} step=".01" required/></label>
            <label>Mã chứng từ<input name="evidence" minLength={5} maxLength={100} required/></label>
          </ActionForm>}
          {item.kind === 'CANCEL_REFUND' && data.can_prepare_prepaid_cancel && <ActionForm title="Lập hồ sơ hủy trả trước" busy={busy || needsReview} maxLength={40}
            submit={(values,form) => run(() => api.submitPrepaidCancellation(parcelId,item.id,values.get('reason').trim(),values.get('evidence').trim()),form)}>
            <label>Mã chứng từ lập hồ sơ<input name="evidence" minLength={5} maxLength={100} required/></label>
          </ActionForm>}
          {['RESCHEDULE','REDELIVER'].includes(item.kind) && item.different_reviewer && item.status !== 'WAIT_CUSTOMER' && <ProposalForm data={data} item={item} busy={busy || needsReview} run={run}/>}
        </>}
      </li>)}</ul>}
      <PrepaidCases cases={data.prepaid_cases || []} busy={busy || needsReview} run={run}/>
      {data.history?.length > 0 && <details className="incidentAction"><summary>Lịch sử chuyến và SLA</summary>
        <ol className="incidentHistory">{data.history.map(event => <li key={event.id}>
          <strong>{historyLabels[event.type] || event.type}</strong>
          <span>{vietnamDateTime(event.at)}{event.actor_id && ' · #' + event.actor_id}</span>
          {event.previous && <small>Hạn cũ {vietnamDateTime(event.previous.sla_end)}{event.previous.sla_breached && ' · Đã vi phạm'}</small>}
          {event.updated && <small>Hạn mới {vietnamDateTime(event.updated.sla_end)}</small>}
        </li>)}</ol></details>}
    </>}
  </Container>
}
