import { useEffect, useRef, useState } from 'react'
import { Download, Search, Users, Repeat2, ShoppingBag, RotateCcw, MessageCircle, Star, X, ChevronLeft, ChevronRight } from 'lucide-react'
import { api } from '../services/api'
import { useStore } from '../context/StoreContext'
import { financeIntentSlot, submitFinanceIntent } from '../services/financeIntent'
import CRMPolicySettings from './CRMPolicySettings'
import VoucherFunding from './VoucherFunding'
import CRMCampaigns from './CRMCampaigns'
import '../crm-workspace.css'

const money = value => value == null ? 'Chưa xác định' : new Intl.NumberFormat('vi-VN', { style:'currency', currency:'VND', maximumFractionDigits:0 }).format(Number(value))
const stamp = value => value ? new Date(value).toLocaleString('vi-VN', { timeZone:'Asia/Ho_Chi_Minh' }) : 'Chưa có giao dịch'
const orderStatus = value => ({ DELIVERED:'Đã giao', FAILED:'Giao thất bại', CANCELLED:'Đã hủy', PREPARING:'Đang chuẩn bị', CONFIRMED:'Đã xác nhận' }[value] || value || 'Chưa rõ')
const paymentStatus = value => ({ PAID:'Đã thanh toán', PARTIALLY_REFUNDED:'Đã hoàn một phần', REFUNDED:'Đã hoàn đủ', PENDING:'Chờ thanh toán', FAILED:'Thanh toán thất bại' }[value] || value || 'Chưa rõ')
const segmentLabels = { NEW:'Mới', RETURNING:'Quay lại', LOYAL:'Thân thiết', VIP:'VIP', AT_RISK:'Nguy cơ rời bỏ',
  INACTIVE:'Không hoạt động', POTENTIAL:'Tiềm năng', UNCONFIGURED:'Chưa kích hoạt' }
const dateOffset = days => {
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Ho_Chi_Minh' }).format(new Date())
  return new Date(Date.parse(today) + days * 86400000).toISOString().slice(0, 10)
}

export default function CRMWorkspace({ role = 'ADMIN' }) {
  const isSeller = role === 'SELLER'
  const { user } = useStore()
  const [start, setStart] = useState(() => dateOffset(-89)); const [end, setEnd] = useState(() => dateOffset(1))
  const [search, setSearch] = useState(''); const [appliedSearch, setAppliedSearch] = useState('')
  const [segment,setSegment]=useState('ALL')
  const [offset, setOffset] = useState(0); const [snapshot, setSnapshot] = useState(null); const [profile, setProfile] = useState(null)
  const [ticketPage, setTicketPage] = useState({ tickets: [] })
  const tickets = ticketPage.tickets
  const [ticketOffset, setTicketOffset] = useState(0)
  const [ticketRevision, setTicketRevision] = useState(0)
  const [ticketError, setTicketError] = useState('')
  const [ticketLoading, setTicketLoading] = useState(true)
  const [ticketSaving, setTicketSaving] = useState(null)
  const [ticketDrafts, setTicketDrafts] = useState({})
  const profileSequence = useRef(0)
  const [revision, reload] = useState(0)
  const [busy, setBusy] = useState(false); const [error, setError] = useState(''); const limit = 25
  const filterKey = JSON.stringify([role, start, end, appliedSearch, segment, offset])
  const data = snapshot?.key === filterKey ? snapshot.data : null
  useEffect(() => {
    let current = true
    setBusy(true)
    setError('')
    const params = { start, end, search: appliedSearch, segment, offset, limit }
    const request = isSeller ? api.sellerCRMCustomers(params) : api.adminCRMCustomers(params)
    request.then(result => {
      if (current) setSnapshot({ key: filterKey, data: result })
    }).catch(() => {
      if (current) setError('Không tải được danh sách khách. Vui lòng thử lại.')
    }).finally(() => { if (current) setBusy(false) })
    return () => { current = false; profileSequence.current++ }
  }, [filterKey, revision])
  useEffect(() => {
    if (isSeller) return
    let current = true
    setTicketLoading(true)
    setTicketError('')
    api.adminCRMTickets(ticketOffset).then(result => {
      if (current) setTicketPage(result)
    }).catch(() => {
      if (current) setTicketError('Chưa tải được yêu cầu hỗ trợ. Vui lòng thử lại.')
    }).finally(() => { if (current) setTicketLoading(false) })
    return () => { current = false }
  }, [isSeller, ticketOffset, ticketRevision])

  const rows = data?.customers || []
  const summary = data?.summary || {}
  const measured = summary.measured_net_customers || 0
  const average = measured && (summary.measured_net_purchase_vnd ?? summary.net_purchase_vnd) != null
    ? Number(summary.measured_net_purchase_vnd ?? summary.net_purchase_vnd) / measured : null
  const exportCsv = async () => {
    try {
      const params = { start, end, search:appliedSearch, segment, offset, limit }
      const blob = isSeller ? await api.sellerCRMCustomersCSV(params) : await api.adminCRMCustomersCSV(params)
      const href = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = href; a.download = isSeller ? 'crm-shop.csv' : 'crm-khach-hang.csv'; a.click(); URL.revokeObjectURL(href)
    } catch { setError('Không xuất được CSV. Hãy thử lại.') }
  }
  const showProfile = async id => {
    const sequence = ++profileSequence.current
    try {
      const value = isSeller ? await api.sellerCRMCustomer(id) : await api.adminCRMCustomer(id)
      if (sequence === profileSequence.current) setProfile(value)
    } catch {
      if (sequence === profileSequence.current) setError('Không tải được hồ sơ trong phạm vi quyền hiện tại.')
    }
  }
  const handleTicket = async ticket => {
    const draft = ticketDrafts[ticket.id] || {}
    if (ticketSaving !== null) return
    if (!draft.message || draft.message.trim().length < 2) return setTicketError('Nhập ghi chú ít nhất 2 ký tự.')
    const body = { status: draft.status || 'IN_PROGRESS', message: draft.message.trim(), priority: draft.priority }
    setTicketSaving(ticket.id)
    setTicketError('')
    try {
      await submitFinanceIntent(financeIntentSlot(user.id, 'crm-review-' + ticket.id), body,
        key => api.adminCRMTicketAction(ticket.id, body, key))
      setTicketDrafts(old => ({ ...old, [ticket.id]: { ...old[ticket.id], message: '' } }))
      setTicketRevision(value => value + 1)
    } catch (err) {
      setTicketError(err.message || 'Không cập nhật được yêu cầu hỗ trợ.')
    } finally { setTicketSaving(null) }
  }
  return <section className="crmWorkspace" aria-label={isSeller ? 'CRM cửa hàng' : 'CRM khách hàng'}>
    <header className="crmHeader"><div><span className="eyebrow">CHĂM SÓC KHÁCH HÀNG</span><h2>{isSeller ? 'Khách hàng của shop' : 'Trung tâm khách hàng'}</h2><p>Giao dịch đã giao và thanh toán; kỳ theo ngày thanh toán, múi giờ Việt Nam.</p></div><button type="button" className="secondary" onClick={exportCsv} disabled={!data || busy}><Download size={16}/> Tải CSV trang này</button></header>
    <div className="crmFilters"><label>Từ ngày<input type="date" value={start} max={end} onChange={e => {setOffset(0);setStart(e.target.value)}}/></label><label>Đến ngày (chưa gồm)<input type="date" value={end} min={start} max={dateOffset(1)} onChange={e => {setOffset(0);setEnd(e.target.value)}}/></label><label>Phân nhóm khách<select value={segment} onChange={e=>{setOffset(0);setSegment(e.target.value)}}><option value="ALL">Tất cả</option><option value="NEW">Khách mới</option><option value="RETURNING">Quay lại</option><option value="LOYAL">Thân thiết</option><option value="VIP">VIP</option><option value="AT_RISK">Nguy cơ rời bỏ</option><option value="INACTIVE">Không hoạt động</option><option value="POTENTIAL">Tiềm năng</option></select></label><form onSubmit={e => {e.preventDefault();setOffset(0);setAppliedSearch(search.trim())}}><label htmlFor="crm-search">Tìm khách hàng</label><div><Search size={16}/><input id="crm-search" value={search} maxLength={100} placeholder="Tên hoặc mã khách" onChange={e => setSearch(e.target.value)}/><button type="submit">Tìm</button></div></form></div>
    {error && <p className="crmError" role="alert">{error} <button type="button" onClick={() => reload(n => n + 1)}>Tải lại khách hàng</button></p>}
    {!isSeller&&<CRMPolicySettings/>}
    {!isSeller&&<VoucherFunding/>}
    {!isSeller&&<CRMCampaigns/>}
    {!isSeller&&<section className="crmSegments crmTicketQueue"><h3>Trung tâm chăm sóc</h3>
      {ticketLoading && <p role="status">Đang tải yêu cầu hỗ trợ…</p>}
      {ticketError && <p role="alert">{ticketError} <button type="button" onClick={() => setTicketRevision(value => value + 1)}>Tải lại yêu cầu</button></p>}
      {!ticketLoading && tickets.map(ticket=><article key={ticket.id}><strong>{ticket.subject} · {ticket.priority==='URGENT'?'Khẩn cấp':ticket.priority==='HIGH'?'Cao':ticket.priority==='LOW'?'Thấp':'Bình thường'} {ticket.sla_status==='OVERDUE'?'· Quá SLA':''}</strong><span>{ticket.category} · Khách #{ticket.customer_id} · {ticket.order_id?`Đơn #${ticket.order_id}`:'Hỗ trợ chung'} · Hạn phản hồi {stamp(ticket.sla_due_at)}</span><p>{ticket.description}</p><div><select aria-label={`Mức ưu tiên yêu cầu ${ticket.id}`} value={ticketDrafts[ticket.id]?.priority||ticket.priority} onChange={e=>setTicketDrafts(old=>({...old,[ticket.id]:{...old[ticket.id],priority:e.target.value}}))}><option value="URGENT">Khẩn cấp</option><option value="HIGH">Cao</option><option value="NORMAL">Bình thường</option><option value="LOW">Thấp</option></select><select aria-label={`Trạng thái yêu cầu ${ticket.id}`} value={ticketDrafts[ticket.id]?.status||'IN_PROGRESS'} onChange={e=>setTicketDrafts(old=>({...old,[ticket.id]:{...old[ticket.id],status:e.target.value}}))}><option value="IN_PROGRESS">Đang xử lý</option><option value="WAITING_CUSTOMER">Chờ khách hàng</option><option value="RESOLVED">Đã giải quyết</option><option value="CLOSED">Đóng yêu cầu</option></select><input aria-label={`Ghi chú yêu cầu ${ticket.id}`} maxLength={5000} placeholder="Ghi chú gửi khách hàng" value={ticketDrafts[ticket.id]?.message||''} onChange={e=>setTicketDrafts(old=>({...old,[ticket.id]:{...old[ticket.id],message:e.target.value}}))}/><button type="button" onClick={()=>handleTicket(ticket)} disabled={ticketSaving !== null}>Cập nhật</button></div></article>)}{!ticketLoading && !ticketError && !tickets.length && <p>Không có yêu cầu đang chờ xử lý.</p>}
      <div className="crmPager"><button type="button" disabled={ticketLoading || !ticketOffset} onClick={() => setTicketOffset(n => Math.max(0, n - 25))}>Yêu cầu trước</button>
        <button type="button" disabled={ticketLoading || !ticketPage.has_more} onClick={() => setTicketOffset(n => n + 25)}>Yêu cầu sau</button></div>
    </section>}
    <div className="crmKpis"><article><Users/><span>Khách hàng trong kết quả</span><strong>{summary.customers ?? '—'}</strong></article><article><ShoppingBag/><span>Giao dịch hợp lệ</span><strong>{summary.qualifying_transactions ?? '—'}</strong></article><article><Repeat2/><span>Khách mua từ 2 lần trở lên</span><strong>{summary.repeat_customers ?? '—'}</strong></article><article><RotateCcw/><span>Đã hoàn cho khách</span><strong>{money(summary.customer_refunded_vnd)}</strong></article><article><Star/><span>Chi tiêu ròng bình quân/khách có số liệu</span><strong>{money(average)}</strong></article></div>
    <section className="crmSegments"><h3>Tần suất mua trong kỳ</h3><div>{[['Chưa từng có giao dịch hợp lệ',summary.never_purchased_customers],['Không mua trong kỳ',summary.no_purchase_in_period_customers],['Mua lần đầu trong kỳ',summary.first_purchase_customers],['Mua lại trong kỳ',summary.returning_buyers_in_period],['Nguy cơ rời bỏ',summary.segment_counts?.AT_RISK],['Không hoạt động',summary.segment_counts?.INACTIVE]].map(([label,value])=><div key={label}><span>{label}</span><strong>{value ?? "—"}</strong></div>)}</div><small>{data?.rfm_evaluated_at && `Đánh giá lúc ${stamp(data.rfm_evaluated_at)}. `}KPI tính trên toàn bộ kết quả lọc. Phân nhóm hiện tại {data?.segmentation_status==='ACTIVE'?`đang dùng phiên bản v${data.segmentation_version}`:'chưa kích hoạt; bản nháp không áp dụng'}.</small></section>
    {summary.unknown_refund_allocations > 0 && <p role="status">Thiếu phân bổ hoàn tiền của {summary.unknown_refund_allocations} khách. Bình quân chỉ gồm khách đủ dữ liệu.</p>}
    {data && <p>CSV xuất lại cùng bộ lọc tại thời điểm tải xuống. Kỳ báo cáo dùng trạng thái hiện tại.</p>}
    <div className="crmTableWrap" role="region" aria-label="Danh sách khách hàng" tabIndex={0}><table><thead><tr><th>Khách hàng</th><th>Đơn hợp lệ</th><th>Lần mua gần nhất</th><th>Trước hoàn</th><th>Hoàn cho khách</th><th>Phần Seller chịu</th><th>Sau hoàn</th><th>Trạng thái RFM</th></tr></thead><tbody>{rows.map(row=><tr key={row.customer_id} onClick={()=>showProfile(row.customer_id)} tabIndex={0} onKeyDown={e=>e.key==='Enter'&&showProfile(row.customer_id)}><td><button className="crmCustomerLink" type="button" onClick={e=>{e.stopPropagation();showProfile(row.customer_id)}}>{row.customer_name || `Khách #${row.customer_id}`}</button><small>Mã #{row.customer_id}</small></td><td>{row.transaction_count}</td><td>{stamp(row.last_purchase_at)}</td><td>{money(row.gross_purchase_vnd)}</td><td>{money(row.customer_refunded_vnd)}</td><td>{money(row.seller_refund_share_vnd)}</td><td>{money(row.net_purchase_vnd)}</td><td>{row.rfm_status==='MEASURED'?'Đủ dữ liệu':row.rfm_status==='NO_QUALIFYING_TRANSACTIONS'?'Chưa phát sinh':'Thiếu dữ liệu hoàn'}</td></tr>)}{data&&!rows.length&&!busy&&<tr><td colSpan="8">Không có khách hàng khớp bộ lọc.</td></tr>}</tbody></table></div>
    <footer className="crmPager"><span>{busy?'Đang tải…':`Hiển thị ${rows.length?offset+1:0}–${offset+rows.length} / ${data?.total||0}`}</span><div><button type="button" disabled={!offset||busy} onClick={()=>setOffset(Math.max(0,offset-limit))}><ChevronLeft/> Trước</button><button type="button" disabled={busy||offset+limit>=(data?.total||0)} onClick={()=>setOffset(offset+limit)}>Sau <ChevronRight/></button></div></footer>
    {profile&&<div className="crmModalBackdrop" role="presentation" onClick={()=>setProfile(null)}><section className="crmProfile" role="dialog" aria-modal="true" aria-label="Hồ sơ khách hàng" onClick={e=>e.stopPropagation()}><header><div><span className="eyebrow">HỒ SƠ 360°</span><h2>{profile.customer_name}</h2><small>Mã khách #{profile.customer_id}</small>
      {profile.rfm && <small> · {segmentLabels[profile.rfm.segment]}{profile.rfm.version && ` · v${profile.rfm.version}`} · {stamp(profile.rfm.evaluated_at)}</small>}</div><button type="button" aria-label="Đóng hồ sơ" onClick={()=>setProfile(null)}><X/></button></header>
      {!isSeller && profile.loyalty && <section aria-label="Điểm thưởng khách hàng">
        <h3>Điểm thưởng</h3>
        <p>Khả dụng {profile.loyalty.balance_points} · Đang giữ {profile.loyalty.held_points} · Cần bù {profile.loyalty.debt_points}</p>
      </section>}
      <h3>Lịch sử đơn hàng</h3><div className="crmHistory">{profile.order_history?.map(order=><article key={order.order_id}><strong>{order.order_code}</strong><span>{orderStatus(order.order_status)} · {paymentStatus(order.payment_status)}</span><span>{stamp(order.paid_at)}</span><span>Tiền khách hoàn: {money(order.customer_refunded_vnd)}</span><span>Phần Seller chịu: {money(order.seller_refund_share_vnd)}</span><b>{money(order.net_purchase_vnd)}</b></article>)}{!profile.order_history?.length&&<p>Chưa có đơn hàng trong phạm vi.</p>}</div>
      <h3>Đánh giá đã gửi</h3><div className="crmHistory">{profile.reviews?.map(review=><article key={review.id}><strong>{review.product_name} · {review.rating}/5 ★</strong><span>{review.shop_name} · {stamp(review.created_at)}</span><p>{review.comment||'Không có nội dung'}</p></article>)}{!profile.reviews?.length&&<p>Chưa có đánh giá.</p>}</div>
      <h3>Tương tác tại shop</h3><div className="crmHistory">{profile.conversations?.map(conversation=><article key={conversation.id}><strong><MessageCircle size={15}/> {conversation.shop_name}</strong><span>{conversation.message_count} tin · {stamp(conversation.last_message_at)}</span></article>)}{!profile.conversations?.length&&<p>Chưa có hội thoại.</p>}</div><h3>Yêu cầu hỗ trợ</h3><div className="crmHistory">{profile.tickets?.map(ticket=><article key={ticket.id}><strong>{ticket.subject} · {ticket.status==='OPEN'?'Mới tiếp nhận':ticket.status==='IN_PROGRESS'?'Đang xử lý':ticket.status==='WAITING_CUSTOMER'?'Chờ khách hàng':ticket.status==='RESOLVED'?'Đã giải quyết':'Đã đóng'}</strong><span>{ticket.category} · {ticket.order_id?`Đơn #${ticket.order_id}`:'Hỗ trợ chung'} · {stamp(ticket.created_at)}</span><p>{ticket.description}</p>{ticket.history?.map((event,index)=><small key={`${ticket.id}-${index}`}>{event.message} · {stamp(event.created_at)}</small>)}</article>)}{!profile.tickets?.length&&<p>Chưa có yêu cầu hỗ trợ.</p>}</div>
    </section></div>}
  </section>
}
