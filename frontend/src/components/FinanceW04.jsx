import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, FINANCE_W04_TEST } from '../services/api'
import { financeIntentSlot, submitFinanceIntent } from '../services/financeIntent'
import { acknowledgedFinanceW04, canCheck, errorW04, explicitFinanceDecision, integerVnd, labelW04, moneyW04, statusW04 } from '../services/financeW04'
import { useStore } from '../context/StoreContext'
import './financeW04.css'

const base = '/admin/finance/w04'
const w03 = '/admin/finance/w03'
const walletLabels = {
  customer_available:'Số dư khả dụng', customer_held:'Số dư tạm giữ',
  restricted_funding:'Vốn tự nạp khả dụng', available:'Doanh thu đủ điều kiện rút',
  pending_estimate:'Doanh thu chờ quyết toán', reserved:'Giữ cho yêu cầu rút',
  legacy_funding_unclassified:'Tiền cũ cần phân loại', commission_debt:'Công nợ phí nền tảng',
  refund_debt:'Công nợ hoàn tiền', seller_cod_debt:'Công nợ ứng COD', seller_promotion_reserved:'Dự phòng khuyến mãi', commission_refunded:'Hoa hồng đã hoàn về doanh thu',
  driver_earning_pending:'Thu nhập chờ quyết toán', fee_debit:'Phí tài xế đã khấu trừ', fee_refund:'Phí hoàn về ví thu nhập', reported_advance_vnd:'Ứng COD chưa đối soát',
  reported_collection_pending_vnd:'COD báo thu chờ đối soát', driver_cod_verified_collection:'COD đã xác minh thu',
  driver_cod_handoff_review:'COD còn chờ xác định bàn giao', driver_reimbursement:'Hoàn ứng ghi vào ví riêng',
}
const liabilityLabels = {
  customer_available:'Ví khách khả dụng', seller_capital:'Vốn nhà bán', seller_capital_unclassified:'Vốn cũ chưa phân loại',
  seller_promotion_reserved:'Dự phòng khuyến mãi', commission_refunded:'Hoa hồng đã hoàn về doanh thu', seller_revenue:'Doanh thu nhà bán', seller_held:'Giữ tiền nhà bán',
  driver_available:'Thu nhập tài xế', driver_held:'Giữ tiền tài xế', driver_reimbursement:'Hoàn ứng tài xế', driver_cod_refund_pending:'Ứng COD đã duyệt, còn phải hoàn',
  cod_surplus_pending:'COD thu thừa còn phải hoàn', review_payable:'Tiền cần đối soát', unmatched_callback_payable:'Thông báo thanh toán chưa khớp',
  order_clearing:'Tiền đơn chờ phân bổ', order_refunds_pending:'Hoàn đơn đang chờ',
}
const fundingLimits = { min_vnd:'Tối thiểu mỗi lần', max_vnd:'Tối đa mỗi lần', daily_vnd:'Trần trong ngày',
  monthly_vnd:'Trần trong tháng', balance_vnd:'Trần số dư', pending_vnd:'Trần tiền đang chờ' }
const date = value => value ? new Intl.DateTimeFormat('vi-VN', {
  timeZone:'Asia/Ho_Chi_Minh', dateStyle:'short', timeStyle:'short',
}).format(new Date(/Z$|[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z')) : 'Chưa có'

function validRead(path,data) {
  if (!data || typeof data!=='object' || Array.isArray(data)) return false
  if (path==='/finance/w04/capabilities') return typeof data.read_only==='boolean'
  if (path.startsWith('/finance/w04/wallet?')) return Boolean(data.balances && Array.isArray(data.refunds?.items))
  if (path===base+'/overview') return Boolean(data.liabilities && 'known_net_vnd' in data)
  return Array.isArray(data.items)
}

function useRead(path, owner, revision=0) {
  const [snapshot, setSnapshot] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const valid = snapshot?.owner === owner && snapshot?.path === path ? snapshot : null
  useEffect(() => {
    if (!path || !owner) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal,AbortSignal.timeout(12000)])
    let current = true
    setSnapshot(prior => ({ owner,path,loading:true,data:prior?.owner===owner && prior?.path===path ? prior.data : null }))
    api.financeW04Get(path,signal).then(data=>{
      if (!validRead(path,data)) throw new Error('Invalid finance projection')
      return data
    }).then(
      data => { if (current) setSnapshot({ owner,path,data }) },
      error => { if (current) setSnapshot(prior => ({ ...prior,owner,path, error,loading:false })) },
    )
    return () => { current = false; controller.abort() }
  },[path, owner, revision, attempt])
  return { ...valid, loading:!valid || valid.loading, reload:() => setAttempt(value=>value+1) }
}

function ReadState({ state }) {
  return <>
    {state.loading && <p role="status">Đang tải dữ liệu tài chính…</p>}
    {state.error && <p role="alert">{errorW04(state.error)} {state.data && 'Đang hiển thị dữ liệu lần tải trước.'}{' '}
      <button type="button" className="secondary" onClick={state.reload}>Tải lại</button></p>}
  </>
}

function Metrics({ records, labels }) {
  return <dl className="w04Metrics">{Object.entries(labels).map(([key,title]) =>
    Object.hasOwn(records,key) && <div key={key}><dt>{title}</dt><dd>{moneyW04(records[key])}</dd></div>)}</dl>
}

function Pager({ offset,next,onPage }) {
  return <div className="w04Actions">
    {offset > 0 && <button type="button" className="secondary" onClick={()=>onPage(Math.max(0,offset-25))}>Trang trước</button>}
    {next != null && <button type="button" className="secondary" onClick={()=>onPage(next)}>Trang sau</button>}
  </div>
}

function Overpayments({ owner }) {
  const path='/finance/w041/order-overpayments'
  const state=useRead(path,owner)
  const action=useAction(owner)
  return <details>
    <summary>Khoản thanh toán thừa đã đối chiếu quyền nhận</summary>
    <ReadState state={state}/><ActionFeedback action={action}/>
    {state.data?.items.length===0 && <p>Chưa có hồ sơ xác minh cho tài khoản này.</p>}
    <ul className="w04Records">{state.data?.items.map(row=><li key={row.id}>
      <b>{moneyW04(row.amount_vnd)} · {statusW04(row.status)}{row.channel && ' · '+labelW04(row.channel)}</b>
      {row.accepted_at && <p>Đã ghi nhận đồng ý nhận khoản này về ví.</p>}
      {state.data.consent_enabled && !state.loading && !state.error && row.status==='PENDING'
        && !row.accepted_at && row.id!==action.acceptedId && <form className="w04Form" onSubmit={event=>{
          event.preventDefault()
          action.run((row.channel==='COD'?'/finance/w05/cod-surpluses':path)+'/'+row.id+'/consent',undefined,'w041-overpayment-'+row.id,state.reload)
        }}>
          <label className="w04Checkbox"><input required type="checkbox"/> Tôi đồng ý nhận khoản đã xác minh về ví AI FLOWER.</label>
          <button className="primary" disabled={action.busy}>Đồng ý nhận khoản thừa</button>
        </form>}
    </li>)}</ul>
  </details>
}

function WalletRead({ owner, role, capabilities }) {
  const [offset,setOffset] = useState(0)
  const data = useRead('/finance/w04/wallet?offset='+offset, owner)
  const view = data.data
  const labels = role==='DRIVER' ? { ...walletLabels,available:'Thu nhập đủ điều kiện rút' } : walletLabels
  return <section className="w04Finance" aria-label="Chi tiết ví">
    <h3>Chi tiết ví và khoản hoàn</h3>
    <ReadState state={data} />
    {view && <>
      {view.wallet_active === false && <p role="status">Ví đang khóa. Khoản chờ hoàn vẫn được theo dõi.</p>}
      <Metrics records={view.balances} labels={labels} />
      {role==='DRIVER' && <p>Tiền COD báo thu cần đối soát riêng. Khoản hoàn ứng không tính vào thu nhập giao hàng.</p>}
      {view.limits && Object.entries(view.limits).map(([key,limit]) =>
        <details key={key}><summary>Hạn mức hiệu lực · {labelW04(key)}</summary><Metrics records={limit} labels={fundingLimits}/></details>)}
      {role==='SELLER' && <details><summary>Hồ sơ sử dụng và hoàn trả vốn</summary>
        <p>Hoàn vốn theo hồ sơ riêng. Số tiền đủ điều kiện rút chỉ lấy từ doanh thu đã ghi nhận.</p>
        {view.capital_cases?.length ? <ul>{view.capital_cases.map(row=><li key={row.id}>{labelW04(row.purpose)} · {moneyW04(row.amount_vnd)} · {statusW04(row.status)}</li>)}</ul>
          : <p>Chưa có hồ sơ sử dụng vốn.</p>}
      </details>}
      {role==='CUSTOMER' && capabilities.financial_closure && <Overpayments owner={owner}/>}
      <h4>Lịch sử hoàn tiền</h4>
      {!view.refunds.items.length && <p>Chưa có hồ sơ hoàn tiền trong trang này.</p>}
      <ul className="w04Records">{view.refunds.items.map(row=><li key={row.id}>
        <b>{moneyW04(row.amount_vnd)} · {statusW04(row.status)}</b>
        <p>{labelW04(row.source_kind)} · {labelW04(row.destination)}{row.parcel_id && ' · Kiện #'+row.parcel_id}</p>
        <small>{date(row.decided_at || row.created_at)} · {labelW04(row.reason,'Lý do được lưu trong hồ sơ đối soát')}</small>
        {role==='CUSTOMER' && row.order_id && <p><Link to={'/orders/'+row.order_id}>Xem đơn #{row.order_id}</Link></p>}
      </li>)}</ul>
      <Pager offset={offset} next={view.refunds.next_offset} onPage={setOffset}/>
    </>}
  </section>
}

function useAction(owner) {
  const [state,setState] = useState({})
  const guard = useRef(false)
  return {
    ...state,
    run:async (path,body,slot,onReload) => {
      if (guard.current) return
      guard.current = true
      setState({ busy:true })
      try {
        const send = async key=>{
          let result
          try {
            result = await api.financeW04Post(path,body,key,AbortSignal.timeout(12000))
          } catch (error) {
            if (error.status===503 && error.message==='W084_REVIEW_DECISION_DISABLED') error.beforeWrite = true
            throw error
          }
          if (!acknowledgedFinanceW04(result)) throw new Error('Chưa xác định kết quả giao dịch. Hãy tải lại hồ sơ.')
          return result
        }
        const result = slot ? await submitFinanceIntent(financeIntentSlot(owner,slot),body,send) : await send()
        setState({ acceptedId:result.accepted_at ? result.case_id : null, notice:result.accepted_at ? 'Đã ghi nhận đồng ý nhận tiền về ví. Hồ sơ vẫn chờ xử lý.'
          : 'Máy chủ đã ghi nhận hồ sơ · '+statusW04(result.status) })
        onReload()
      } catch(error) {
        setState({ error:errorW04(error) })
        if (error.beforeWrite || error.status===409) onReload()
      } finally { guard.current = false }
    },
  }
}

function ActionFeedback({ action }) {
  return <>{action.notice && <p role="status">{action.notice}</p>}{action.error && <p role="alert">{action.error}</p>}</>
}

function OrderRefunds({ owner,orderId,capabilities }) {
  const view = useRead('/orders/'+orderId+'/refund-cases',owner)
  const action = useAction(owner)
  return <section className="w04Finance" aria-label="Hoàn tiền đơn hàng">
    <h3>Hoàn tiền đơn hàng</h3>
    <ReadState state={view}/><ActionFeedback action={action}/>
    {view.data?.items.length===0 && <p>Chưa có hồ sơ hoàn tiền.</p>}
    <ul className="w04Records">{view.data?.items.map(row=><li key={row.case_id}>
      <b>Kiện #{row.parcel_id} · {statusW04(row.status)}</b>
      <p>{labelW04(row.payment_method)} → {labelW04(row.destination)}</p>
      <Metrics records={row} labels={{amount_vnd:'Tiền theo hồ sơ',goods_vnd:'Tiền hàng hoàn',freight_vnd:'Phí giao hoàn',
        received_vnd:'Tiền đã ghi nhận hoàn',platform_voucher_adjustment_vnd:'Điều chỉnh tài trợ voucher',loyalty_adjustment_vnd:'Điều chỉnh ưu đãi điểm'}}/>
      {row.consent_available && row.case_id!==action.acceptedId && capabilities.refund_enabled && <form className="w04Form" onSubmit={event=>{
        event.preventDefault()
        action.run('/orders/'+orderId+'/refund-cases/'+encodeURIComponent(row.case_id)+'/wallet-consent',
          undefined,'w04-consent-'+row.case_id,view.reload)
      }}>
        <label className="w04Checkbox"><input type="checkbox" required/> Tôi đồng ý nhận {moneyW04(row.amount_vnd)} về ví AI FLOWER cho hồ sơ này.</label>
        <p>Nếu cần hoàn về nguồn ban đầu, giữ nguyên lựa chọn hiện tại.</p>
        <button className="primary" disabled={action.busy || view.loading || !!view.error}>Đồng ý nhận về ví</button>
      </form>}
    </li>)}</ul>
  </section>
}

function EvidenceFields() {
  return <>
    <label>Mã lý do<input name="reason" pattern="[A-Za-z0-9._:\-]{8,100}" required/></label>
    <label>Mã chứng từ<input name="evidence" pattern="[A-Za-z0-9._:\-]{8,100}" required/></label>
  </>
}

const fieldsOf = event => Object.fromEntries(new FormData(event.currentTarget))
function Audit({ row }) {
  return <div className="w04Audit">
    {row.maker_id && <p>Lập bởi Admin #{row.maker_id} · {row.maker_evidence || 'Chứng từ chưa có'} · {date(row.created_at)}</p>}
    {row.checker_id && <p>Xử lý bởi Admin #{row.checker_id} · {row.checker_evidence || 'Chứng từ chưa có'} · {date(row.decided_at || row.decision_at)}</p>}
    {row.maker_reason && <p>Lý do lập hồ sơ · {labelW04(row.maker_reason,row.maker_reason)}</p>}
    {row.checker_reason && <p>Lý do xử lý · {labelW04(row.checker_reason,row.checker_reason)}</p>}
  </div>
}

function Decision({ row,owner,canWrite,canApprove,action,onReload,kind }) {
  const order = kind==='order'
  const external = kind==='funding' ? row.action==='RETURN' : kind==='capital' && row.purpose==='CAPITAL_RETURN'
  const [decision,setDecision] = useState('APPROVE')
  const [channel,setChannel] = useState('')
  const fundingCheck = kind==='funding'
  const canPostApproval = !fundingCheck || (canApprove && row.evidence_version && !row.verification_required)
  const effectiveDecision = explicitFinanceDecision(decision,canPostApproval)
  const approve = effectiveDecision==='APPROVE'
  const surplus = row.source_kind==='COD_SURPLUS'
  const maker = fundingCheck ? row.verifier_id ?? row.maker_id : row.maker_id
  if (!canCheck({...row,maker_id:maker},owner,canWrite) || (order && row.destination!=='WALLET')) return null
  const path = kind==='funding' ? w03+'/funding-reviews' : kind==='capital' ? w03+'/seller-capital-cases'
    : order ? w03+'/order-refunds' : base+'/refunds'
  return <form className="w04Form" onSubmit={event=>{
    event.preventDefault()
    if (!effectiveDecision) return
    const fields = fieldsOf(event)
    const amount = approve ? integerVnd(fields.amount) : null
    if (approve && amount==null) return
    const body = order
      ? { status:approve?'APPLIED':'REJECTED',reason:approve?'EVIDENCE_VERIFIED':'EVIDENCE_REJECTED',
        evidence_ref:fields.evidence,verified_amount:amount }
      : { decision:effectiveDecision,reason:fields.reason,evidence:fields.evidence,amount_vnd:amount,movement_ref:fields.movement || null }
    if (fundingCheck) body.evidence_version=row.evidence_version ?? null
    if (surplus && approve) body.external_channel=channel || null
    action.run(path+'/'+encodeURIComponent(row.id)+'/decision',body,'w04-decision-'+row.id,onReload)
  }}>
    <label>Kết quả kiểm chứng<select required value={effectiveDecision} onChange={event=>setDecision(event.target.value)}>
      {!canPostApproval && <option value="" disabled>Chọn kết quả kiểm chứng</option>}
      {canPostApproval && <option value="APPROVE">{external?'Xác nhận đã hoàn ngoài ví':'Duyệt và ghi nhận'}</option>}<option value="REJECT">Từ chối</option>
    </select></label>
    {approve && <label>Số tiền đã kiểm chứng (VND)<input name="amount" required inputMode="numeric" pattern="[0-9]+"
      aria-describedby={'amount-'+row.id}/></label>}
    {approve && surplus && <label>Kênh hoàn khoản thu thừa<select value={channel} onChange={event=>setChannel(event.target.value)}>
      <option value="">Về ví theo đồng ý của người nhận</option><option value="CASH">Đã trả tiền mặt</option>
      <option value="BANK">Đã trả qua ngân hàng</option></select></label>}
    {approve && (external || (surplus && channel)) && <label>Mã giao dịch đã hoàn<input name="movement" required pattern="[A-Za-z0-9._:\-]{8,100}"/></label>}
    {order ? <label>Mã chứng từ<input name="evidence" pattern="[A-Za-z0-9._:\-]{8,100}" required/></label> : <EvidenceFields/>}
    <button className="primary" disabled={action.busy || !effectiveDecision}>Xác nhận kết quả</button>
  </form>
}

function VerifyFunding({ row,action,onReload }) {
  return <details><summary>Tái xác minh khoản thu</summary><form className="w04Form" onSubmit={event=>{
    event.preventDefault()
    const fields=fieldsOf(event)
    const amount=integerVnd(fields.amount)
    if (!amount) return
    const beneficiary=row.review_beneficiary_id==null?null:integerVnd(fields.beneficiary)
    if (row.review_beneficiary_id!=null && !beneficiary) return
    action.run(w03+'/funding-reviews/'+encodeURIComponent(row.id)+'/verifications',{
      amount_vnd:amount,beneficiary_id:beneficiary,expected_version:row.evidence_version ?? null,
      reason:fields.reason,evidence:fields.evidence,
    },'w084-verify-'+row.id+'-'+(row.evidence_version??0),onReload)
  }}>
    <p>Đối chiếu chứng từ, nguồn tiền, người nhận và trạng thái giao dịch trước khi ghi mã xác minh mới.</p>
    {row.review_beneficiary_id==null ? <p>Đối chiếu đích trả về nguồn ban đầu.</p> :
      <label>Mã chủ ví đã kiểm tra<input name="beneficiary" required inputMode="numeric" pattern="[0-9]+"/></label>}
    <label>Số tiền đã đối chiếu (VND)<input name="amount" required inputMode="numeric" pattern="[0-9]+"/></label>
    <EvidenceFields/><button className="secondary" disabled={action.busy}>Lưu xác minh và chờ duyệt</button>
  </form></details>
}

function OpenFunding({ row,action,onReload,closure }) {
  const overpayment=closure && row.order_id && !row.funding_id
  const [destination,setDestination]=useState('RELEASE')
  return <form className="w04Form" onSubmit={event=>{
    event.preventDefault()
    const fields = fieldsOf(event)
    const body = { ...fields,transaction_id:row.transaction_id }
    if (overpayment) body.beneficiary_id=destination==='RELEASE'?integerVnd(fields.beneficiary_id):null
    action.run(overpayment?'/admin/finance/w041/order-overpayments':w03+'/funding-reviews',body,'w04-funding-'+row.transaction_id,onReload)
  }}>
    <label>Hướng xử lý<select name="action" value={destination} onChange={event=>setDestination(event.target.value)}>
      <option value="RELEASE">Giải phóng vào ví đúng chủ</option>
      <option value="RETURN">Xác minh hoàn về nguồn ban đầu</option></select></label>
    {overpayment ? <>
      {destination==='RELEASE' && <label>Mã chủ ví đã xác minh<input name="beneficiary_id" required inputMode="numeric" pattern="[0-9]+"/></label>}
      <label>Chứng từ người trả<input name="payer_proof" minLength={8} maxLength={100} required/></label>
      <label>Chứng từ quyền nhận<input name="entitlement_proof" minLength={8} maxLength={100} required/></label>
    </> : <EvidenceFields/>}<button className="secondary" disabled={action.busy}>Lập hồ sơ đối soát</button>
  </form>
}

function OpenCase({ type,action,onReload,closure,sources }) {
  const capital = type==='capital'
  return <details><summary>{capital?'Lập hồ sơ sử dụng hoặc hoàn trả vốn nhà bán':'Lập hồ sơ hoàn vào ví nhà bán hoặc tài xế'}</summary>
    <form className="w04Form" onSubmit={event=>{
      event.preventDefault()
      const { amount,...fields } = fieldsOf(event)
      const amount_vnd = integerVnd(amount)
      if (!amount_vnd) return
      const body = capital ? { ...fields,seller_id:Number(fields.seller_id),amount_vnd } : { ...fields,amount_vnd }
      action.run(capital?w03+'/seller-capital-cases':base+'/refunds',body,'w04-open-'+type,onReload)
    }}>
      {capital ? <>
        <label>Mã nhà bán<input name="seller_id" pattern="[0-9]+" inputMode="numeric" required/></label>
        <label>Mục đích<select name="purpose">
          {['COMMISSION','REFUND_DEBT','COD_RECOVERY','PROMOTION_RESERVE','CAPITAL_RETURN'].map(key=>
            <option key={key} value={key}>{labelW04(key)}</option>)}
        </select></label>
        <label>Mã kiện, chuyến, voucher hoặc khoản nạp gốc<input name="target" required maxLength={100}/></label>
      </> : <>
        <label>Nguồn đã kiểm chứng<select name="source_kind">
          <option value="SELLER_CAPITAL_DEBIT">Hồ sơ đã trừ vốn nhà bán</option>
          {closure && <option value="SELLER_COMMISSION_REVENUE">Hoa hồng đã trừ khi quyết toán</option>}
          <option value="DRIVER_COD_ADVANCE">Khoản ứng COD đã duyệt</option>
          {sources && <><option value="DRIVER_FEE">Phí tài xế đã khấu trừ</option><option value="COD_SURPLUS">COD thu thừa đã đối soát</option></>}
        </select></label>
        <label>Mã hồ sơ vốn, kiện quyết toán hoặc chuyến giao<input name="source_id" required maxLength={36}/></label>
      </>}
      <label>Số tiền (VND)<input name="amount" inputMode="numeric" pattern="[0-9]+" required/></label>
      <EvidenceFields/><button className="primary" disabled={action.busy}>Tạo hồ sơ chờ người khác duyệt</button>
    </form>
  </details>
}

const unverifiedPath='/admin/finance/w041/provenance-reviews'
const unverifiedKinds={DRIVER_FEE:'Phí tài xế',PARTIAL_PROMOTION:'Khuyến mãi đã dùng một phần',
  COD_OVERPAYMENT:'COD báo thu thừa', OTHER_SELLER_CHARGE:'Khấu trừ khác của nhà bán'}

function UnverifiedReport({ action,onReload }) {
  return <details><summary>Lập hồ sơ chờ chứng từ gốc</summary><form className="w04Form" onSubmit={event=>{
    event.preventDefault()
    action.run(unverifiedPath,fieldsOf(event),'w041-provenance',onReload)
  }}>
    <p>Hồ sơ này dùng để đối chiếu nguồn trước khi xác định nghĩa vụ và số tiền.</p>
    <label>Loại cần đối soát<select name="source_kind">{Object.entries(unverifiedKinds).map(([key,label])=>
      <option key={key} value={key}>{label}</option>)}</select></label>
    <label>Mã nguồn cần đối soát<input name="source_ref" minLength={8} maxLength={100} required/></label>
    <EvidenceFields/><button className="secondary" disabled={action.busy}>Ghi nhận cần đối soát</button>
  </form></details>
}

const tabs = { reviews:'Khoản thu cần đối soát', refunds:'Hoàn tiền', capital:'Vốn nhà bán', policies:'Lịch sử chính sách' }
function AdminFinance({ owner,capabilities,refreshControls }) {
  const [tab,setTab] = useState('reviews')
  const [offset,setOffset] = useState(0)
  const [revision,setRevision] = useState(0)
  const overview = useRead(base+'/overview',owner,revision)
  const queue = useRead(tab==='provenance'?unverifiedPath:base+'/'+tab+'?offset='+offset,owner,revision)
  const action = useAction(owner)
  const reload = () => {
    refreshControls()
    setRevision(value=>value+1)
  }
  const { data } = overview
  const allowed = { provenance:capabilities.reconciliation_enabled, reviews:capabilities.reconciliation_enabled, refunds:capabilities.refund_enabled, capital:capabilities.capital_enabled }
  const canWrite = allowed[tab] && !capabilities.read_only && !queue.loading && !queue.error
  return <section className="w04Finance" id="wallet-reconciliation-w04" aria-label="Đối soát ví">
    <h3>Đối soát ví và nghĩa vụ tài chính</h3>
    <ReadState state={overview}/>
    {data && <>
      <Metrics records={data} labels={{ known_net_vnd:'Nghĩa vụ đã xác định',gap_vnd:'Chênh lệch tiền bảo đảm',
        journal_debit_vnd:'Tổng ghi nợ',journal_credit_vnd:'Tổng ghi có' }}/>
      {data.review_expired>0 && <p role="status">Hồ sơ hết hạn: {data.review_expired}</p>}
      {data.review_unverified>0 && <p role="status">Hồ sơ thiếu xác minh: {data.review_unverified}</p>}
      {data.problems?.length>0 && <ul role="status">{data.problems.map(key=><li key={key}>{labelW04(key,'Có số liệu cần đối soát')}</li>)}</ul>}
      <details><summary>Nơi giữ tiền và chi tiết nghĩa vụ</summary>
        {data.custody ? <Metrics records={data.custody} labels={{bank_vnd:'Ngân hàng',provider_vnd:'Nhà cung cấp',
          transit_vnd:'Tiền đang chuyển',driver_cash_vnd:'Tiền mặt tài xế giữ'}}/> : <p>Chưa có chứng từ giữ tiền còn hiệu lực.</p>}
        <Metrics records={data.liabilities} labels={liabilityLabels}/>
      </details>
    </>}
    <div className="w04Actions" aria-label="Nhóm đối soát">
      {Object.entries(capabilities.financial_closure?{...tabs,provenance:'Thiếu chứng từ gốc'}:tabs).map(([key,title])=><button className="secondary" key={key} type="button" aria-pressed={tab===key}
        onClick={()=>{setOffset(0);setTab(key)}}>{title}</button>)}
      <button type="button" className="secondary" onClick={reload}>Cập nhật đối soát</button>
    </div>
    <ReadState state={queue}/><ActionFeedback action={action}/>
    {tab==='provenance' && canWrite && <UnverifiedReport action={action} onReload={reload}/>}
    {tab==='refunds' && canWrite && <OpenCase type="refund" action={action} onReload={reload} closure={capabilities.financial_closure} sources={capabilities.financial_sources}/>}
    {tab==='capital' && canWrite && <OpenCase type="capital" action={action} onReload={reload}/>}
    {queue.data && <>
      {queue.data.items.length===0 && <p>Chưa có hồ sơ trong nhóm này.</p>}
      <ul className="w04Records">{queue.data.items.map(row=>{
        const key = row.transaction_id || row.id
        if (tab==='provenance') return <li key={key}>
          <b>{unverifiedKinds[row.source_kind]} · {statusW04(row.status)}</b>
          <p>Nguồn {row.source_ref} · Chứng từ {row.evidence}</p>
          <p>Admin #{row.maker_id} · {date(row.created_at)} · {row.reason}</p>
        </li>
        if (tab==='policies') return <li key={key}><b>{labelW04(row.source)} · {labelW04(row.operation)} · {labelW04(row.role)}</b>
          <p>Phiên bản {row.id}</p>
          <p>{date(row.effective_at)} – {date(row.expires_at)}</p>
          <p>Người lập #{row.maker_id} · Người duyệt #{row.checker_id} · Chứng từ {row.approval_reference}</p>
          <Metrics records={row} labels={fundingLimits}/>
        </li>
        const kind = tab==='reviews' ? 'funding' : tab==='capital' ? 'capital' : row.source_kind==='CUSTOMER_ORDER' ? 'order' : 'refund'
        return <li key={key}><details>
          <summary id={'amount-'+(row.id ?? key)}>{moneyW04(row.amount_vnd)} · {statusW04(row.status)}{' · '}
            {labelW04(row.role || row.policy_owner_role || row.purpose || row.source_kind,'Khoản thu cần kiểm tra')}</summary>
          <p>Hồ sơ {key}{row.parcel_id && ' · Kiện #'+row.parcel_id}{row.beneficiary_id && ' · Tài khoản #'+row.beneficiary_id}</p>
          {row.destination && <p>Hoàn về {labelW04(row.destination)}</p>}
          {row.custody==='PLATFORM' && <p>Phải thu {moneyW04(row.due_vnd)} · Đã thu {moneyW04(row.received_vnd)} · Nền tảng đã nhận {moneyW04(row.handed_over_vnd)}</p>}
          {row.original_fee_vnd!=null && <p>Phí đã khấu trừ {moneyW04(row.original_fee_vnd)}</p>}
          {row.source_id && <p>Tham chiếu nguồn {labelW04(row.source_id,row.source_id)}</p>}
          {row.action && <p>{labelW04(row.action)}</p>}
          {tab==='reviews' && <>
            <p>{labelW04(row.reason,'Chưa phân loại lý do đối soát')} · {date(row.created_at)}</p>
            {row.order_id && <p>Đơn #{row.order_id}</p>}{row.funding_id && <p>Khoản nạp {row.funding_id}</p>}
            {row.payer_proof && <p>Người trả · {row.payer_proof} · Quyền nhận · {row.entitlement_proof}</p>}
            {row.beneficiary_id && <p>Chủ ví #{row.beneficiary_id} · {row.accepted_at?'Đã đồng ý nhận về ví':'Chờ đồng ý nhận về ví'}</p>}
            <p>Chính sách khi tạo giao dịch · {row.policy_rule_ids?.join(', ') || 'Chưa xác định'}</p>
            {row.status==='PENDING' && <>
              {row.verification_required && <p role="status">Cần xác minh lại trước khi duyệt.</p>}
              {row.evidence_version && <p>Xác minh lần {row.evidence_version} · Admin #{row.verifier_id} · Hạn {date(row.expires_at)}</p>}
              {!(row.action==='RETURN'?capabilities.review_return_enabled:capabilities.review_release_enabled)
                && <p role="status">Phê duyệt giao dịch tài chính đang khóa.</p>}
              {canWrite && <VerifyFunding row={row} action={action} onReload={reload}/>}
            </>}
            {canWrite && ['UNASSIGNED','REJECTED'].includes(row.status) && <OpenFunding row={row} action={action} onReload={reload} closure={capabilities.financial_closure}/>}
          </>}
          <Audit row={row}/>
          {(row.verifier_id ?? row.maker_id)===owner && row.status==='PENDING' && <p>Cần Financial Admin khác xác nhận.</p>}
          {kind==='order' && row.destination==='ORIGINAL' && <p>Đối chiếu chứng từ hoàn ngoài ví trong hồ sơ hoàn đơn hiện có.</p>}
          <Decision key={key} row={row} owner={owner} kind={kind} canWrite={canWrite}
            canApprove={row.action==='RETURN'?capabilities.review_return_enabled:capabilities.review_release_enabled}
            action={action} onReload={reload}/>
        </details></li>
      })}</ul>
      <Pager offset={offset} next={queue.data.next_offset} onPage={setOffset}/>
    </>}
  </section>
}

export default function FinanceW04({ role,orderId }) {
  const { user } = useStore()
  const owner = user?.role===role ? user.id : null
  const controls = useRead(FINANCE_W04_TEST && owner ? '/finance/w04/capabilities' : null,owner)
  if (!FINANCE_W04_TEST || !owner) return null
  if (!controls.data) return <ReadState state={controls}/>
  const stale = controls.loading || !!controls.error
  const capabilities = { ...controls.data,read_only:controls.data.read_only || stale,
    refund_enabled:controls.data.refund_enabled && !stale }
  if (role==='ADMIN' && !capabilities.financial_admin) return null
  return <div key={owner} className="w04Root">
    {controls.data.read_only && <p role="status">Chế độ trình diễn · Chỉ xem thông tin tài chính.</p>}
    {controls.error && <ReadState state={controls}/>}
    {role==='ADMIN' ? <AdminFinance owner={owner} capabilities={capabilities} refreshControls={controls.reload}/>
      : orderId ? <OrderRefunds key={orderId} owner={owner} orderId={orderId} capabilities={capabilities}/>
      : <WalletRead owner={owner} role={role} capabilities={capabilities}/>}
  </div>
}
