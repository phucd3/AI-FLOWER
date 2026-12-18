import {useEffect,useState} from 'react'
import {api} from '../services/api'
import {vietnamDateTime} from '../utils/vietnamTime'
import {useStore} from '../context/StoreContext'
import './admin-operations.css'

export default function AccountNotifications(){
 const {storefrontMode,storefrontModeStatus}=useStore()
 const canReadMark=storefrontModeStatus==='ready'&&!storefrontMode?.demo_read_only&&(!storefrontMode?.operations||storefrontMode.operations.operational_guard===false)
 const [page,setPage]=useState(1),[loading,setLoading]=useState(false)
 const [result,setResult]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const [loadError, setLoadError] = useState('')
 const [loadAttempt, setLoadAttempt] = useState(0)
 useEffect(() => {
   const controller = new AbortController()
   setLoading(true)
   setLoadError('')
   setError('')
   api.notificationsInbox(controller.signal, page)
     .then(data => { if (!controller.signal.aborted) setResult(data) })
     .catch(error => { if (!controller.signal.aborted) setLoadError(error.message || 'Không tải được thông báo.') })
     .finally(() => { if (!controller.signal.aborted) setLoading(false) })
   return () => controller.abort()
 }, [page, loadAttempt])
 const mark=async row=>{if(busy||!canReadMark)return;setBusy(true);setError('');try{const saved=await api.markNotificationRead(row.id);setResult(r=>({...r,items:r.items.map(x=>x.id===row.id?{...x,read_at:saved.read_at}:x)}))}catch(e){setError(e.message||'Chưa ghi nhận đã đọc.')}finally{setBusy(false)}}
 return <section className="settingsSection dataCard accountWorkspace" aria-label="Thông báo tài khoản và đơn hàng">
   <h2>Thông báo tài khoản và đơn hàng</h2>
   {loadError && <div>
     <p role="alert">{loadError}</p>
     <button type="button" className="secondary" disabled={loading || busy}
       onClick={() => setLoadAttempt(attempt => attempt + 1)}>Thử lại tải thông báo</button>
   </div>}
   {error && <p role="alert">{error}</p>}
   {!result && !loadError && <p role="status">Đang tải thông báo…</p>}
   {result?.items?.length===0&&<p role="status">Chưa có thông báo.</p>}
   <div className="accountRows">{result?.items?.map(r=><article key={r.id}><div><b>{r.title}</b><p style={{whiteSpace:'pre-wrap'}}>{r.body}</p><small>{vietnamDateTime(r.created_at)} · {r.read_at?'Đã đọc':'Chưa đọc'}</small></div>{!r.read_at&&canReadMark&&<button type="button" className="secondary" disabled={busy} onClick={()=>mark(r)}>Đánh dấu đã đọc</button>}</article>)}</div>
   <nav aria-label="Trang thông báo"><button type="button" className="secondary" disabled={page===1||loading||busy} onClick={()=>setPage(p=>p-1)}>Trang trước</button><span>Trang {page}</span><button type="button" className="secondary" disabled={!result||page*result.page_size>=result.total||loading||busy} onClick={()=>setPage(p=>p+1)}>Trang sau</button></nav>
 </section>
}
