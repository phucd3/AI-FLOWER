import {refundSelection,validRefundPreview} from '../services/refundPreview'
import { useEffect, useId, useRef, useState } from 'react'
import { CheckCircle2, Clock3, Landmark, Wallet } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { api, COMMERCIAL_LIVE } from '../services/api'
import AuthorizedDeliveryPhoto from '../components/AuthorizedDeliveryPhoto'
import SellerFinanceMIS from '../components/SellerFinanceMIS'
import FinanceW04 from '../components/FinanceW04'
import AdminPayOSLookup from '../components/AdminPayOSLookup'
import FinancialActionBoundary from '../components/FinancialActionBoundary'
import PaymentAvailabilityNotice from '../components/PaymentAvailabilityNotice'
import { financialActionsAvailable } from '../utils/operationalMode'
import { reconciliationAmounts, reconciliationMoney } from '../services/reconciliationAmounts'
import { WalletFundingStatus } from './Wallet'
import { vietnamDateTime as when } from '../utils/vietnamTime'
import { useStore } from '../context/StoreContext'
import { acknowledgeFinanceIntent, financeIntentSlot, pendingFinanceIntent, submitFinanceIntent } from '../services/financeIntent'
import {carrierFinanceContext} from '../services/carrierFinanceContext'
import './sellerFinance.css'

const labels = {
  PENDING: 'Chờ duyệt', APPROVED: 'Đã duyệt', PROCESSING: 'Đang xử lý',
  UNKNOWN: 'Chưa xác định kết quả ngân hàng', FAILED_VERIFIED: 'Đã xác minh chưa chi',
  PAID: 'Đã chi', APPLIED: 'Đã áp dụng', REJECTED: 'Từ chối', FAILED: 'Thất bại',
  SELLER_SETTLEMENT: 'Ghi có quyết toán', SELLER_WITHDRAWAL_HOLD: 'Giữ tiền rút',
  SELLER_PAYOS_TOPUP: 'Nạp tiền qua payOS',
  SELLER_LOCAL_SHIP_HOLD: 'Giữ tài trợ cước nội thành',
  SELLER_LOCAL_SHIP_CAPTURE: 'Quyết toán tài trợ cước nội thành',
  SELLER_LOCAL_SHIP_RELEASE: 'Giải phóng tài trợ cước nội thành',
  SELLER_LOCAL_SHIP_REVERSAL: 'Đảo tài trợ cước nội thành',
  BENEFICIARY_VIEWED: 'Đã xem thông tin chuyển khoản',
  PAYOS_INTENT: 'Đã ghi nhận ý định chi payOS',
  PAYOS_SENT: 'Đã gửi lệnh chi payOS',
  SELLER_WITHDRAWAL_RELEASE: 'Trả khoản đã giữ', SELLER_WITHDRAWAL_PAID: 'Xác nhận đã chi',
}
const transitions = {
  PENDING: ['APPROVED', 'REJECTED'],
  APPROVED: ['PROCESSING', 'REJECTED'],
  PROCESSING: ['PAID', 'FAILED'],
}
const reasons = {
  BENEFICIARY_MISMATCH: 'Thông tin thụ hưởng không khớp',
  INELIGIBLE: 'Yêu cầu không đủ điều kiện',
  BANK_REJECTED: 'Ngân hàng đã từ chối', NOT_EXECUTED: 'Đã đối soát xác minh chưa chi',
  UNEXECUTED_CONFIRMED: 'Đã xác minh chưa thực hiện chuyển tiền',
  DUPLICATE_REQUEST: 'Yêu cầu trùng',
}
const currency = new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND', maximumFractionDigits: 2 })
const money = value => currency.format(Number(value))
const automaticRef = () => crypto.randomUUID()

function useFinance(load, financial = false) {
  const { storefrontMode, storefrontModeStatus } = useStore()
  const financialLocked = financial && !financialActionsAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [reading, setReading] = useState(true)
  const inFlight = useRef(false)
  const request = useRef(0)
  const loadRef = useRef(load)
  loadRef.current = load
  const reload = async () => {
    const version = ++request.current
    setReading(true)
    try {
      const result = await loadRef.current()
      if (request.current === version) {
        setData(result)
        setError('')
      }
    } catch (err) {
      if (request.current === version) { setData(null); setError(err.message) }
    } finally {
      if (request.current === version) setReading(false)
    }
  }
  useEffect(() => {
    reload()
    return () => { request.current++ }
  }, [])
  const submit = async (event, operation, successMessage = 'Đã lưu thay đổi.', readOnly = false, reportError = setError) => {
    event.preventDefault()
    if ((financialLocked && !readOnly) || reading || inFlight.current) return
    const form = event.currentTarget
    const fields = Object.fromEntries(new FormData(form))
    inFlight.current = true
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await operation(fields)
      form.reset()
      setNotice(successMessage)
      await reload()
    } catch (err) {
      reportError(err.message)
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }
  const action = async (operation, successMessage) => {
    if (financialLocked || reading || inFlight.current) return
    inFlight.current = true
    setBusy(true); setError(''); setNotice('')
    try {
      const result = await operation()
      setNotice(typeof successMessage === 'function' ? successMessage(result) : successMessage)
      await reload()
    } catch (err) {
      setError(err.message)
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }
  return { data, error, notice, busy: busy || reading, financialLocked, reload, submit, action,
    submitRead: (event, operation) => submit(event, operation, 'Đã tải kết quả kiểm tra.', true) }
}

function Feedback({ state }) {
  return <>
    {state.error && <p role="alert">{state.error} <button type="button" className="secondary smallBtn" onClick={state.reload}>Tải lại</button></p>}
    {state.notice && <p role="status">{state.notice}</p>}
    {!state.data && !state.error && <p role="status">Đang tải dữ liệu tài chính…</p>}
  </>
}

function BankFields({ bank = '' }) {
  const suggestions = useId()
  return <>
    <label>Ngân hàng
      <input name="beneficiary_bank_code" list={suggestions} defaultValue={bank} autoComplete="off"
        autoCapitalize="characters" spellCheck={false} onChange={event => {
          event.target.value = event.target.value.toUpperCase().replace(/\s/g, '')
        }} placeholder="Ví dụ VCB" pattern="[A-Z0-9]{2,20}" maxLength={20} required />
      <datalist id={suggestions}>
        <option value="VCB">Vietcombank</option><option value="MB">MB Bank</option>
        <option value="BIDV">BIDV</option><option value="ACB">ACB</option>
        <option value="TCB">Techcombank</option><option value="VPB">VPBank</option>
        <option value="VIB">VIB</option><option value="TPB">TPBank</option>
        <option value="VTB">VietinBank</option><option value="AGRIBANK">Agribank</option>
      </datalist>
    </label>
    <label>Số tài khoản ngân hàng
      <input name="beneficiary_account_digits" type="text" inputMode="numeric" autoComplete="off"
        spellCheck={false} placeholder="Nhập 6–26 chữ số" pattern="[0-9]{6,26}" maxLength={26} required />
    </label>
    <label>Tên chủ tài khoản
      <input name="beneficiary_holder_name" autoComplete="off" spellCheck={false}
        placeholder="Theo thông tin ngân hàng" minLength={2} maxLength={120} required
        pattern={String.raw`(?=.*\p{L})[\p{L}\p{M}\p{Zs}.'’\-‐‑]+`}
        title="Tên chủ tài khoản cần có chữ cái và dấu phân cách hợp lệ." />
    </label>
  </>
}

const bankPayload = ({ beneficiary_bank_code, beneficiary_account_digits, beneficiary_holder_name, ...rest }) => ({
  ...rest, bank_code: beneficiary_bank_code, account_number: beneficiary_account_digits,
  account_holder: beneficiary_holder_name.trim(),
})

function ReferenceField() {
  return <label>Mã chứng từ nội bộ<input name="evidence_ref" pattern="[A-Za-z][A-Za-z0-9._:\-]{5,99}" maxLength={100} required /></label>
}

function Ledger({ rows }) {
  return rows.length ? <ul className="financeList">{rows.map(row => <li key={row.type + row.reference}>
    <strong>{labels[row.type] || row.type}</strong>
    <span>{money(row.amount)} · Khả dụng sau ghi sổ {money(row.available_after)}</span>
    <small>{when(row.created_at)}</small>
  </li>)}</ul> : <p>Chưa có bút toán.</p>
}

function History({ rows }) {
  return <ol className="financeList">{rows.map(row => <li key={row.action}>
    <span>{labels[row.action] || row.action} · {when(row.created_at)}</span>
    {row.reason && <small>{reasons[row.reason]}</small>}
    {row.actor_id && <small>Admin/Seller #{row.actor_id}{row.evidence_ref && " · " + row.evidence_ref}</small>}
  </li>)}</ol>
}

function PayoutForms({ state, addBank, requestWithdrawal, driver = false }) {
  const { user } = useStore()
  const slot = user && financeIntentSlot(user.id, driver ? 'driver-withdrawal' : 'seller-withdrawal')
  const pendingWithdrawal = COMMERCIAL_LIVE && slot && pendingFinanceIntent(slot)?.recovery
  const transaction = useRef(null)
  const [withdrawAmount, setWithdrawAmount] = useState('')
  const data = state.data
  const verified = data?.banks.filter(row => row.verified) || []
  const available = Number(data?.summary.available || 0)
  const pending = Number(data?.summary.pending_estimate || 0)
  const minimum = Number(data?.summary.withdrawal_min)
  const limit = Math.floor(Math.min(available, Number(data?.summary.withdrawal_max)))
  const blocked = data?.summary.payout_blocked || Number(data?.summary.reconciliation_difference || 0) !== 0
  const canWithdraw = verified.length > 0 && !blocked && limit >= minimum
  const validAmount = /^\d+$/.test(withdrawAmount) && Number(withdrawAmount) >= minimum && Number(withdrawAmount) <= limit
  const withdraw = async fields => {
    const body = { bank_account_id: Number(fields.bank_account_id), amount: Number(fields.amount) }
    if (COMMERCIAL_LIVE) {
      await submitFinanceIntent(slot, body, key => requestWithdrawal(body, key), body)
      setWithdrawAmount('')
      return
    }
    const signature = fields.bank_account_id + ':' + fields.amount
    if (transaction.current?.signature !== signature) {
      transaction.current = { signature, key: automaticRef() }
    }
    await requestWithdrawal({ bank_account_id: Number(fields.bank_account_id), amount: Number(fields.amount) }, transaction.current.key)
    transaction.current = null
    setWithdrawAmount('')
  }
  return <>
      <section id={driver ? undefined : 'seller-withdrawal-request'} className="financeBox sellerFinanceStep">
        <h3><Landmark size={20} aria-hidden="true" /> Tài khoản nhận tiền</h3>
        {data.banks.length > 0 && <ul className="financeBankList">{data.banks.map(bank => <li key={bank.id}>
          <strong>{bank.bank_code} {bank.masked_number}</strong>
          <span className={`financeBankState ${bank.verified ? 'verified' : 'pending'}`}>
            {bank.verified ? <CheckCircle2 size={15} /> : <Clock3 size={15} />}
            {bank.verified ? 'Đã xác minh' : 'Chờ Admin xác minh'}
          </span>
        </li>)}</ul>}
        {data.summary.beneficiary_encryption_configured
          ? <>
            <p className="financeHint">Dùng tài khoản ngân hàng chính chủ. Sau khi lưu, hệ thống chỉ hiển thị bốn số cuối.</p>
            <FinancialActionBoundary><form className="financeForm financeBankForm" autoComplete="off" onSubmit={event => state.submit(
              event, fields => addBank(bankPayload(fields)), 'Đã lưu tài khoản. Admin sẽ xác minh thông tin thụ hưởng.',
            )}>
              <BankFields /><button className="secondary" disabled={state.busy}>Lưu tài khoản</button>
            </form></FinancialActionBoundary>
          </>
          : <p>Đăng ký thụ hưởng đang đóng.</p>}
      </section>
      <section className="financeBox sellerFinanceStep">
        <h3><Wallet size={20} aria-hidden="true" /> Yêu cầu rút tiền</h3>
        <p className="financeHint">Mỗi lần từ {money(minimum)} đến {money(data.summary.withdrawal_max)}. Sau khi duyệt, bộ phận tài chính chuyển khoản thủ công.</p>
        {pendingWithdrawal ? <FinancialActionBoundary><form onSubmit={event => state.submit(event, () => withdraw(pendingWithdrawal),
          'Đã đối chiếu yêu cầu rút tiền.')}>
          <p role="alert">Cần đối chiếu yêu cầu rút {money(pendingWithdrawal.amount)} trước khi lập yêu cầu mới.</p>
          <button className="secondary" disabled={state.busy}>Đối chiếu yêu cầu rút</button>
        </form></FinancialActionBoundary> : canWithdraw ? <FinancialActionBoundary><form className="financeForm" onSubmit={event => state.submit(
          event, withdraw, 'Đã gửi yêu cầu. Khoản tiền được giữ trong lúc Admin xử lý.',
        )}>
          <label>Tài khoản đã xác minh<select name="bank_account_id" required><option value="">Chọn tài khoản</option>{verified.map(bank => <option key={bank.id} value={bank.id}>{bank.bank_code} {bank.masked_number}</option>)}</select></label>
          <label>Số tiền rút (VND)
            <input name="amount" type="number" inputMode="numeric" min={minimum} max={limit} step="1" required
              value={withdrawAmount} onChange={event => setWithdrawAmount(event.target.value)} />
          </label>
          <button className="primary" disabled={state.busy || !validAmount}>Gửi yêu cầu rút</button>
        </form></FinancialActionBoundary> : <ul className="financeWithdrawalRequirements">
          {blocked && <li>Ví đang cần đối soát. Liên hệ bộ phận vận hành để kiểm tra.</li>}
          {!verified.length && <li>{data.banks.length ? 'Admin đang chờ xác minh tài khoản nhận tiền.' : 'Thêm một tài khoản nhận tiền để Admin xác minh.'}</li>}
          {limit < minimum && <li>Số dư khả dụng {money(available)}. Cần tối thiểu {money(minimum)} để rút.
            {pending > 0 && <> Doanh thu chờ quyết toán hiện ước tính {money(pending)}.</>}</li>}
        </ul>}
        {data.withdrawals.length > 0 && <h4>Lịch sử yêu cầu rút</h4>}
        {data.withdrawals.map(row => <details className="financeWithdrawalRow" key={row.id}><summary>{money(row.amount)} · {labels[row.status]} · {row.bank.masked_number}</summary><History rows={row.history} /></details>)}
      </section>
  </>
}

export function DriverWallet() {
  const state = useFinance(async () => {
    const data = await api.driverWallet()
    return { banks: data.banks, withdrawals: data.withdrawals, summary: { ...data,
      withdrawal_min: data.minimum_vnd, withdrawal_max: data.maximum_vnd,
      beneficiary_encryption_configured: data.beneficiary_encryption_configured,
    } }
  }, true)
  const summary = state.data?.summary
  return <section className="financePanel sellerFinancePanel">
    <h3>Ví thu nhập tài xế</h3>
    <PaymentAvailabilityNotice />
    <FinanceW04 role="DRIVER" />
    <Feedback state={state} />
    {summary && <>
      <dl className="financeMetrics">
        <div className="financeAvailable"><dt>Khả dụng để rút</dt><dd>{money(summary.available)}</dd></div>
        <div><dt>Đang giữ để rút</dt><dd>{money(summary.reserved)}</dd></div>
        {summary.shipping_funding_reserved != null && <div><dt>Đang giữ tài trợ cước</dt><dd>{money(summary.shipping_funding_reserved)}</dd></div>}
        {summary.shipping_funding_spent != null && <div><dt>Tài trợ cước đã quyết toán</dt><dd>{money(summary.shipping_funding_spent)}</dd></div>}
        <div><dt>Đã rút</dt><dd>{money(summary.withdrawn)}</dd></div>
      </dl>
      {summary.cod_custody && <dl className="financeMetrics">
        <div><dt>Khoản ứng COD chưa xác nhận hoàn</dt><dd>{summary.cod_custody.reported_advance_vnd == null
          ? 'Chưa có số liệu xác nhận' : money(summary.cod_custody.reported_advance_vnd)}</dd></div>
        <div><dt>COD đã báo thu, chờ đối soát</dt><dd>{summary.cod_custody.reported_collection_pending_vnd == null
          ? 'Chưa có số liệu xác nhận' : money(summary.cod_custody.reported_collection_pending_vnd)}</dd></div>
      </dl>}
      <p className="financeHint">Phí giao thuộc về tài xế của đơn trả trước được cộng khi giao xong. Tiền COD thu trực tiếp được đối soát theo từng chuyến.</p>
      <PayoutForms state={state} addBank={api.driverAddBank} requestWithdrawal={api.driverWithdraw} driver />
    </>}
  </section>
}

function SellerFunding({ onCredit }) {
  const { user, storefrontMode, storefrontModeStatus } = useStore()
  const actionsAllowed = financialActionsAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus)
  const state = useFinance(api.walletFundings, true)
  const [params] = useSearchParams()
  const attempted = useRef(null)
  const [checking, setChecking] = useState(false)
  const [checkError, setCheckError] = useState('')
  const data = state.data
  useEffect(() => {
    if (data && user) for (const row of data.fundings) acknowledgeFinanceIntent(financeIntentSlot(user.id, 'wallet-funding'), row.request_key)
  }, [data, user])
  const active = data?.fundings.find(row => row.requires_review || ['UNKNOWN', 'PENDING', 'REVIEW'].includes(row.status))
  const returned = data?.fundings.find(row => row.id === params.get('funding'))
  const current = active || returned
  const check = async id => {
    if (!actionsAllowed) return
    setChecking(true)
    setCheckError('')
    try {
      const row = await api.reconcileWalletFunding(id)
      await state.reload()
      if (row.status === 'PAID') onCredit()
    } catch (err) {
      setCheckError(err.message)
    } finally { setChecking(false) }
  }
  useEffect(() => {
    if (!actionsAllowed || !returned || returned.status === 'PAID' || attempted.current === returned.id) return
    attempted.current = returned.id
    check(returned.id)
  }, [returned, actionsAllowed])
  if (!data) return state.error ? <Feedback state={state} /> : null
  if (!data.available && !current) return null
  return <section className="financeBox sellerFinanceStep">
    {current && <WalletFundingStatus funding={current} busy={checking} onCheck={() => check(current.id)} />}
    {checkError && <p role="alert">{checkError}</p>}
    <Feedback state={state} />
    {actionsAllowed && data.available && !active && <>
      <h3>Nạp tiền vào ví Seller</h3>
      <p className="financeHint">Nạp qua VietQR payOS. Tiền tự nạp được theo dõi riêng và không dùng để rút doanh thu.</p>
      <FinancialActionBoundary><form className="financeForm" onSubmit={event => state.submit(event, fields =>
        submitFinanceIntent(financeIntentSlot(user.id, 'wallet-funding'), Number(fields.funding_amount),
          key => api.createWalletFunding({ amount: Number(fields.funding_amount), idempotency_key: key })),
        'Đã gửi yêu cầu nạp ví. Kiểm tra trạng thái payOS bên dưới.',
      )}>
        <label>Số tiền nạp (VND)<input name="funding_amount" type="number" inputMode="numeric" required
          min={data.minimum_vnd} max={data.maximum_vnd} step="1" /></label>
        <button type="submit" className="primary" disabled={state.busy}>Tạo mã VietQR</button>
      </form></FinancialActionBoundary>
    </>}
  </section>
}

export function SellerFinance() {
  const state = useFinance(async () => {
    const [summary, history, banks, withdrawals, advances] = await Promise.all([
      api.sellerFinance(), api.sellerFinanceHistory().catch(() => null), api.sellerBanks(), api.sellerWithdrawals(),
      COMMERCIAL_LIVE ? api.sellerFailedAdvances().catch(() => null) : null,
    ])
    return { summary, history, banks, withdrawals, advances }
  }, true)
  const data = state.data
  return <section id="seller-revenue-wallet" className="financePanel sellerFinancePanel">
    <SellerFinanceMIS />
    <h2>Ví doanh thu</h2>
    <PaymentAvailabilityNotice />
    <FinanceW04 role="SELLER" />
    <Feedback state={state} />
    {data && <>
      <dl className="financeMetrics">
        {[
          ['Doanh thu thuần đã đối soát', 'recognized_net'], ['Đã nhận ngoài nền tảng', 'recognized_outside_platform'],
          ['Chờ quyết toán (ước tính)', 'pending_estimate'], ['Khả dụng', 'available'],
          ...(Number(data.summary.restricted_funding) > 0 ? [['Tiền tự nạp chưa dùng', 'restricted_funding']] : []),
          ...(Number(data.summary.legacy_funding_unclassified) > 0 ? [['Tiền nạp cũ cần đối soát', 'legacy_funding_unclassified']] : []),
          ['Đang giữ để rút', 'reserved'], ['Đã rút', 'withdrawn'],
        ].map(([title, key]) => <div key={key} className={key === 'available' ? 'financeAvailable' : undefined}>
          <dt>{title}</dt><dd>{money(data.summary[key])}</dd>
        </div>)}
      </dl>
      {Number(data.summary.reconciliation_difference) !== 0 && <p role="alert">Ví cần đối soát. Liên hệ bộ phận vận hành.</p>}
      {COMMERCIAL_LIVE && <SellerFunding onCredit={state.reload} />}
      {data.advances?.some(row => Number(row.admin_paid_driver) > 0) && <section className="financeBox">
        <h3>Công nợ chi hộ cho tài xế</h3><ul className="financeList">{data.advances.filter(row => Number(row.admin_paid_driver) > 0).map(row =>
          <li key={row.parcel_id}>Kiện #{row.parcel_id} · Đã chi hộ {money(row.admin_paid_driver)} · Còn phải hoàn {money(row.seller_debt)} · Đã thu hồi {money(row.seller_recovered)}</li>)}</ul>
      </section>}
      <PayoutForms state={state} addBank={api.sellerAddBank} requestWithdrawal={api.sellerWithdraw} />
      {!data.history ? <p role="alert">Chưa tải được lịch sử sổ cái và quyết toán. <button onClick={state.reload}>Tải lại lịch sử</button></p> : <>
      <section className="financeBox"><h3>Sổ cái doanh thu</h3><Ledger rows={data.history.ledger} /></section>
      <section className="financeBox">
        <h3>Hoàn tiền cho khách theo kiện</h3>
        {data.history.refunds.length ? <ul className="financeList">{data.history.refunds.map((row, i) =>
          <li key={row.seller_order_id + ':' + i}>Kiện #{row.seller_order_id} · {money(row.amount)} · {when(row.created_at)}</li>
        )}</ul> : <p>Chưa có khoản hoàn được phân bổ cho kiện hàng của shop.</p>}
      </section>
      <section className="financeBox">
        <h3>Quyết toán theo kiện</h3>
        <ul className="financeList">{data.history.settlements.map(row => <li key={row.seller_order_id}>
          <strong>Kiện #{row.seller_order_id} · Thuần {money(row.seller_net)}</strong>
          <span>Hàng sau giảm giá {money(row.goods)} · Phí nền tảng {money(row.commission)}</span>
          <span>Phí giao đã thu {money(row.shipping_charge)} · Chi phí giao {money(row.shipping_cost)}</span>
          <span>{row.custody === 'DIRECT' ? 'Đã nhận ngoài nền tảng' : 'Tiền do nền tảng giữ'} · Ghi có {money(row.credit)}</span>
        </li>)}</ul>
      </section>
      </>}
    </>}
  </section>
}

function WithdrawalReview({ row, state, review = api.adminReviewSellerWithdrawal }) {
  const [target, setTarget] = useState('')
  const [beneficiary, setBeneficiary] = useState(null)
  const [beneficiaryError, setBeneficiaryError] = useState('')
  const [loadingBeneficiary, setLoadingBeneficiary] = useState(false)
  const beneficiaryId = useId()
  const providerStarted = Boolean(row.payos_payout_id || row.payos_intent)
  const options = row.status === 'PROCESSING' && (!row.can_finish_manual || providerStarted)
    ? undefined : transitions[row.status]
  useEffect(() => {
    if (!beneficiary) return
    const clear = () => setBeneficiary(null)
    const timer = setTimeout(clear, 60_000)
    window.addEventListener('blur', clear)
    return () => { clearTimeout(timer); window.removeEventListener('blur', clear) }
  }, [beneficiary])
  const toggleBeneficiary = async () => {
    setBeneficiaryError('')
    if (beneficiary) {
      setBeneficiary(null)
      return
    }
    setLoadingBeneficiary(true)
    try {
      const load = row.driver_id ? api.adminDriverPayoutBeneficiary : api.adminSellerPayoutBeneficiary
      setBeneficiary(await load(row.id))
    } catch (err) {
      setBeneficiaryError(err.message)
    } finally {
      setLoadingBeneficiary(false)
    }
  }
  return <article className="financeBox">
    <h4>{row.driver_id ? 'Tài xế #' + row.driver_id : 'Seller #' + row.seller_id} · {money(row.amount)} · {labels[row.status]}</h4>
    <p>{row.bank.bank_code} {row.bank.masked_number}</p>
    {row.can_view_beneficiary && !providerStarted && <section aria-label="Chuyển khoản thủ công">
      <button type="button" className="secondary smallBtn" onClick={toggleBeneficiary} disabled={loadingBeneficiary || state.financialLocked}
        aria-expanded={Boolean(beneficiary)} aria-controls={beneficiaryId}>
        {beneficiary ? 'Ẩn thông tin chuyển khoản' : loadingBeneficiary ? 'Đang tải…' : 'Xem thông tin chuyển khoản'}
      </button>
      <div id={beneficiaryId}>
        {beneficiary && <dl className="financeMetrics">
          <div><dt>Ngân hàng</dt><dd>{beneficiary.bank_code}</dd></div>
          <div><dt>Số tài khoản</dt><dd>{beneficiary.account_number}</dd></div>
          <div><dt>Tên chủ tài khoản</dt><dd>{beneficiary.account_holder}</dd></div>
        </dl>}
      </div>
      {beneficiaryError && <p role="alert">{beneficiaryError}</p>}
      <p className="financeHint">Dùng thông tin này để chuyển khoản thủ công. Đối chiếu chứng từ trước khi xác nhận đã chi.</p>
    </section>}
    {row.driver_id && row.can_payos_payout && <section aria-label="Chi tiền tài xế qua payOS">
      <p className="financeHint">Lệnh chi payOS sẽ chuyển tiền thật vào tài khoản đã xác minh. Tiền chỉ được trừ khỏi ví khi payOS xác nhận thành công.</p>
      {row.payos_intent && !row.payos_payout_id ? <FinancialActionBoundary><form className="financeForm" onSubmit={event => state.submit(
        event, fields => api.adminReconcileDriverPayOSPayout(row.id, fields.payout_id, {
          title: 'Đối soát lệnh chi payOS', amount: row.amount, reference: row.id, recipient: row.bank.masked_number,
        }),
      )}>
        <p role="alert">Chưa xác định kết quả chi. Tiền vẫn đang giữ. Tra cứu mã lệnh từ payOS.</p>
        <label>Mã lệnh payOS<input name="payout_id" required minLength={6} maxLength={100} /></label>
        <button disabled={state.busy || state.financialLocked}>Đối soát mã lệnh</button>
      </form></FinancialActionBoundary> : row.payos_payout_id ? <button type="button" className="secondary smallBtn" disabled={state.busy || state.financialLocked}
        onClick={() => state.action(() => api.adminReconcileDriverPayOSPayout(row.id), result =>
          result.payos_state === 'SUCCEEDED' ? 'payOS xác nhận thành công; ví tài xế đã được đối soát.' :
            result.status === 'FAILED' ? 'payOS xác nhận ngân hàng từ chối; khoản giữ đã được giải phóng.' :
            result.payos_state === 'FAILED' ? 'payOS báo thất bại; kiểm tra lại trạng thái trước khi giải phóng khoản giữ.' :
            `payOS hiện ở trạng thái ${result.payos_state}; khoản tiền vẫn đang được giữ.`)}>
        {state.busy ? 'Đang kiểm tra…' : 'Kiểm tra trạng thái payOS'}
      </button> : <button type="button" className="secondary smallBtn" disabled={state.busy || state.financialLocked}
        onClick={() => {
          const confirmed = window.confirm(`Tạo lệnh chuyển ${money(row.amount)} qua payOS đến ${row.bank.bank_code} ${row.bank.masked_number}? Đây là thao tác chuyển tiền thật.`)
          if (confirmed) state.action(() => api.adminCreateDriverPayOSPayout(row.id), result =>
            result.payos_state === 'SUCCEEDED' ? 'payOS xác nhận thành công; ví tài xế đã được đối soát.' :
              result.status === 'FAILED' ? 'payOS xác nhận ngân hàng từ chối; khoản giữ đã được giải phóng.' :
              result.payos_state === 'FAILED' ? 'payOS báo thất bại; kiểm tra lại trạng thái trước khi giải phóng khoản giữ.' :
              `Đã gửi lệnh payOS (${result.payos_state}); số tiền tiếp tục được giữ đến khi đối soát.`)
        }}>
        {state.busy ? 'Đang gửi lệnh…' : 'Tạo lệnh chi payOS'}
      </button>}
      {row.payos_payout_id && <p className="financeHint">Mã lệnh payOS: {row.payos_payout_id}</p>}
    </section>}
    <details><summary>Lịch sử xử lý</summary><History rows={row.history} /></details>
    {options && <FinancialActionBoundary><form className="financeForm" onSubmit={event => state.submit(event, fields => review(row.id, {
      status: fields.status, evidence_ref: fields.evidence_ref, reason: fields.reason,
      amount: fields.amount ? Number(fields.amount) : undefined, beneficiary_last_four: fields.beneficiary_last_four,
    }, {title: labels[fields.status], reference: row.id, amount: row.amount,
      recipient: beneficiary?.account_holder || row.bank.masked_number}))}>
      <label>Thao tác<select name="status" value={target} onChange={event => setTarget(event.target.value)} required><option value="">Chọn thao tác</option>{options.map(status => <option key={status} value={status}>{labels[status]}</option>)}</select></label>
      {['FAILED', 'REJECTED'].includes(target) && <label>Lý do<select name="reason" required><option value="">Chọn lý do</option>{Object.entries(reasons).filter(([key]) => target !== 'FAILED' || ['BANK_REJECTED', 'UNEXECUTED_CONFIRMED'].includes(key)).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>}
      {['PAID', 'FAILED'].includes(target) && <ReferenceField />}
      {target === 'PAID' && <>
        <label>Số tiền trên chứng từ (VND)<input type="number" name="amount" min="1" step="1" required /></label>
        <label>4 số cuối trên chứng từ<input name="beneficiary_last_four" pattern="[0-9]{4}" inputMode="numeric" maxLength="4" required /></label>
      </>}
      <button className="secondary" disabled={!target || state.busy}>Ghi nhận xử lý</button>
    </form></FinancialActionBoundary>}
  </article>
}

function BankVerification({ bank, state, driver = false }) {
  const [details, setDetails] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const reveal = async () => {
    setLoading(true); setError('')
    try {
      const load = driver ? api.adminDriverBankBeneficiary : api.adminSellerBankBeneficiary
      setDetails(await load(bank.id))
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }
  const verify = driver ? api.adminVerifyDriverBank : api.adminVerifyFinanceBank
  return <details key={bank.id}>
    <summary>{driver ? `Tài xế #${bank.driver_id}` : `Seller #${bank.seller_id}`} · {bank.bank_code} {bank.masked_number}</summary>
    <p className="financeHint">Xem thông tin đã đăng ký, so khớp với chứng từ ngân hàng rồi mới xác minh.</p>
    {!details && <button type="button" className="secondary smallBtn" onClick={reveal} disabled={loading || state.financialLocked}>
      {loading ? 'Đang tải…' : 'Xem thông tin tài khoản đã đăng ký'}
    </button>}
    {error && <p role="alert">{error}</p>}
    {details && <>
      <button type="button" className="secondary smallBtn" onClick={() => setDetails(null)}>Ẩn thông tin tài khoản</button>
      <dl className="financeMetrics">
        <div><dt>Ngân hàng</dt><dd>{details.bank_code}</dd></div>
        <div><dt>Số tài khoản</dt><dd>{details.account_number}</dd></div>
        <div><dt>Tên chủ tài khoản</dt><dd>{details.account_holder}</dd></div>
      </dl>
      <FinancialActionBoundary><form className="financeForm" autoComplete="off" onSubmit={event => state.submit(event, fields =>
        verify(bank.id, { ...details, evidence_ref: fields.evidence_ref }))}>
        <label>Mã chứng từ ngân hàng đã đối chiếu<input name="evidence_ref" minLength="6" maxLength="100" required /></label>
        <label className="financeConfirm check-card"><input type="checkbox" name="beneficiary_confirmed" required />
          Tôi đã so khớp ngân hàng, số tài khoản và tên chủ tài khoản với chứng từ.</label>
        <button className="secondary" disabled={state.busy || state.financialLocked}>Xác minh từ chứng từ</button>
      </form></FinancialActionBoundary>
    </>}
  </details>
}

const caseNames = { REFUND: 'Hoàn tiền', SHIPPING: 'Phí giao', REFUND_DEBT: 'Thu hồi nợ hoàn tiền',
  COMMISSION_DEBT: 'Thu hồi nợ hoa hồng' }
const channels = { WALLET: 'Ví AI FLOWER', PAYOS: 'Chuyển khoản payOS', COD: 'Thu tiền khi giao' }
const funders = { PLATFORM: 'Nền tảng', SELLER: 'Nhà bán', DIRECT: 'Nhà bán nhận trực tiếp' }
const caseReasons = { CARRIER_INVOICE: 'Hóa đơn đơn vị giao', CUSTOMER_RETURN: 'Khách trả hàng',
  GOODWILL: 'Hỗ trợ khách', WRONG_ITEM: 'Giao sai hàng', EXTERNAL_RECOVERY: 'Thu hồi ngoài hệ thống',
  OTHER_VERIFIED: 'Đối soát chứng từ', EVIDENCE_VERIFIED: 'Chứng từ hợp lệ', EVIDENCE_REJECTED: 'Chứng từ chưa đạt',
  EVIDENCE_INCOMPLETE: 'Cần bổ sung chứng từ' }

async function encodedEvidence(file) {
  if (!file?.size || file.size > 2 * 1024 * 1024) throw new Error('Chọn ảnh chứng từ tối đa 2 MB')
  return await new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error('Không đọc được ảnh chứng từ'))
    reader.onload = () => resolve(String(reader.result).split(',')[1])
    reader.readAsDataURL(file)
  })
}

function ReconciliationCase({ row, policy, state, refresh }) {
  const [history, setHistory] = useState(undefined)
  const [decision, setDecision] = useState('')
  const [reported, setReported] = useState('')
  const [preview, setPreview] = useState(null)
  const [failureDocuments,setFailureDocuments]=useState([]),[failureError,setFailureError]=useState('')
  useEffect(()=>{let active=true;setFailureDocuments([]);setFailureError('')
    if(decision!=='FAILED_VERIFIED' || row.local_bank_execution)return
    api.externalClaims(row.parcel_id,true).then(data=>{if(!carrierFinanceContext(data,row.parcel_id))throw new Error('Chứng từ kiện chưa đầy đủ.');if(active)setFailureDocuments(data.documents)}).catch(error=>{if(active)setFailureError(error.message)})
    return()=>{active=false}
  },[decision,row.parcel_id,row.local_bank_execution])
  const data = row.details || {}
  const refund = row.kind === 'REFUND'
  const amounts = reconciliationAmounts(row)
  const amount = amounts.amount
  const amountReady = amounts.complete
  const money = reconciliationMoney
  const localFreightReversal = Number(data.local_shipping_platform_reversed_vnd || 0) +
    Number(data.local_shipping_seller_reversed_vnd || 0)
  const freightReversal = Number(data.platform_freight_reversal_vnd || 0) + localFreightReversal
  const fundingOnly = refund && amount === 0 && Boolean(data.refund_lines?.length || freightReversal)
  const fundingAdjustment = freightReversal>0 && fundingOnly
  const budget = row.funding_return
  const unitAllocation=Array.isArray(data.unit_allocation)
  const bankExecution = unitAllocation || row.local_bank_execution === true
  const executionState=row.execution_state||(row.approved_at?'APPROVED':'REQUESTED')
  const executionLabels={REQUESTED:'Yêu cầu hoàn · Đang giữ chỗ',APPROVED:'Đã duyệt · Chưa xác nhận hoàn',PROCESSING:'Đang xử lý · Tiếp tục giữ chỗ',UNKNOWN:'Giao dịch chưa xác định · Không chi lại',FAILED_VERIFIED:'Đã xác minh chưa chi',VERIFIED_SUCCEEDED:'Hoàn đã xác minh trên TEST',REJECTED_UNEXECUTED:'Đã từ chối · Giải phóng giữ chỗ'}
  const stagedPayos = refund && (!fundingOnly || unitAllocation || localFreightReversal > 0)
    && data.channel === 'PAYOS' && (policy.single_admin || row.approved_at)
  const approval = stagedPayos && !row.approved_at
  const external = refund && !fundingOnly && data.channel !== 'WALLET' || row.kind.endsWith('_DEBT')
  const positive = decision === 'APPLIED' || decision === 'APPROVED'
  const execution = decision === 'APPLIED' && external
  const bankFailure = decision === 'FAILED_VERIFIED' && row.local_bank_execution === true
  const needsBankProof = execution || bankFailure
  const closeEnough = !needsBankProof || (reported !== '' && Math.round(Number(reported) * 100) === Math.round(amount * 100))
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview) }, [preview])
  return <article className="financeBox" id={'finance-case-' + row.id}>
    <h4>{caseNames[row.kind]} · {row.shop_name || `Cửa hàng #${row.shop_id}`}</h4>
    <p>Đơn #{row.order_id} · Kiện #{row.parcel_id}{row.customer_name && ' · ' + row.customer_name}</p>
    <p><strong>{fundingAdjustment && row.status==='APPLIED' ? 'Đã đảo tài trợ cước'
      : fundingAdjustment && row.approved_at && row.status==='PENDING' ? 'Đã duyệt · Chờ ghi điều chỉnh'
      : bankExecution&&executionLabels[executionState]?executionLabels[executionState]:row.approved_at && row.status === 'PENDING' ? 'Đã duyệt · Chờ xác nhận đã chi'
      : fundingOnly && row.status === 'APPLIED' ? 'Đã đối soát ngân sách ưu đãi'
      : refund && row.status === 'APPLIED' ? 'Đã hoàn tiền' : labels[row.status]}</strong>
      {' · '}{caseReasons[row.reason_code] || 'Xử lý ngoại lệ'} · Chứng từ {row.evidence_ref}</p>
    {!amountReady && <p role="status">Chưa đủ dữ liệu để xác định số tiền. {row.status === 'PENDING' ? 'Cần đối chiếu chứng từ; phê duyệt hoặc xác nhận tiền đang khóa.' : 'Lịch sử xử lý được giữ nguyên.'}</p>}
    <dl className="financeMetrics">
      {refund && <><div><dt>Tiền hàng</dt><dd>{money(data.goods)}</dd></div><div><dt>Phí giao</dt><dd>{money(data.freight)}</dd></div></>}
      <div><dt>{refund ? 'Tổng hoàn' : 'Số tiền đối soát'}</dt><dd>{money(amount)}</dd></div>
      {budget && <><div><dt>Hoàn ngân sách nhà bán</dt><dd>{money(budget.seller_vnd)}</dd></div>
        <div><dt>Hoàn ngân sách nền tảng</dt><dd>{money(budget.platform_vnd)}</dd></div></>}
      {data.seller_share != null && <div><dt>Phần nhà bán chịu</dt><dd>{money(data.seller_share)}</dd></div>}
      {data.seller_freight_share!=null&&Number(data.seller_freight_share)>0&&<div><dt>Cước thu hồi Nhà bán</dt><dd>{money(data.seller_freight_share)}</dd></div>}
      {Number(data.platform_freight_reversal_vnd)>0&&<div><dt>Đảo tài trợ cước của sàn</dt><dd>{money(data.platform_freight_reversal_vnd)}</dd></div>}
      {data.local_shipping_platform_reversed_vnd > 0 && <div><dt>Đảo tài trợ cước nội thành của sàn</dt><dd>{money(data.local_shipping_platform_reversed_vnd)}</dd></div>}
      {data.local_shipping_seller_reversed_vnd > 0 && <div><dt>Đảo tài trợ cước nội thành của Seller</dt><dd>{money(data.local_shipping_seller_reversed_vnd)}</dd></div>}
      {data.external_resolution_id&&<div><dt>Kết luận hồ sơ kiện</dt><dd>#{data.external_resolution_id}</dd></div>}
      {data.cancel_unfulfilled&&<div><dt>Phạm vi hoàn</dt><dd>Hủy trước bàn giao · toàn bộ tiền hàng và cước</dd></div>}
      {fundingAdjustment
        ? <div><dt>Dòng tiền Customer</dt><dd>Không có giao dịch hoàn</dd></div>
        : <>
          {data.channel && <div><dt>Kênh hoàn</dt><dd>{channels[data.channel]}</dd></div>}
          {data.funded_by && <div><dt>Bên chịu khoản chi</dt><dd>{funders[data.funded_by]}</dd></div>}
        </>}
    </dl>
    <details onToggle={async event => {
      if (!event.currentTarget.open || history !== undefined) return
      try { setHistory(await api.adminReconciliationCaseDetail(row.id)) }
      catch { setHistory(null) }
    }}>
      <summary>Lịch sử xử lý và chứng từ</summary>
      {history && <History rows={history.history || []} />}
      {history?.failed_evidence?.unavailable && <p role="alert">Chứng từ xác minh chưa chi chưa khả dụng. Cần đối soát.</p>}
      {history?.failed_evidence && !history.failed_evidence.unavailable && <>
        <p>Mã giao dịch chưa chi {history.failed_evidence.movement_ref} · {money(history.failed_evidence.verified_amount_vnd)}</p>
        <p>SHA-256 của ảnh chứng từ <code>{history.failed_evidence.proof_sha256}</code></p>
        <AuthorizedDeliveryPhoto url={history.failed_evidence.url} alt="Ảnh chứng từ xác minh chưa chi" className="codEvidenceFull" />
      </>}
      {history === null && <p role="alert">Không tải được lịch sử.</p>}
      {row.movement_ref && <p>Mã giao dịch {row.movement_ref}</p>}
      {row.transfer_evidence_url && <AuthorizedDeliveryPhoto url={row.transfer_evidence_url} alt="Ảnh chứng từ chuyển tiền" className="codEvidenceFull"/>}
    </details>
    {row.status === 'PENDING' && <FinancialActionBoundary><form className="financeForm" onSubmit={event => state.submit(event, async fields => {
      if ((positive || bankFailure) && !amountReady) throw new Error('Hồ sơ chưa đủ dữ liệu số tiền để phê duyệt hoặc xác nhận tiền')
      if (!closeEnough) throw new Error('Số tiền trên chứng từ khác số tiền phải xử lý')
      if (bankFailure && !fields.failure_confirmed) throw new Error('Cần xác nhận đã đối soát giao dịch chưa chi')
      await api.adminDecideReconciliation(row.id, {
        status: decision, reason: positive ? 'EVIDENCE_VERIFIED' : ['NEEDS_EVIDENCE','PROCESSING','UNKNOWN'].includes(decision) ? 'EVIDENCE_INCOMPLETE' : decision==='FAILED_VERIFIED'?'NOT_EXECUTED':'EVIDENCE_REJECTED',
        evidence_ref: fields.evidence_ref, movement_ref: needsBankProof ? fields.movement_ref : undefined,
        verified_amount: needsBankProof ? Number(reported) : positive && row.kind !== 'SHIPPING' ? amount : undefined,
        transfer_image: (bankFailure || execution && stagedPayos) ? await encodedEvidence(fields.transfer_image) : undefined,
      }, { title: (fundingAdjustment ? 'Đảo tài trợ cước sàn' : fundingOnly ? 'Hoàn ngân sách ưu đãi' : caseNames[row.kind]) + ' · Đơn #' + row.order_id,
        recipient: refund && !fundingOnly ? row.customer_name : row.shop_name,
        amount: freightReversal ? freightReversal + (amount ?? 0) : budget ? amounts.fundingTotal : amount })
      setDecision('')
      setReported('')
      setPreview(null)
      setHistory(undefined)
      refresh()
    })}>
      <label>Thao tác<select aria-label="Thao tác" value={decision} onChange={event => { setDecision(event.target.value); setReported(''); setPreview(null) }} required>
        <option value="">Chọn thao tác</option>
        <option value={approval ? 'APPROVED' : 'APPLIED'} disabled={!amountReady||executionState==='FAILED_VERIFIED'}>{fundingAdjustment ? (approval ? 'Duyệt điều chỉnh tài trợ' : 'Ghi nhận đảo tài trợ') :
          approval ? 'Duyệt để chuyển thủ công' : external ? 'Xác nhận đã chi / thu' : 'Duyệt'}</option>
        {bankExecution&&amount>0&&row.approved_at&&executionState==='APPROVED'&&<option value="PROCESSING">Ghi nhận đang xử lý</option>}
        {bankExecution&&amount>0&&['PROCESSING','UNKNOWN'].includes(executionState)&&<><option value="UNKNOWN">Kết quả giao dịch chưa xác định</option><option value="FAILED_VERIFIED">Xác minh chưa chi · cần chứng từ riêng</option></>}
        <option value="NEEDS_EVIDENCE" disabled={!!row.approved_at}>Yêu cầu bổ sung</option><option value="REJECTED" disabled={['PROCESSING','UNKNOWN'].includes(executionState)}>Từ chối</option>
      </select></label>
      {decision && <>
        {decision==='FAILED_VERIFIED'&&<p>{bankFailure
          ? 'Đối soát kết quả ngân hàng trước khi xác minh chưa chi. Việc tải ảnh lên chưa xác nhận kết quả giao dịch.'
          : 'Chọn ảnh chứng từ xác minh giao dịch chưa chi của đúng kiện. Đối soát trước khi giải phóng giữ chỗ.'}</p>}
        {unitAllocation&&decision==='APPLIED'&&amount>0&&<p>Xác minh chứng từ chuyển khoản thủ công trên TEST; không phải xác nhận từ API payOS.</p>}
        {decision==='FAILED_VERIFIED'&&!bankFailure?<label>Chứng từ xác minh chưa chi<select name="evidence_ref" aria-label="Chứng từ xác minh chưa chi" required defaultValue=""><option value="">Chọn ảnh chứng từ của kiện</option>{failureDocuments.map(doc=><option key={doc.id} value={'external-doc:'+doc.id}>Ảnh chứng từ · {when(doc.created_at)}</option>)}</select>{failureError&&<span role="alert">{failureError}</span>}</label>:<label>Mã chứng từ<input name="evidence_ref" key={decision} defaultValue={positive && !execution ? row.evidence_ref : ''} required minLength={6} maxLength={100}/></label>}
        {needsBankProof && <>
          <label>Mã giao dịch ngân hàng<input name="movement_ref" required minLength={6} maxLength={100}/></label>
          <label>Số tiền trên chứng từ (VND)<input type="number" step=".01" min="0" value={reported} onChange={e => setReported(e.target.value)} required/></label>
          {reported !== '' && !closeEnough && <p role="alert">Chứng từ chưa khớp {money(amount)}.</p>}
          {(stagedPayos || bankFailure) && <label>Ảnh chứng từ (tối đa 2 MB)<input type="file" name="transfer_image" accept="image/jpeg,image/png,image/webp" required
            onChange={event => setPreview(event.target.files[0] ? URL.createObjectURL(event.target.files[0]) : null)}/></label>}
          {bankFailure && <label><input type="checkbox" name="failure_confirmed" required />Tôi đã đối soát chứng từ ngân hàng và xác minh giao dịch chưa chi.</label>}
          {preview && <img className="codEvidenceFull" src={preview} alt="Xem trước ảnh chứng từ" />}
        </>}
        <button className="secondary" disabled={state.busy || !closeEnough || ((positive || bankFailure) && !amountReady)}>Lưu thao tác</button>
      </>}
    </form></FinancialActionBoundary>}
  </article>
}

function CarrierInvoice({parcelId,busy}) {
  const [documents,setDocuments]=useState([]),[error,setError]=useState(''),[attempt,setAttempt]=useState(0)
  useEffect(()=>{let active=true;setDocuments([]);setError('')
    api.externalClaims(parcelId,true).then(data=>{
      if(!carrierFinanceContext(data,parcelId))throw new Error('Chưa tải được chứng từ của kiện.')
      if(active)setDocuments(data.documents)
    }).catch(error=>{if(active)setError(error.message)})
    return()=>{active=false}
  },[parcelId,attempt])
  return <div className="carrierInvoice">
    <label>Ảnh chứng từ chi phí hãng<select name="evidence_ref" aria-label="Ảnh chứng từ chi phí hãng" required disabled={busy} defaultValue="">
      <option value="">Chọn ảnh đã lưu trong hồ sơ kiện</option>
      {documents.map((doc,index)=><option key={doc.id} value={'external-doc:'+doc.id}>Chứng từ {index+1} · {when(doc.created_at)}</option>)}
    </select></label>
    {error&&<p role="alert">{error}</p>}
    {!documents.length&&<small>Bổ sung ảnh trong hồ sơ giao nhận của kiện, rồi tải lại danh sách ảnh.</small>}
    <button type="button" className="secondary" disabled={busy} onClick={()=>setAttempt(value=>value+1)}>Tải lại ảnh chứng từ</button>
  </div>
}

export function AdminSellerFinance() {
  const { user, storefrontMode, storefrontModeStatus } = useStore()
  const localShipping = storefrontModeStatus === 'ready' && storefrontMode?.local_shipping_voucher_checkout_enabled
  const submitCase = async (parcel, body) => {
    if(!Number.isSafeInteger(user?.id))throw new Error('Chưa xác minh được phiên Admin. Hãy tải lại trang trước khi lập hồ sơ.')
    const result=await (COMMERCIAL_LIVE
      ? submitFinanceIntent(financeIntentSlot(user.id, 'case-' + parcel), body,
        key => api.adminSubmitReconciliation(parcel, body, key))
      : api.adminSubmitReconciliation(parcel, body, automaticRef()))
    setCaseReload(value=>value+1)
    return result
  }
  const [caseReload, setCaseReload] = useState(0)
  const [refundParcel, setRefundParcel] = useState('')
  const [caseFormError, setCaseFormError] = useState('')
  const [caseKind, setCaseKind] = useState('SHIPPING')
  const [refundLines, setRefundLines] = useState([])
  const [refundQuantities,setRefundQuantities]=useState({}),[unitQuote,setUnitQuote]=useState(null),[quoteError,setQuoteError]=useState('')
  const unitSelection=refundSelection(refundQuantities),unitSignature=JSON.stringify(unitSelection)
  const [lineError, setLineError] = useState('')
  const [carrierContext,setCarrierContext]=useState(null),[carrierState,setCarrierState]=useState('idle'),[carrierCancel,setCarrierCancel]=useState(false),[carrierFreight,setCarrierFreight]=useState('')
  useEffect(() => {
    let current = true
    setRefundLines([]);setRefundQuantities({});setUnitQuote(null);setQuoteError('')
    setLineError('');setCarrierContext(null);setCarrierState('idle');setCarrierCancel(false);setCarrierFreight('')
    if (!COMMERCIAL_LIVE || caseKind !== 'REFUND' || !refundParcel) return
    setCarrierState('loading')
    const timer=setTimeout(()=>{
      api.adminRefundLines(refundParcel).then(lines=>{if(current)setRefundLines(lines)}).catch(error=>{if(current)setLineError(error.message)})
      api.externalClaims(refundParcel,true).then(data=>{
        if(!carrierFinanceContext(data,refundParcel))throw new Error('Phản hồi hồ sơ kiện chưa đầy đủ.')
        if(current){setCarrierContext(data);setCarrierState('ready')}
      }).catch(error=>{if(current){setCarrierState(error.status===404?'not-carrier':'error');if(error.status!==404)setLineError(error.message)}})
    },250)
    return () => { current = false; clearTimeout(timer) }
  }, [refundParcel, caseKind, caseReload])
  useEffect(()=>{
    setUnitQuote(null);setQuoteError('')
    if(!carrierContext||carrierCancel||!unitSelection.length)return
    const controller=new AbortController();let active=true
    const timer=setTimeout(()=>api.adminRefundPreview(refundParcel,unitSelection,controller.signal).then(value=>{
      if(!validRefundPreview(value,unitSelection))throw new Error('Phản hồi phân bổ chưa đầy đủ; chưa thể lập hồ sơ.')
      if(active)setUnitQuote({signature:unitSignature,parcel:refundParcel,value})
    }).catch(error=>{if(active&&!controller.signal.aborted)setQuoteError(error.message)}),250)
    return()=>{active=false;clearTimeout(timer);controller.abort()}
  },[refundParcel,carrierContext,carrierCancel,unitSignature])
  const currentUnitQuote=unitQuote?.signature===unitSignature&&unitQuote.parcel===refundParcel&&carrierContext?.parcel_id===Number(refundParcel)?unitQuote.value:null
  const quotePending=!!carrierContext&&!carrierCancel&&unitSelection.length>0&&!currentUnitQuote
  const [seller, setSeller] = useState(null)
  const [ledgerCheck, setLedgerCheck] = useState(null)
  const [filters, setFilters] = useState({ status: 'PENDING', kind: '', shop_id: '' })
  const [policy, setPolicy] = useState({})
  const [query] = useSearchParams()
  const focusCase = query.get('case')
  useEffect(() => { if (COMMERCIAL_LIVE) api.adminFinancePolicy().then(setPolicy).catch(() => {}) }, [])
  const [reconciliation, setReconciliation] = useState({ available: false, cases: [], obligations: [] })
  useEffect(() => {
    for (const row of reconciliation.cases) {
      if (row.submitted_by === user?.id) acknowledgeFinanceIntent(financeIntentSlot(user.id, 'case-' + row.parcel_id), row.request_key)
    }
    if (focusCase) document.getElementById(`finance-case-${focusCase}`)?.scrollIntoView({block: "start"})
  }, [focusCase, reconciliation.cases, user?.id])
  useEffect(() => {
    let current = true
    setReconciliation({ available: false, loading: true, cases: [], obligations: [] })
    Promise.all([
      api.adminReconciliationCases(filters).then(value => ({ ok: true, value }), () => ({ ok: false, value: [] })),
      api.adminReconciliationObligations().then(value => ({ ok: true, value }), () => ({ ok: false, value: [] })),
    ]).then(([casesResult, obligationsResult]) => {
      if (current) setReconciliation({ cases: casesResult.value, obligations: obligationsResult.value,
        available: casesResult.ok, obligationsError: !obligationsResult.ok })
    })
    return () => { current = false }
  }, [filters, caseReload])
  const state = useFinance(async () => {
    const [banks, candidates, settlements, withdrawals, shops, driverFinance, walletFundings] = await Promise.all([
      api.adminFinanceBanks().catch(() => null), api.adminSettlementCandidates().catch(() => null),
      api.adminSettlementHistory().catch(() => null), api.adminSellerWithdrawals().catch(() => null),
      api.adminGetShops().catch(() => null), COMMERCIAL_LIVE ? api.adminDriverWallets().catch(() => null) : null,
      COMMERCIAL_LIVE ? api.adminWalletFundings().catch(() => null) : null,
    ])
    return { banks, candidates, settlements, withdrawals, shops, driverFinance, walletFundings }
  }, true)
  const data = state.data
  return <section className="financePanel">
    <h2>Đối soát doanh thu và rút tiền</h2>
    <PaymentAvailabilityNotice />
    <FinanceW04 role="ADMIN" />
    <p>Nhà bán nhận tiền rút qua chuyển khoản thủ công. Xác nhận chi sau khi kiểm tra chứng từ và tài khoản thụ hưởng.</p>
    <Feedback state={state} />
    {data && <>
      <section className="financeBox">
        <h3>Xác minh thụ hưởng</h3>
        <p className="financeHint">Nhập thông tin theo chứng từ ngân hàng để đối chiếu với tài khoản Seller đã lưu.</p>
        {data.banks === null && <p role="alert">Chưa tải được tài khoản chờ xác minh. <button onClick={state.reload}>Tải lại</button></p>}
        {data.banks?.length === 0 && <p>Không có tài khoản chờ xác minh.</p>}
        {data.banks?.map(bank => <BankVerification key={bank.id} bank={bank} state={state} />)}
      </section>
      <section className="financeBox">
        <h3>Kiện hàng chờ quyết toán</h3>
        {data.candidates === null && <p role="alert">Chưa tải được kiện chờ quyết toán. <button onClick={state.reload}>Tải lại</button></p>}
        {data.candidates?.length === 0 && <p>Không có kiện đã giao chờ quyết toán.</p>}
        {data.candidates?.map(row => <details key={row.seller_order_id}>
          <summary>Đơn #{row.order_id} · Kiện #{row.seller_order_id} · {row.shop_name || 'Nhà bán #' + row.seller_id}
            {' · '}{channels[row.payment_method]} · {row.payment_status === 'REFUNDED' ? 'Đã hoàn toàn bộ'
              : ['PAID','PARTIALLY_REFUNDED'].includes(row.payment_status) ? 'Đã xác minh thanh toán' : 'Chưa xác minh thanh toán'}</summary>
          <p>Hàng {money(row.goods)} · Phí nền tảng {money(row.commission)} · Phí giao {money(row.shipping_charge)}</p>
          {row.fulfillment_method==='EXTERNAL'&&<p>Phí giao thuộc khoản phải trả Nhà bán. Nhà bán chịu chi phí hãng; không tính hoa hồng trên cước. Chọn ảnh chứng từ đã lưu trong hồ sơ giao nhận của kiện để đối chiếu chi phí.</p>}
          {row.settlement_blocked_reason?<p role="status">{row.settlement_blocked_reason}</p>
          : !(row.can_settle ?? ['PAID', 'PARTIALLY_REFUNDED'].includes(row.payment_status)) ? <p>Kiểm tra chứng từ thu tiền trước khi quyết toán.</p> :
          <FinancialActionBoundary><form className="financeForm" onSubmit={event => state.submit(event, fields => api.adminSettleParcel(row.seller_order_id, fields,
            {title: 'Quyết toán đơn #' + row.order_id, recipient: row.shop_name, amount: fields.confirmed_amount}))}>
            <label>Luồng tiền<select name="custody" defaultValue={row.local_freight ? 'DIRECT' : 'PLATFORM'}>
              {!row.local_freight && <option value="PLATFORM">Nền tảng thực giữ</option>}
              {row.payment_method === 'COD' && <option value="DIRECT">Đã trả trực tiếp cho Seller</option>}
            </select></label>
            <label>{row.local_freight || row.prepaid_driver_entitlement_vnd != null ? 'Quyền lợi Driver theo cước gốc (VND)' : 'Chi phí giao đã xác minh (VND)'}
              <input name="shipping_cost" type="number" min="0" step="0.01" required
                readOnly={Boolean(row.local_freight) || row.prepaid_driver_entitlement_vnd != null}
                defaultValue={row.local_freight?.driver_entitlement_vnd ?? row.prepaid_driver_entitlement_vnd} />
            </label>
            <label>Số tiền xác minh (VND)<input name="confirmed_amount" type="number" min="0" step="0.01" defaultValue={Number(row.goods) + Number(row.shipping_charge)} required /></label>
            {row.fulfillment_method==='EXTERNAL'?<CarrierInvoice parcelId={row.seller_order_id} busy={state.busy}/>:<ReferenceField/>}<button className="secondary" disabled={state.busy}>Ghi nhận quyết toán</button>
          </form></FinancialActionBoundary>}
        </details>)}
        {data.settlements === null && <p role="alert">Chưa tải được lịch sử quyết toán. <button onClick={state.reload}>Tải lại lịch sử</button></p>}
        {data.settlements?.length > 0 && <details><summary>Kiện đã quyết toán</summary>
          <ul className="financeList">{data.settlements.map(row => <li key={row.seller_order_id}>#{row.seller_order_id} · Ghi có {money(row.credit)} · {row.evidence_ref}</li>)}</ul>
        </details>}
      </section>
      <section className="financeBox">
        <h3>Yêu cầu rút tiền</h3>
        {data.withdrawals?.map(row => <WithdrawalReview key={row.id + row.status} row={row} state={state} />)}
        {data.withdrawals === null && <p role="alert">Chưa tải được yêu cầu rút tiền. <button onClick={state.reload}>Tải lại</button></p>}
        {data.withdrawals?.length === 0 && <p>Chưa có yêu cầu rút tiền.</p>}
      </section>
      {COMMERCIAL_LIVE && <section className="financeBox">
        <h3>Tài khoản nhận tiền và yêu cầu rút của tài xế</h3>
        {!data.driverFinance ? <p>Chưa tải được dữ liệu ví tài xế.</p> : <>
          {!data.driverFinance.banks.length && <p>Chưa có tài khoản tài xế chờ xác minh.</p>}
          {data.driverFinance.banks.map(bank => <BankVerification key={bank.id} bank={bank} state={state} driver />)}
          {data.driverFinance.withdrawals.map(row => <WithdrawalReview key={row.id + row.status}
            row={row} state={state} review={api.adminReviewDriverWithdrawal} />)}
          {!data.driverFinance.withdrawals.length && <p>Chưa có yêu cầu rút tiền của tài xế.</p>}
        </>}
      </section>}
      {COMMERCIAL_LIVE && <section className="financeBox">
        <h3>Đối soát nạp ví payOS</h3>
        {data.walletFundings === null ? <p>Chưa tải được dữ liệu đối soát nạp ví.</p> :
          data.walletFundings.length === 0 ? <p>Chưa có giao dịch nạp tiền.</p> :
          <ul className="financeList">{data.walletFundings.map(row => <li key={row.id} id={`payos-funding-${row.id}`}>
            <strong>{row.role === 'SELLER' ? 'Seller' : 'Customer'} #{row.user_id} · {money(row.amount_vnd)}</strong>
            <small>{row.requires_review ? 'Cần đối soát' : ({
              PAID: 'Đã ghi có', PENDING: 'Chờ thanh toán', UNKNOWN: 'Chờ kiểm tra', EXPIRED: 'Đã hết hạn',
            }[row.status] || labels[row.status] || row.status)} · {row.id}</small>
            {(row.requires_review || ['UNKNOWN', 'PENDING', 'REVIEW'].includes(row.status)) && <FinancialActionBoundary><form
              onSubmit={event => state.submit(event, () => api.adminReconcileWalletFunding(row.id),
                'Đã kiểm tra trạng thái giao dịch từ payOS.')}>
              <button type="submit" className="secondary smallBtn" disabled={state.busy}>Kiểm tra trạng thái payOS</button>
            </form></FinancialActionBoundary>}
          </li>)}</ul>}
      </section>}
      {COMMERCIAL_LIVE && <AdminPayOSLookup walletFundings={data.walletFundings} />}
      <section className="financeBox">
        <h3>Kiểm tra sổ cái Seller</h3>
        <form className="financeForm" onSubmit={event => state.submitRead(event, async fields => {
          const [summary, integrity] = await Promise.all([
            api.adminSellerFinance(fields.seller_id), api.adminSellerLedgerIntegrity(fields.seller_id),
          ])
          setSeller(summary); setLedgerCheck(integrity)
        })}>
          <label>Seller ID<input name="seller_id" type="number" min="1" required /></label>
          <button className="secondary" disabled={state.busy}>Kiểm tra</button>
        </form>
        {seller && <>
          <p>Seller #{seller.seller_id} · Khả dụng {money(seller.summary.available)} · Giữ {money(seller.summary.reserved)}</p>
          <p role={Number(seller.summary.reconciliation_difference) ? 'alert' : undefined}>Chênh lệch đối soát {money(seller.summary.reconciliation_difference)}</p>
          {ledgerCheck && <p role={ledgerCheck.verified ? 'status' : 'alert'}>Kiểm tra ledger: {ledgerCheck.verified ? `PASS · ${ledgerCheck.movement_count} bút toán` : `FAIL · ${ledgerCheck.issues.map(issue => issue.code).join(', ')}`}</p>}
          <Ledger rows={seller.ledger} />
        </>}
      </section>
      <section className="financeBox">
        <h3>Đối soát ngoại lệ tài chính</h3>
            {!reconciliation.available
          ? <p role="status">{reconciliation.loading ? 'Đang tải hồ sơ đối soát…' : 'Chưa tải được hàng đợi đối soát.'}
              {!reconciliation.loading && <button onClick={() => setCaseReload(value => value + 1)}>Tải lại hồ sơ</button>}</p>
          : <>
            {data.shops === null && <p role="alert">Chưa tải được danh sách cửa hàng.</p>}
            <form className="financeForm" aria-label="Lọc hồ sơ đối soát" onSubmit={event => { event.preventDefault(); setCaseReload(value => value + 1) }}>
              <label>Cửa hàng<select aria-label="Lọc theo cửa hàng" value={filters.shop_id} onChange={event => setFilters(value => ({ ...value, shop_id: event.target.value }))}>
                <option value="">Tất cả cửa hàng</option>{data.shops?.map(shop => <option key={shop.id} value={shop.id}>{shop.name} · #{shop.id}</option>)}
              </select></label>
              <label>Loại hồ sơ<select aria-label="Lọc theo loại" value={filters.kind} onChange={event => setFilters(value => ({ ...value, kind: event.target.value }))}>
                <option value="">Tất cả loại</option><option value="SHIPPING">Phí vận chuyển</option><option value="REFUND">Hoàn tiền</option>
                <option value="REFUND_DEBT">Nợ hoàn tiền</option><option value="COMMISSION_DEBT">Nợ hoa hồng</option>
              </select></label>
              <label>Trạng thái<select aria-label="Lọc theo trạng thái" value={filters.status} onChange={event => setFilters(value => ({ ...value, status: event.target.value }))}>
                <option value="">Tất cả trạng thái</option><option value="PENDING">Chờ đối soát</option><option value="APPLIED">Đã áp dụng</option><option value="REJECTED">Từ chối</option>
              </select></label>
              <button className="secondary" disabled={state.busy}>Lọc hồ sơ</button>
            </form>
            <FinancialActionBoundary><form className="financeForm" onSubmit={event => {
              setCaseFormError('')
              return state.submit(event, fields => {
                if(carrierContext&&!carrierCancel&&(quotePending||quoteError||unitSelection.length&&!currentUnitQuote))throw new Error('Chưa xác minh được phân bổ của số lượng đã chọn.')
                return submitCase(
                Number(fields.parcel_id), {
                  kind: fields.kind, reason: fields.reason, evidence_ref: fields.evidence_ref,
                  ...(fields.kind === 'SHIPPING' ? { actual: Number(fields.actual) } : {}),
                  ...(fields.kind === 'REFUND' ? { goods: Number(fields.goods), freight: Number(fields.freight),
                    seller_share: Number(fields.seller_share), channel: fields.channel, funded_by: fields.funded_by,
                    seller_freight_share:carrierContext&&!carrierCancel?Number(fields.freight):0,
                    external_resolution_id:fields.external_resolution_id?Number(fields.external_resolution_id):null,
                    cancel_unfulfilled:!!carrierContext&&carrierCancel,
                    ...(carrierContext&&!carrierCancel&&Number(fields.platform_freight_reversal_vnd)>0
                      ?{platform_freight_reversal_vnd:Number(fields.platform_freight_reversal_vnd)}:{}),
                    ...(localShipping && !carrierContext && Number(fields.local_shipping_reversal_vnd) > 0
                      ? { [fields.local_shipping_source === 'SELLER' ? 'local_shipping_seller_reversed_vnd'
                        : 'local_shipping_platform_reversed_vnd']: Number(fields.local_shipping_reversal_vnd) } : {}),
                    ...(carrierContext ? (!carrierCancel&&currentUnitQuote?{refund_lines:currentUnitQuote.refund_lines}:{}) : refundLines.length ? { refund_lines: refundLines.filter(line =>
                      line.fully_funded ? fields['returned_' + line.id] === 'on' : Number(fields['line_' + line.id]) > 0)
                      .map(line => ({ item_id: line.id, goods_vnd: line.fully_funded ? 0 : Number(fields['line_' + line.id]),
                        ...(line.fully_funded && line.quantity != null ? { quantity: line.quantity } : {}) })) } : {}) } : {}),
                  ...(['REFUND_DEBT', 'COMMISSION_DEBT'].includes(fields.kind) ? { amount: Number(fields.amount) } : {}),
                })
              }, 'Đã lập hồ sơ đối soát.', false, setCaseFormError)
            }}>
              <label>Mã kiện<input name="parcel_id" type="number" min="1" required value={refundParcel} onChange={event => { setRefundParcel(event.target.value); setCaseFormError('') }} /></label>
              <label>Loại hồ sơ<select name="kind" aria-label="Loại hồ sơ" value={caseKind} onChange={event => { setCaseKind(event.target.value); setCaseFormError('') }}>
                <option value="SHIPPING">Chênh lệch phí giao</option><option value="REFUND">Hoàn tiền</option>
                <option value="REFUND_DEBT">Thu hồi công nợ hoàn tiền</option><option value="COMMISSION_DEBT">Thu hồi hoa hồng</option>
              </select></label>
              <label>Lý do<select name="reason"><option value="CARRIER_INVOICE">Hóa đơn đơn vị giao</option><option value="CUSTOMER_RETURN">Khách trả hàng</option><option value="GOODWILL">Hỗ trợ khách</option><option value="WRONG_ITEM">Giao sai hàng</option><option value="EXTERNAL_RECOVERY">Thu hồi ngoài hệ thống</option><option value="OTHER_VERIFIED">Khác đã xác minh</option></select></label>
              <ReferenceField />
              <label>Phí giao thực tế (VND, hồ sơ giao)<input name="actual" type="number" min="0" step="0.01" /></label>
              <label>Hoàn tiền hàng (VND){carrierContext?<input key={'carrier-goods-'+refundParcel} name="goods" type="number" value={carrierCancel?carrierContext.goods_cap_vnd:(currentUnitQuote?.goods_vnd||0)} readOnly/>:<input key="legacy-goods" name="goods" type="number" min="0" step="0.01"/>}</label>
              {lineError && <p role="alert">{lineError}</p>}
              {carrierContext&&!carrierCancel&&refundLines.map(line=><label key={refundParcel+'-units-'+line.id}>Số lượng hoàn {line.name} · đang giữ {line.reserved_quantity}, đã hoàn {line.refunded_quantity}, còn {line.remaining_quantity}<input aria-label={'Số lượng hoàn '+line.name} type="number" min="0" max={line.remaining_quantity} step="1" value={refundQuantities[line.id]||''} onChange={event=>{setUnitQuote(null);setRefundQuantities(value=>({...value,[line.id]:event.target.value}))}}/></label>)}
              {quotePending&&<p role="status">Đang xác minh phân bổ theo checkout…</p>}{quoteError&&<p role="alert">{quoteError}</p>}
              {!carrierContext&&refundLines.map(line => line.fully_funded ? <label key={refundParcel + '-' + line.id}>
                <input name={'returned_' + line.id} type="checkbox" />Chứng từ xác nhận đã thu hồi {line.quantity ? `đủ ${line.quantity} × ` : ''}{line.name} · {line.variant} (khách trả 0đ)
              </label> : <label key={refundParcel + '-' + line.id}>
                Hoàn cho {line.name} · {line.variant} (tối đa {money(line.remaining_vnd)})
                <input name={'line_' + line.id} type="number" min="0" max={line.remaining_vnd} step="1" />
              </label>)}
              <label>Hoàn phí giao (VND){carrierContext?<input key={'carrier-freight-'+refundParcel} name="freight" type="number" min="0" max={carrierContext.freight_cap_vnd} step="1" value={carrierCancel?carrierContext.freight_cap_vnd:carrierFreight} readOnly={carrierCancel} onChange={event=>setCarrierFreight(event.target.value)} required/>:<input key="legacy-freight" name="freight" type="number" min="0" step="0.01"/>}</label>
              <label>Phần Seller chịu (VND){carrierContext?<input key={'carrier-share-'+refundParcel} name="seller_share" type="number" value={carrierCancel?0:(currentUnitQuote?.seller_share_vnd||0)} readOnly/>:<input key="legacy-share" name="seller_share" type="number" min="0" step="0.01"/>}</label>
              {caseKind==='REFUND'&&carrierContext&&<fieldset className="carrierRefund"><legend>Kiện giao qua hãng vận chuyển</legend>
                <p>Chỉ hoàn theo payOS gốc đã đối soát. Trước bàn giao: hoàn đủ tiền hàng và cước. Sau bàn giao: cần kết luận có chứng từ; chọn số lượng và dùng phân bổ từ checkout. Duyệt hồ sơ chưa xác nhận đã hoàn tiền.</p>
                <label className="financeConfirm check-card"><input name="cancel_unfulfilled" type="checkbox" checked={carrierCancel} onChange={event=>setCarrierCancel(event.target.checked)}/>Hủy trả trước khi chưa bàn giao hãng</label>
                {!carrierCancel&&<label>Kết luận hoàn có chứng từ<select name="external_resolution_id" aria-label="Kết luận hoàn có chứng từ" defaultValue="" required>
                  <option value="">Chọn kết luận của Admin trong hồ sơ kiện</option>
                  {carrierContext.cases.flatMap(item=>item.events).filter(event=>event.action==='RESOLVE'&&event.details.outcome==='REFUND_AUTHORIZED').map(event=><option key={event.id} value={event.id}>Hồ sơ kiện · {when(event.created_at)} · tối đa cước {money(event.details.freight_vnd)}</option>)}
                </select></label>}
                {!carrierCancel&&carrierContext.cases.some(item=>item.events.some(event=>Number(event.details.platform_freight_reversal_vnd)>0))&&
                  <label>Đảo tài trợ cước của sàn (VND)<input type="number" name="platform_freight_reversal_vnd"
                    min="0" max="100000000" step="1"/>
                    <small>Nhập phần được phép đảo theo kết luận đã chọn. Khoản này tách khỏi tiền hoàn khách.</small>
                  </label>}
                <small>Sau bàn giao, cước hoàn giảm đúng khoản phải trả Nhà bán; không chuyển chi phí hãng sang nền tảng hoặc thu thêm của Khách. Trước bàn giao, Nhà bán chưa được quyết toán.</small>
              </fieldset>}
              {caseKind === 'REFUND' && localShipping && !carrierContext && <fieldset className="carrierRefund">
                <legend>Đảo tài trợ cước nội thành</legend>
                <label>Nguồn tài trợ cước<select name="local_shipping_source">
                  <option value="PLATFORM">Nền tảng</option><option value="SELLER">Nhà bán</option>
                </select></label>
                <label>Số tiền đảo tài trợ (VND)<input type="number" name="local_shipping_reversal_vnd" min="0" max="100000000" step="1" /></label>
              </fieldset>}
              <label>Kênh hoàn<select name="channel" aria-label="Kênh hoàn" key={carrierContext?.parcel_id||'internal'} defaultValue={carrierContext?'PAYOS':'WALLET'}>{!carrierContext&&<><option value="WALLET">Ví AI FLOWER</option><option value="COD">Thu tiền khi giao</option></>}<option value="PAYOS">payOS</option></select></label>
              <label>Bên đã tài trợ<select name="funded_by" aria-label="Bên đã tài trợ"><option value="PLATFORM">Nền tảng</option>{!carrierContext&&<option value="SELLER">Nhà bán</option>}</select></label>
              <label>Công nợ cần thu hồi (VND)<input name="amount" type="number" min="0.01" step="0.01" /></label>
              {caseFormError && <p role="alert">{caseFormError}</p>}
              <button className="secondary" disabled={state.busy||(caseKind==='REFUND'&&(!!lineError||quotePending||!!quoteError||['loading','error'].includes(carrierState)||carrierContext?.business_write_allowed===false))}>Lập hồ sơ đối soát</button>
            </form></FinancialActionBoundary>
            <h4>Hồ sơ chờ đối soát</h4>
            {!reconciliation.cases.length && <p>Chưa có hồ sơ.</p>}
            {reconciliation.cases.map(row => <ReconciliationCase key={row.id} row={row} policy={policy} state={state} refresh={() => setCaseReload(value => value + 1)}/>)}
            <h4>Công nợ Seller</h4>
            {!reconciliation.obligationsError && !reconciliation.obligations.length && <p>Không có công nợ đang mở.</p>}
            {reconciliation.obligationsError && <p role="alert">Chưa tải được công nợ. <button onClick={() => setCaseReload(value => value + 1)}>Tải lại công nợ</button></p>}{reconciliation.obligations.map(row => <p key={`${row.parcel_id}:${row.kind}`}>Seller #{row.seller_id} · Shop #{row.shop_id} · Kiện #{row.parcel_id} · {row.payment_method} / {row.custody || 'chưa quyết toán'} · {row.kind} {money(row.amount)}</p>)}
          </>}
      </section>
    </>}
  </section>
}

export function SellerDeliveryClosures({ shop }) {
  const state = useFinance(() => api.sellerDeliveryClosures(shop.id))
  return <section className="financeBox">
    <h3>Ngày nghỉ giao hàng</h3>
    <Feedback state={state} />
    {state.data && <>
      <form className="financeForm" onSubmit={event => state.submit(event, fields => api.setSellerDeliveryClosure(shop.id, fields.day, true))}>
        <label>Ngày nghỉ<input name="day" type="date" required /></label><button className="secondary" disabled={state.busy}>Đóng lịch ngày này</button>
      </form>
      <ul className="financeList">{state.data.map(day => <li key={day}><form onSubmit={event => state.submit(event, () => api.setSellerDeliveryClosure(shop.id, day, false))}>
        {day}&nbsp;<button className="secondary smallBtn" disabled={state.busy}>Mở lại</button>
      </form></li>)}</ul>
    </>}
  </section>
}

const packingFields = [
  ['mass_g', 'Khối lượng (g)', 100000],
  ['length_mm', 'Dài (mm)', 5000],
  ['width_mm', 'Rộng (mm)', 5000],
  ['height_mm', 'Cao (mm)', 5000],
]

function PackingForm({ variant }) {
  const state = useFinance(async () => (await api.variantShippingProfile(variant)) || {})
  return <>
    <Feedback state={state} />
    {state.data && <form className="financeForm" onSubmit={event => state.submit(event, fields => api.saveVariantShippingProfile(
      variant, Object.fromEntries(Object.entries(fields).map(([key, value]) => [key, Number(value)]))
    ))}>
      {packingFields.map(([key, label, max]) => <label key={key}>{label}<input
        name={key} type="number" min="1" max={max} step="1" defaultValue={state.data[key] ?? ''} required
      /></label>)}
      <button className="secondary" disabled={state.busy}>Lưu kích thước kiện</button>
    </form>}
  </>
}

export function SellerPackingProfiles({ products }) {
  const [variant, setVariant] = useState('')
  return <section className="financeBox">
    <h3>Thông tin kiện hàng</h3>
    <div className="financeForm">
      <label>Biến thể<select value={variant} onChange={event => setVariant(event.target.value)}>
        <option value="">Chọn sản phẩm và biến thể</option>
        {products.flatMap(product => (product.variants || []).map(item => <option key={item.id} value={item.id}>{product.name} · {item.name}</option>))}
      </select></label>
    </div>
    {variant && <PackingForm key={variant} variant={variant} />}
  </section>
}
