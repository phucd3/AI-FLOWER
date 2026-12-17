import { useEffect, useState } from 'react'
import { api } from '../services/api'
import './admin-operations.css'
import ExternalClaimWorkspace from './ExternalClaimWorkspace'

const labels={EXTERNAL_DELIVERY_FAILED:'Hãng giao thất bại · Seller báo cáo',EXTERNAL_RETURN_REPORTED:'Kiện hoàn về · Seller báo cáo',EXTERNAL_DISPUTED:'Tranh chấp giao qua hãng',CONFIRMATION_PENDING:'Chờ Shop xác nhận',PREPARATION_PENDING:'Đang chuẩn bị',PAYMENT_REVIEW:'Cần đối chiếu thanh toán',NO_DRIVER:'Chưa có tài xế',DELIVERY_FAILED:'Giao thất bại / hoàn hàng'}
export default function AdminOperationsInbox({onIncident,onAccounts,onOrder}) {
  const [externalParcel,setExternalParcel]=useState(null),[refresh,setRefresh]=useState(0)
  const [page,setPage]=useState(1),[result,setResult]=useState(null),[error,setError]=useState(''),[loading,setLoading]=useState(false)
  useEffect(()=>{let current=true;setLoading(true);setError('');api.adminOperations({page,page_size:20}).then(r=>{if(current)setResult(r)}).catch(e=>{if(current)setError(e.message||'Không tải được hàng đợi.')}).finally(()=>{if(current)setLoading(false)});return()=>{current=false}},[page,refresh])
  return <section className="admin-card accountWorkspace"><h3>Đơn cần theo dõi và đối chiếu</h3><p>Gồm kiện chưa có tài xế. Không suy quá hạn từ mốc thời gian chưa được xác minh.</p>
    {loading&&<p role="status">Đang tải…</p>}{error&&<p role="alert">{error}</p>}
    <div className="accountRows">{result?.items?.map(row=><article key={row.parcel_id}><div><b>{row.order_code} · {row.shop}</b><small>{row.flags.map(f=>labels[f]||f).join(' · ')}</small><small>{({UNKNOWN:'Chưa có mốc SLA xác minh',OVERDUE:'Đã quá hạn',WITHIN_DEADLINE:'Trong thời hạn',AWAITING_PAYMENT:'Chưa bắt đầu SLA · chờ thanh toán',NOT_APPLICABLE:'Không còn chờ xác nhận/chuẩn bị'})[row.due_status]||'Chưa xác định'}</small>{row.due_at&&<small>{row.deadline_kind==='CONFIRMATION'?'Hạn xác nhận':'Hạn chuẩn bị'}: {new Date(row.due_at+'Z').toLocaleString('vi-VN')}</small>}{row.deadline_note&&<small>{row.deadline_note}</small>}</div><div className="accountActions"><button className="secondary" type="button" onClick={()=>onOrder(row.order_id)}>Xem đơn</button>{row.available_action==='EXTERNAL_CLAIM_WORKSPACE'&&<button className="secondary" type="button" onClick={()=>setExternalParcel(row.parcel_id)}>Hồ sơ giao qua hãng</button>}{row.has_job&&<button className="secondary" type="button" onClick={()=>onIncident(row.parcel_id)}>Hồ sơ sự cố</button>}<button className="secondary" type="button" onClick={()=>onAccounts(row.customer_id)}>Liên hệ qua hồ sơ</button></div></article>)}</div>
    {result&&!loading&&!result.items.length&&<p role="status">Không có kiện trong hàng đợi.</p>}<nav aria-label="Trang đơn cần theo dõi"><button type="button" className="secondary" disabled={page===1||loading} onClick={()=>setPage(p=>p-1)}>Trang trước</button><span>Trang {page}</span><button type="button" className="secondary" disabled={!result||loading||page*result.page_size>=result.total} onClick={()=>setPage(p=>p+1)}>Trang sau</button></nav>
    {externalParcel&&<ExternalClaimWorkspace key={externalParcel} parcelId={externalParcel} role="ADMIN" onChange={()=>setRefresh(value=>value+1)}/>}
  </section>
}
