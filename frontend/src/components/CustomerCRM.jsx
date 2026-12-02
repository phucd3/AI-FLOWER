import { useEffect, useState } from 'react'
import { api, COMMERCIAL_LIVE } from '../services/api'
import { useStore } from '../context/StoreContext'
import { financeIntentSlot, submitFinanceIntent } from '../services/financeIntent'
import './customer-crm.css'

const textList = value => value.split(',').map(item => item.trim()).filter(Boolean).slice(0, 30)

export default function CustomerCRM() {
  const { user } = useStore()
  const [profile, setProfile] = useState(null)
  const [consents, setConsents] = useState({})
  const [ticketPage, setTicketPage] = useState({ tickets: [] })
  const [ticketOffset, setTicketOffset] = useState(0)
  const [ticketRevision, setTicketRevision] = useState(0)
  const [ticketLoading, setTicketLoading] = useState(true)
  const [ticketError, setTicketError] = useState('')
  const tickets = ticketPage.tickets
  const [loyalty, setLoyalty] = useState(null)
  const [flowers, setFlowers] = useState(''); const [colors, setColors] = useState('')
  const [minimum, setMinimum] = useState(''); const [maximum, setMaximum] = useState('')
  const [subject, setSubject] = useState(''); const [description, setDescription] = useState('')
  const [message, setMessage] = useState(''); const [error, setError] = useState(''); const [busy, setBusy] = useState(false)
  const refresh = async () => {
    const [p, c, l] = await Promise.all([api.customerCRMProfile(), api.customerCRMConsents(), api.customerCRMLoyalty()])
    setProfile(p); setFlowers((p.preferred_flowers || []).join(', ')); setColors((p.preferred_colors || []).join(', '))
    setMinimum(p.budget_min_vnd || ''); setMaximum(p.budget_max_vnd || '')
    setConsents(Object.fromEntries((c.current || []).map(row => [row.channel, row.decision === 'GRANTED'])))
    setLoyalty(l)
  }
  useEffect(() => { if (COMMERCIAL_LIVE) refresh().catch(() => setError('Không tải được hồ sơ chăm sóc khách hàng.')) }, [])
  useEffect(() => {
    if (!COMMERCIAL_LIVE) return
    let current = true
    setTicketLoading(true)
    setTicketError('')
    api.customerCRMTickets(ticketOffset).then(result => {
      if (current) setTicketPage(result)
    }).catch(() => {
      if (current) setTicketError('Chưa tải được lịch sử yêu cầu.')
    }).finally(() => { if (current) setTicketLoading(false) })
    return () => { current = false }
  }, [ticketOffset, ticketRevision])
  const save = async event => {
    event.preventDefault(); setBusy(true); setError(''); setMessage('')
    try {
      const result = await api.updateCustomerCRMProfile({ preferred_flowers:textList(flowers), preferred_colors:textList(colors),
        budget_min_vnd:minimum || null, budget_max_vnd:maximum || null, special_occasions:profile?.special_occasions || [] })
      setProfile(result); setMessage('Đã lưu sở thích và ngân sách.')
    } catch (e) { setError(e.message || 'Không lưu được hồ sơ.') } finally { setBusy(false) }
  }
  const consent = async (channel, enabled) => {
    const previous = Boolean(consents[channel])
    setError(''); setMessage(''); setConsents(old=>({...old,[channel]:enabled}))
    try { await api.setCustomerCRMConsent({ channel, decision:enabled?'GRANTED':'REVOKED' }, crypto.randomUUID()); setMessage('Đã cập nhật lựa chọn nhận tin.') }
    catch (e) { setConsents(old=>({...old,[channel]:previous})); setError(e.message || 'Không cập nhật được lựa chọn nhận tin.') }
  }
  const createTicket = async event => {
    event.preventDefault(); setBusy(true); setError(''); setMessage('')
    try {
      const body = { category: 'GENERAL', subject: subject.trim(), description: description.trim() }
      if (body.subject.length < 3 || body.description.length < 5) {
        throw new Error('Tiêu đề cần ít nhất 3 ký tự, nội dung cần ít nhất 5 ký tự.')
      }
      await submitFinanceIntent(financeIntentSlot(user.id, 'crm-ticket'), body, key => api.createCustomerCRMTicket(body, key))
      setSubject('')
      setDescription('')
      setMessage('Đã gửi yêu cầu hỗ trợ.')
      setTicketOffset(0)
      setTicketRevision(value => value + 1)
    }
    catch (e) { setError(e.message || 'Không gửi được yêu cầu.') } finally { setBusy(false) }
  }
  if (!COMMERCIAL_LIVE) return null
  return <section className="customerCrm" aria-label="Hồ sơ chăm sóc khách hàng">
    <header><span>HỒ SƠ KHÁCH HÀNG</span><h2>Sở thích, quyền riêng tư & hỗ trợ</h2><p>Chỉ dùng sở thích để cá nhân hóa trải nghiệm. Bạn có thể rút lại đồng ý nhận tin bất kỳ lúc nào.</p></header>
    {error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
    <form onSubmit={save}>
      <label>Loại hoa yêu thích<input value={flowers} onChange={e=>setFlowers(e.target.value)} placeholder="Hoa hồng, hoa ly" maxLength={1000}/><small>Phân tách bằng dấu phẩy.</small></label>
      <label>Màu sắc yêu thích<input value={colors} onChange={e=>setColors(e.target.value)} placeholder="Hồng nhạt, trắng" maxLength={1000}/></label>
      <div className="customerCrmBudget"><label>Ngân sách từ (VND)<input type="number" min="0" max="100000000" value={minimum} onChange={e=>setMinimum(e.target.value)}/></label><label>Đến (VND)<input type="number" min="0" max="100000000" value={maximum} onChange={e=>setMaximum(e.target.value)}/></label></div>
      <button type="submit" disabled={busy}>Lưu sở thích</button>
    </form>
    <h3>Đồng ý nhận thông tin tiếp thị</h3><div className="customerCrmConsents">{[['EMAIL','Email'],['SMS','Tin nhắn SMS'],['PUSH','Thông báo ứng dụng']].map(([key,label])=><label key={key}><input type="checkbox" checked={Boolean(consents[key])} disabled={busy} onChange={e=>consent(key,e.target.checked)}/>{label}</label>)}</div>
    <h3>Điểm thưởng</h3>
    {loyalty?.policy_status !== 'ACTIVE' && <p>Chương trình điểm thưởng chưa được kích hoạt.</p>}
    {loyalty && <>
      <p>Khả dụng <strong>{loyalty.balance_points}</strong> · Đang giữ <strong>{loyalty.held_points ?? 0}</strong></p>
      {loyalty.debt_points > 0 && <p>{loyalty.debt_points} điểm cần bù từ lần tích sau.</p>}
      {loyalty.entries?.length > 0 && <details><summary>Lịch sử điểm</summary><ul>
        {loyalty.entries.map(entry => <li key={entry.id}>
          {({ EARN:'Tích điểm', HOLD:'Giữ điểm', REDEEM:'Đổi điểm', RELEASE:'Giải phóng', EXPIRE:'Hết hạn', REVERSAL:'Đảo điểm', DEBT_OFFSET:'Bù điểm', RESTORE:'Hoàn điểm đã đổi', REINSTATE:'Khôi phục điểm tích', OFFSET_BACK:'Hoàn điểm đã bù', ADJUSTMENT:'Điều chỉnh' })[entry.type]}
          {' · '}{entry.quantity ?? Math.abs(entry.points_delta)} điểm
          {entry.expires_at && <> · Hạn {new Date(entry.expires_at).toLocaleDateString('vi-VN', {timeZone:'Asia/Ho_Chi_Minh'})}</>}
        </li>)}
      </ul></details>}
    </>}
    <p>Điểm không quy đổi thành tiền mặt.</p>
    <h3>Gửi yêu cầu hỗ trợ</h3><form onSubmit={createTicket}><label>Tiêu đề<input required minLength="3" maxLength="160" value={subject} onChange={e=>setSubject(e.target.value)}/></label><label>Nội dung<textarea required minLength="5" maxLength="5000" value={description} onChange={e=>setDescription(e.target.value)}/></label><button type="submit" disabled={busy}>Gửi yêu cầu</button></form>
    {ticketLoading && <p role="status">Đang tải yêu cầu hỗ trợ…</p>}
    {ticketError && <p role="alert">{ticketError} <button type="button" onClick={() => setTicketRevision(n => n + 1)}>Tải lại yêu cầu</button></p>}
    <div className="customerCrmTickets">{!ticketLoading && tickets.map(ticket=><article key={ticket.id}><strong>{ticket.subject}</strong><span>{ticket.status==='OPEN'?'Mới tiếp nhận':ticket.status==='IN_PROGRESS'?'Đang xử lý':ticket.status==='WAITING_CUSTOMER'?'Chờ bạn':ticket.status==='RESOLVED'?'Đã giải quyết':'Đã đóng'} · {new Date(ticket.created_at).toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'})}</span><p>{ticket.description}</p></article>)}</div>
    <div className="crmPager">
      <button type="button" disabled={ticketLoading || !ticketOffset} onClick={() => setTicketOffset(n => Math.max(0, n - 25))}>Yêu cầu trước</button>
      <button type="button" disabled={ticketLoading || !ticketPage.has_more} onClick={() => setTicketOffset(n => n + 25)}>Yêu cầu sau</button>
    </div>
  </section>
}
