import {useEffect,useState} from 'react'
import {api} from '../services/api'
import ExternalClaimWorkspace from './ExternalClaimWorkspace'

export default function ExternalClaimsQueue(){
 const [data,setData]=useState(null),[error,setError]=useState(''),[page,setPage]=useState(1),[selected,setSelected]=useState(null),[attempt,setAttempt]=useState(0)
 useEffect(()=>{const controller=new AbortController();setError('')
  api.externalClaimsQueue(page,controller.signal).then(value=>{if(controller.signal.aborted)return
   if(!value||!Array.isArray(value.items)||!Number.isSafeInteger(value.total)||value.items.some(item=>!item||!Number.isSafeInteger(item.parcel_id)||typeof item.shop_name!=='string'))throw new Error('Hàng đợi hồ sơ chưa đầy đủ.')
   setData(value)
  }).catch(err=>{if(!controller.signal.aborted){setData(null);if(![403,404].includes(err.status))setError(err.message)}})
  return()=>controller.abort()
 },[page,attempt])
 if(!data&&!error)return null
 return <section className="admin-card accountWorkspace"><h3>Hồ sơ giao qua hãng</h3>{error&&<p role="alert">{error}</p>}
  <button type="button" className="secondary" onClick={()=>setAttempt(value=>value+1)}>Tải hàng đợi giao qua hãng</button>
  <div className="accountRows">{data?.items.map(item=><article key={item.parcel_id}><div><b>{item.order_code||`Đơn #${item.order_id}`} · {item.shop_name}</b><small>{item.hold?'Đang giữ tiền để đối soát':'Đã có kết luận hồ sơ'}</small></div><button type="button" className="secondary" onClick={()=>setSelected(item.parcel_id)}>Xem hồ sơ kiện #{item.parcel_id}</button></article>)}</div>
  {data&&!data.items.length&&<p>Chưa có hồ sơ giao qua hãng.</p>}
  <nav aria-label="Trang hồ sơ giao qua hãng"><button type="button" disabled={page===1} onClick={()=>setPage(value=>value-1)}>Trang trước</button><span>Trang {page}</span><button type="button" disabled={!data||page*data.page_size>=data.total} onClick={()=>setPage(value=>value+1)}>Trang sau</button></nav>
  {selected&&<ExternalClaimWorkspace key={selected} parcelId={selected} role="ADMIN" onChange={()=>setAttempt(value=>value+1)}/>}
 </section>
}
