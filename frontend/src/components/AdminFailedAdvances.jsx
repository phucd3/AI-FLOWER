import { useEffect, useState } from 'react'
import { acknowledgeFinanceIntent, financeIntentSlot, submitFinanceIntent } from '../services/financeIntent'
import { useStore } from '../context/StoreContext'
import { api } from '../services/api'
import { vietnamDateTime } from '../utils/vietnamTime'
import AuthorizedDeliveryPhoto from './AuthorizedDeliveryPhoto'

const labels = {
  ELIGIBLE: 'Đủ chứng từ lập hồ sơ', REQUEST: 'Chờ duyệt', APPROVE: 'Đã duyệt, chờ chi',
  REJECT: 'Đã từ chối', PAYMENT_REPORT: 'Chờ xác minh khoản chi', PAYMENT_VERIFY: 'Đã xác minh chi hộ',
  PAYMENT_REJECT: 'Cần bổ sung chứng từ chi', RECOVERY_REPORT: 'Chờ xác minh thu hồi',
  RECOVERY_VERIFY: 'Đã xác minh thu hồi', RECOVERY_REJECT: 'Cần bổ sung chứng từ thu hồi',
}
const actions = {
  REQUEST: 'Lập hồ sơ', APPROVE: 'Duyệt hoàn ứng', REJECT: 'Từ chối',
  PAYMENT_REPORT: 'Báo đã chi thủ công', PAYMENT_VERIFY: 'Xác nhận đã chi',
  PAYMENT_REJECT: 'Yêu cầu bổ sung chứng từ chi', RECOVERY_REPORT: 'Báo đã thu hồi',
  RECOVERY_VERIFY: 'Xác nhận thu hồi', RECOVERY_REJECT: 'Yêu cầu bổ sung chứng từ thu hồi',
}
const available = {
  ELIGIBLE: ['REQUEST'], REJECT: ['REQUEST'], REQUEST: ['APPROVE', 'REJECT'],
  APPROVE: ['PAYMENT_REPORT'], PAYMENT_REJECT: ['PAYMENT_REPORT'],
  PAYMENT_REPORT: ['PAYMENT_VERIFY', 'PAYMENT_REJECT'],
  PAYMENT_VERIFY: ['RECOVERY_REPORT'], RECOVERY_VERIFY: ['RECOVERY_REPORT'],
  RECOVERY_REJECT: ['RECOVERY_REPORT'], RECOVERY_REPORT: ['RECOVERY_VERIFY', 'RECOVERY_REJECT'],
}
const money = value => new Intl.NumberFormat('vi-VN', {style:'currency', currency:'VND', maximumFractionDigits: 2}).format(value)

function AdvanceCase({ row, refresh }) {
  const [action, setAction] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { user } = useStore()
  const [showProof, setShowProof] = useState(false)
  const request = row.events[0]?.details
  const proof = request || row.proof
  const choices = (available[row.status] || []).filter(value => value !== 'RECOVERY_REPORT' || Number(row.seller_debt) > 0)
  const reported = row.events.at(-1)
  useEffect(() => {
    for (const entry of row.history || []) {
      if (entry.actor_id === user.id) acknowledgeFinanceIntent(
        financeIntentSlot(user.id, 'advance-' + row.job_id + '-' + entry.action), entry.request_key)
    }
  }, [row, user.id])
  const submit = async event => {
    event.preventDefault()
    if (busy) return
    const fields = Object.fromEntries(new FormData(event.currentTarget))
    const payload = { action, reason: fields.reason, evidence: fields.evidence }
    if (action === 'REQUEST') {
      for (const name of ['failed_fee', 'seller_fee', 'driver_fee', 'platform_fee']) payload[name] = fields[name]
      payload.policy = fields.policy
    }
    if (action.endsWith('_REPORT')) {
      payload.reference = fields.reference
      payload.amount = fields.amount
    }
    setBusy(true)
    setError('')
    try {
      await submitFinanceIntent(financeIntentSlot(user.id, 'advance-' + row.job_id + '-' + action), payload,
        key => api.adminRecordFailedAdvance(row.job_id, payload, key, {
        title: actions[action], recipient: row.driver_name || row.shop_name,
        amount: payload.amount || reported?.details.amount || proof?.principal,
      }))
      setAction('')
      await refresh()
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  return <article className="financeBox">
    <h4>Kiện #{row.parcel_id} · {row.shop_name}</h4>
    <p>{labels[row.status]}{row.driver_name && ' · ' + row.driver_name}</p>
    <div className="financeMetrics">
      <div><dt>Khoản ứng đã đối chiếu</dt><dd>{money(proof?.principal || row.principal)}</dd></div>
      <div><dt>Admin đã chi hộ</dt><dd>{money(row.admin_paid_driver)}</dd></div>
      <div><dt>Shop còn phải hoàn</dt><dd>{money(row.seller_debt)}</dd></div>
      <div><dt>Đã thu hồi</dt><dd>{money(row.seller_recovered)}</dd></div>
    </div>
    {request && <p>Phí giao thất bại {money(request.inputs.failed_fee)} · Shop {money(request.inputs.seller_fee)}
      {' · '}Tài xế {money(request.inputs.driver_fee)} · Nền tảng {money(request.inputs.platform_fee)} · {request.inputs.policy}</p>}
    {proof && <details onToggle={event => setShowProof(event.currentTarget.open)}>
      <summary>Chứng từ ứng tiền và trả hàng</summary>
      {showProof && <div className="financeMetrics">
        {[['Tài xế đã ứng', proof.driver_proof_id], ['Shop đã nhận', proof.seller_proof_id]].map(([label, id]) =>
          <AuthorizedDeliveryPhoto key={id} url={`/api/v1/admin/cod-collection/reports/${id}/evidence`} alt={label} className="codEvidenceFull"/>)}
        <AuthorizedDeliveryPhoto url={`/api/v1/delivery-photos/${proof.return_photo_id}/content`} alt="Ảnh bàn giao hàng trả" className="codEvidenceFull"/>
      </div>}
    </details>}
    {row.history?.length > 0 && <details><summary>Lịch sử xử lý</summary><ol>
      {row.history.map(item => <li key={item.id}>{labels[item.action]} · {vietnamDateTime(item.created_at)} · Người xử lý #{item.actor_id}
        {' · '}{item.details.inputs.evidence}{item.reference && ' · ' + item.reference}</li>)}
    </ol></details>}
    {!!choices.length && <form className="financeForm" onSubmit={submit} key={row.status}>
      <label>Thao tác<select value={action} required onChange={e => setAction(e.target.value)}>
        <option value="">Chọn bước xử lý</option>
        {choices.map(value => <option key={value} value={value}>{actions[value]}</option>)}
      </select></label>
      {action && <>
        <label>Lý do<input name="reason" required minLength={5} maxLength={300}/></label>
        <label>Mã chứng từ<input name="evidence" required minLength={5} maxLength={100}/></label>
        {action === 'REQUEST' && <>
          <label>Chính sách phân bổ<input name="policy" required minLength={5} maxLength={100}/></label>
          {[['failed_fee', 'Tổng phí giao thất bại'], ['seller_fee', 'Shop chịu'], ['driver_fee', 'Tài xế chịu'], ['platform_fee', 'Nền tảng chịu']].map(([name, label]) =>
            <label key={name}>{label} (VND)<input name={name} type="number" min="0" step=".01" required/></label>)}
        </>}
        {action.endsWith('_REPORT') && <>
          <label>Mã giao dịch<input name="reference" required minLength={5} maxLength={100}/></label>
          <label>Số tiền chứng từ (VND)<input name="amount" type="number" min=".01" step=".01"
            max={action === 'PAYMENT_REPORT' ? row.principal : row.seller_debt} required/></label>
        </>}
        {action.endsWith('_VERIFY') && <p>Chứng từ {reported?.reference} · {money(reported?.details.amount)}</p>}
        <button type="submit" className="secondary" disabled={busy}>{actions[action]}</button>
      </>}
      {error && <p role="alert">{error}</p>}
    </form>}
  </article>
}

export default function AdminFailedAdvances() {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState('')
  const load = async () => {
    try { setRows(await api.adminFailedAdvances()); setError('') }
    catch (err) { if (![403, 404].includes(err.status)) setError(err.message) }
  }
  useEffect(() => { load() }, [])
  if (rows == null && !error) return null
  return <section className="financeBox">
    <h3>Hoàn ứng tài xế khi giao COD thất bại</h3>
    {error && <p role="alert">{error}</p>}
    {rows?.length === 0 && <p>Chưa có kiện đủ chứng từ hoàn ứng.</p>}
    {rows?.map(row => <AdvanceCase key={row.job_id} row={row} refresh={load}/>)}
  </section>
}
