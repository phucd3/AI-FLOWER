import { useEffect, useRef, useState } from 'react'
import { api } from '../services/api'
import { useStore } from '../context/StoreContext'
import './admin-operations.css'

const LABELS = {LOCK:'Khóa tài khoản', UNLOCK:'Mở lại tài khoản', DISABLE:'Vô hiệu hóa', UPDATE_PROFILE:'Lưu họ tên'}
export default function AdminAccounts({selectedAccountId=null}) {
  const { storefrontMode, storefrontModeStatus } = useStore()
  const canWrite = storefrontModeStatus === 'ready' && !storefrontMode?.demo_read_only &&
    (!storefrontMode?.operations || storefrontMode.operations.operational_guard === false)
  const [query, setQuery] = useState(''), [role, setRole] = useState(''), [status, setStatus] = useState('')
  const [page, setPage] = useState(1), [result, setResult] = useState(null), [selected, setSelected] = useState(null)
  const [loading, setLoading] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState('')
  const [reason, setReason] = useState(''), [fullName, setFullName] = useState('')
  const [notice, setNotice] = useState({title:'',body:''}), [success, setSuccess] = useState('')
  const [audience,setAudience]=useState({role:'CUSTOMER',ids:''})
  const attempt = useRef(null), generation = useRef(0), detailGeneration = useRef(0)
  const load = async () => {
    const id = ++generation.current
    setLoading(true);setError('')
    try {const value = await api.adminAccounts({q:query,role,status,page,page_size:20});if (id === generation.current) setResult(value)}
    catch (e) {if (id === generation.current) setError(e.message || 'Không tải được tài khoản.')}
    finally {if (id === generation.current) setLoading(false)}
  }
  useEffect(() => {load();return () => {++generation.current}}, [query,role,status,page])
  const open = async row => {
    const id=++detailGeneration.current
    setSelected(null);setError('');setSuccess('');setReason('');attempt.current=null
    try {const detail = await api.adminAccount(row.id);if(id===detailGeneration.current){setSelected(detail);setFullName(detail.full_name)}}
    catch (e) {if(id===detailGeneration.current)setError(e.message || 'Không tải được hồ sơ.')}
  }
  useEffect(()=>{if(selectedAccountId)open({id:selectedAccountId});return()=>{++detailGeneration.current}},[selectedAccountId])
  const keyFor = payload => {
    const value=JSON.stringify(payload)
    if (!attempt.current || attempt.current.value !== value) attempt.current={value,key:crypto.randomUUID()}
    return attempt.current.key
  }
  const act = async action => {
    if (!canWrite || busy || !selected || reason.trim().length<5) return
    const body={action,reason:reason.trim(),expected_revision:selected.revision,
      ...(action==='UPDATE_PROFILE'?{full_name:fullName}:{})}
    setBusy(true);setError('');setSuccess('')
    try {
      await api.adminAccountAction(selected.id,{...body,idempotency_key:keyFor(body)})
      attempt.current=null
      await open(selected)
      setSuccess('Đã ghi nhận thao tác và nhật ký.')
      await load()
    }
    catch(e) {setError(e.message || 'Chưa xác nhận thao tác. Giữ nguyên nội dung để thử lại cùng khóa yêu cầu.')}
    finally {setBusy(false)}
  }
  const notify = async () => {
    if (!canWrite || busy || !selected || reason.trim().length<5) return
    const body={recipient_ids:[selected.id],title:notice.title,body:notice.body,reason:reason.trim()}
    setBusy(true);setError('')
    try {await api.adminNotify({...body,idempotency_key:keyFor(body)});attempt.current=null;setSuccess('Đã gửi thông báo trong ứng dụng; không gửi email hoặc SMS.')}
    catch(e) {setError(e.message || 'Chưa gửi được thông báo.')}
    finally {setBusy(false)}
  }
  const notifyGroup = async () => {
    if(!canWrite||busy||reason.trim().length<5)return
    const ids=audience.ids.trim()?audience.ids.split(',').map(x=>Number(x.trim())):null
    if(ids&&(!ids.every(x=>Number.isSafeInteger(x)&&x>0)||new Set(ids).size!==ids.length||ids.length>100)){
      setError('Nhập tối đa 100 ID khác nhau, phân cách bằng dấu phẩy.');return
    }
    const body={...(ids?{recipient_ids:ids}:{role:audience.role}),title:notice.title,body:notice.body,reason:reason.trim()}
    setBusy(true);setError('')
    try{const result=await api.adminNotify({...body,idempotency_key:keyFor(body)});attempt.current=null;setSuccess(`Đã gửi thông báo trong ứng dụng cho ${result.count} tài khoản.`)}
    catch(e){setError(e.message||'Chưa gửi được thông báo.')}
    finally{setBusy(false)}
  }
  return <section className="admin-card accountWorkspace" aria-label="Quản trị tài khoản">
    <h3>Quản trị tài khoản</h3>
    <div className="accountFilters">
      <label>Tìm họ tên hoặc email<input value={query} maxLength={120} onChange={e=>{setQuery(e.target.value);setPage(1)}}/></label>
      <label>Vai trò<select value={role} onChange={e=>{setRole(e.target.value);setPage(1)}}><option value="">Tất cả</option>{['CUSTOMER','SELLER','DRIVER'].map(r=><option key={r}>{r}</option>)}</select></label>
      <label>Trạng thái<select value={status} onChange={e=>{setStatus(e.target.value);setPage(1)}}><option value="">Tất cả</option>{['ACTIVE','LOCKED','DISABLED','PENDING_REVIEW'].map(s=><option key={s}>{s}</option>)}</select></label>
      <button type="button" className="secondary" onClick={load} disabled={loading}>Tải lại</button>
    </div>
    {loading&&<p role="status">Đang tải tài khoản…</p>}{error&&<p role="alert" className="formError">{error}</p>}{success&&<p role="status">{success}</p>}
    <div className="accountRows">{result?.items?.map(row=><article key={row.id}><div><b>{row.full_name}</b><small>{row.role} · {row.status}</small></div><button type="button" className="secondary" disabled={busy} onClick={()=>open(row)}>Xem hồ sơ #{row.id}</button></article>)}</div>
    {result&&!loading&&!result.items.length&&<p role="status">Không có tài khoản phù hợp.</p>}
    <nav aria-label="Trang tài khoản"><button type="button" className="secondary" disabled={page===1||loading} onClick={()=>setPage(p=>p-1)}>Trang trước</button><span>Trang {page} · {result?.total??'—'} tài khoản</span><button type="button" className="secondary" disabled={loading||!result||page*result.page_size>=result.total} onClick={()=>setPage(p=>p+1)}>Trang sau</button></nav>
    <details className="accountDetail"><summary>Thông báo cho nhóm tài khoản</summary><p>Chỉ gửi trong ứng dụng. Nhóm trên 100 tài khoản phải chia nhỏ; hệ thống ghi danh sách người nhận và chống gửi trùng.</p>
      <fieldset disabled={!canWrite||busy}><legend>Phạm vi nhận</legend><label>Nhóm vai trò<select value={audience.role} onChange={e=>setAudience(a=>({...a,role:e.target.value}))}>{['CUSTOMER','SELLER','DRIVER'].map(r=><option key={r}>{r}</option>)}</select></label><label>Hoặc danh sách ID cụ thể<input value={audience.ids} placeholder="Ví dụ: 12, 15, 18" onChange={e=>setAudience(a=>({...a,ids:e.target.value}))}/></label><label>Tiêu đề nhóm<input value={notice.title} maxLength={160} onChange={e=>setNotice(n=>({...n,title:e.target.value}))}/></label><label>Nội dung nhóm<textarea value={notice.body} maxLength={1000} onChange={e=>setNotice(n=>({...n,body:e.target.value}))}/></label><label>Lý do gửi nhóm<textarea value={reason} maxLength={1000} onChange={e=>setReason(e.target.value)}/></label><button type="button" className="secondary" disabled={reason.trim().length<5||notice.title.trim().length<2||notice.body.trim().length<5} onClick={notifyGroup}>Gửi cho nhóm đã chọn</button></fieldset>
      {!canWrite&&<p role="status">Môi trường hiện tại chỉ cho xem nhóm thông báo.</p>}
    </details>
    {selected&&<section className="accountDetail" aria-label="Hồ sơ tài khoản"><h4>{selected.full_name} · #{selected.id}</h4><p>{selected.email} · {selected.role} · {selected.status}</p>
      <button type="button" className="secondary" onClick={()=>{++detailGeneration.current;setSelected(null)}}>Đóng hồ sơ</button>
      <p>{selected.activity_scope}</p><ol>{selected.activity?.map(e=><li key={e.id}>{e.action} · {e.reason} · {new Date(e.created_at).toLocaleString('vi-VN')}</li>)}</ol>
      {!canWrite&&<p role="status">Chỉ xem. Các thao tác quản trị chưa được phê duyệt mở trên môi trường này.</p>}
      {selected.manageable&&<fieldset disabled={!canWrite||busy}><legend>Thao tác có lý do và nhật ký</legend>
        <label>Họ tên<input value={fullName} onChange={e=>setFullName(e.target.value)} maxLength={120}/></label>
        <label>Lý do<textarea value={reason} onChange={e=>setReason(e.target.value)} minLength={5} maxLength={1000}/></label>
        <div className="accountActions">{(selected.status==='ACTIVE'?['UPDATE_PROFILE','LOCK','DISABLE']:['UNLOCK']).map(action=><button className="secondary" type="button" key={action} disabled={reason.trim().length<5} onClick={()=>act(action)}>{LABELS[action]}</button>)}</div>
        <h4>Thông báo cho tài khoản này</h4><label>Tiêu đề<input value={notice.title} maxLength={160} onChange={e=>setNotice(n=>({...n,title:e.target.value}))}/></label><label>Nội dung<textarea value={notice.body} maxLength={1000} onChange={e=>setNotice(n=>({...n,body:e.target.value}))}/></label><button type="button" className="secondary" disabled={reason.trim().length<5||notice.title.trim().length<2||notice.body.trim().length<5} onClick={notify}>Gửi thông báo trong ứng dụng</button>
      </fieldset>}
    </section>}
  </section>
}
