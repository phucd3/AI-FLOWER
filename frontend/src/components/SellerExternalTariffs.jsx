import {useEffect,useRef,useState} from 'react'
import {api} from '../services/api'
import {useStore} from '../context/StoreContext'
import {money} from './FinanceMISParts'
import {vietnamDateTime} from '../utils/vietnamTime'
import './seller-external-tariffs.css'

const carriers=[['SPX','SPX'],['GHTK','GHTK'],['GHN','GHN'],['JT','J&T']]
const limits=[['included_g','Khối lượng đã gồm trong phí gốc (g)',100000],['step_g','Bước khối lượng tính thêm (g)',100000],
 ['max_billable_g','Khối lượng tính cước tối đa (g)',100000],['divisor','Hệ số quy đổi (cm³/kg)',10000],
 ['max_length_mm','Chiều dài kiện tối đa (mm)',5000],['max_width_mm','Chiều rộng kiện tối đa (mm)',5000],['max_height_mm','Chiều cao kiện tối đa (mm)',5000],
 ['base_fee_vnd','Phí gốc (đ)',100000000],['step_fee_vnd','Phí mỗi bước thêm (đ)',100000000],['eta_min_days','Giao dự kiến sớm nhất (ngày)',30],['eta_max_days','Giao dự kiến muộn nhất (ngày)',30]]
const toUtc=value=>{const date=new Date(value+':00+07:00');if(!value||Number.isNaN(date.getTime()))throw Error('Chọn ngày giờ Việt Nam hợp lệ.');return date.toISOString()}
const validRow=row=>row&&/^[0-9a-f]{32}$/.test(row.id)&&/^[0-9a-f]{64}$/.test(row.revision)&&carriers.some(([code])=>code===row.carrier)&&typeof row.service==='string'&&limits.every(([name])=>Number.isSafeInteger(row[name])&&row[name]>=0)&&typeof row.origin_code==='string'&&typeof row.destination_code==='string'&&typeof row.starts_at==='string'&&typeof row.ends_at==='string'&&(row.retired_at===null||typeof row.retired_at==='string')
function Workspace({shopId,products}){
 const {storefrontMode,storefrontModeStatus}=useStore()
 const canWrite=storefrontModeStatus==='ready'&&!storefrontMode?.demo_read_only&&(!storefrontMode?.operations||storefrontMode.operations.operational_guard===false)
 const [registry,setRegistry]=useState(null),[listing,setListing]=useState(null),[page,setPage]=useState(1),[refresh,setRefresh]=useState(0)
 const [state,setState]=useState('loading'),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false),[estimate,setEstimate]=useState(null),[immediate,setImmediate]=useState(true)
 const [carrier,setCarrier]=useState('GHTK'),[stop,setStop]=useState(null)
 const attempts=useRef({}),inFlight=useRef(false)
 useEffect(()=>{
  const controller=new AbortController();setState('loading');setError('');setEstimate(null);setStop(null)
  Promise.all([api.externalShippingRegions(controller.signal),api.externalTariffs(shopId,page,controller.signal)]).then(([regions,rows])=>{
   if(controller.signal.aborted)return
   if(!regions||regions.version!=='VN-19-2025'||!/^[0-9a-f]{64}$/.test(regions.checksum)||!Array.isArray(regions.items)||regions.items.length!==34||regions.items.some(r=>!r||!/^\d{2}$/.test(r.code)||typeof r.name!=='string')||!rows||!Array.isArray(rows.items)||!Number.isInteger(rows.total)||rows.page!==page||rows.page_size!==25||rows.items.some(r=>!validRow(r)))throw Error('Chưa đọc được biểu phí mới nhất.')
   setRegistry(regions);setListing(rows);setState('ready')
  }).catch(e=>{if(controller.signal.aborted)return;setState(e.status===403||e.status===404?'unavailable':'error');setError(e.message||'Không tải được biểu phí.')})
  return()=>controller.abort()
 },[shopId,page,refresh])
 const key=(scope,body)=>{const signature=JSON.stringify(body);if(!attempts.current[scope]||attempts.current[scope].signature!==signature)attempts.current[scope]={signature,value:crypto.randomUUID()};return attempts.current[scope].value}
 const mutate=async(scope,body,send)=>{
  if(!canWrite||inFlight.current)return
  inFlight.current=true;setBusy(true);setError('');setNotice('');setEstimate(null)
  try{await send({...body,idempotency_key:key(scope,body)});delete attempts.current[scope];setNotice('Đã lưu phiên bản và lịch sử biểu phí.');setStop(null);setRefresh(n=>n+1)}
  catch(e){setError(e.message||'Chưa rõ kết quả. Gửi lại đúng nội dung sẽ dùng cùng khóa yêu cầu.')}
  finally{inFlight.current=false;setBusy(false)}
 }
 const create=event=>{
  event.preventDefault();const fields=Object.fromEntries(new FormData(event.currentTarget))
  try{
   const body={carrier,service:fields.service.trim().toUpperCase(),region_version:registry.version,origin_code:fields.origin_code,destination_code:fields.destination_code,
    starts_at:immediate?null:toUtc(fields.starts_at),ends_at:toUtc(fields.ends_at),reason:fields.reason.trim()}
   for(const [name] of limits){if(!String(fields[name]??'').trim())throw Error('Nhập đầy đủ thông số biểu phí.');body[name]=Number(fields[name]);if(!Number.isSafeInteger(body[name]))throw Error('Khối lượng, kích thước và phí phải là số nguyên.')}
   if(body.eta_min_days>body.eta_max_days||body.included_g>body.max_billable_g||body.starts_at&&body.starts_at>=body.ends_at)throw Error('Kiểm tra khoảng hiệu lực, khối lượng và ngày giao dự kiến.')
   mutate('create',body,payload=>api.createExternalTariff(shopId,payload))
  }catch(e){setError(e.message||'Kiểm tra ngày giờ Việt Nam và thông số biểu phí.')}
 }
 const preview=async event=>{
  event.preventDefault();if(inFlight.current||!canWrite)return
  const fields=Object.fromEntries(new FormData(event.currentTarget));inFlight.current=true;setBusy(true);setError('');setEstimate(null)
  try{
   const result=await api.previewExternalTariff(shopId,{tariff_id:fields.tariff_id,items:[{variant_id:Number(fields.variant_id),quantity:Number(fields.quantity)}]})
   if(!result||!Number.isSafeInteger(result.fee_vnd)||result.fee_vnd<0||!Number.isSafeInteger(result.billable_g)||!Number.isSafeInteger(result.volumetric_g)||!Number.isSafeInteger(result.geometry?.mass_g)||typeof result.as_of!=='string'||result.checkout_eligible!==false||result.payment_authorized!==false||result.carrier_api_integrated!==false)throw Error('Chưa đọc được kết quả ước tính hợp lệ.')
   setEstimate(result)
  }catch(e){setError(e.message||'Không ước tính được phí. Kiểm tra hồ sơ đóng gói và hiệu lực biểu phí.')}
  finally{inFlight.current=false;setBusy(false)}
 }
 if(state==='unavailable')return null
 return <section className="dataCard sellerExternalTariffs" aria-label="Biểu phí hãng vận chuyển"><h3>Biểu phí hãng vận chuyển</h3>
  <p>Seller tự cấu hình phí theo hãng, dịch vụ và tỉnh đi–đến. Chưa tích hợp API hãng; ước tính chưa dùng để thanh toán hoặc tạo đơn vận chuyển ngoài.</p>
  {state==='loading'&&<p role="status">Đang tải biểu phí…</p>}{error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
  {state==='error'&&<button type="button" className="secondary" onClick={()=>setRefresh(n=>n+1)}>Tải lại biểu phí</button>}
  {state==='ready'&&<>
   {!canWrite&&<p>Chỉ xem biểu phí; thao tác cấu hình chưa được mở.</p>}
   <details><summary>Thêm phiên bản biểu phí</summary><form onSubmit={create}><fieldset disabled={!canWrite||busy}>
    <div className="externalTariffGrid"><label>Hãng vận chuyển<select aria-label="Hãng vận chuyển" value={carrier} onChange={e=>setCarrier(e.target.value)}>{carriers.map(([code,label])=><option key={code} value={code}>{label}</option>)}</select></label>
     <label>Mã dịch vụ theo hợp đồng<input name="service" defaultValue="EXPRESS" pattern="[A-Z][A-Z0-9_]{1,31}" maxLength={32} required/></label>
     {['origin_code','destination_code'].map((name,index)=><label key={name}>{index?'Tỉnh/thành nhận':'Tỉnh/thành xuất phát'}<select aria-label={index?'Tỉnh/thành nhận':'Tỉnh/thành xuất phát'} name={name} defaultValue="" required><option value="">Chọn tỉnh/thành</option>{registry.items.map(r=><option key={r.code} value={r.code}>{r.name}</option>)}</select></label>)}
     {limits.map(([name,label,max])=><label key={name}>{label}<input name={name} type="number" min={name.endsWith('_fee_vnd')?0:name==='divisor'?1000:1} max={max} step="1" required/></label>)}
    </div><p>Quy đổi tham khảo: GHTK Express/SPX 6000, GHN 5000. Nhập hệ số đúng hợp đồng/dịch vụ; thời gian giao tính theo ngày lịch sau bàn giao, chỉ là dự kiến.</p>
    <label className="externalTariffToggle"><input type="checkbox" checked={immediate} onChange={e=>setImmediate(e.target.checked)}/>Bắt đầu ngay khi lưu</label>
    <div className="externalTariffGrid">{!immediate&&<label>Bắt đầu (giờ Việt Nam)<input name="starts_at" type="datetime-local" required/></label>}
     <label>Kết thúc (giờ Việt Nam)<input name="ends_at" type="datetime-local" required/></label></div>
    <label>Lý do cấu hình<textarea name="reason" minLength={5} maxLength={1000} required/></label><button type="submit" className="secondary">Lưu phiên bản biểu phí</button>
   </fieldset></form></details>
   <p>{listing.total} phiên bản · Trang {page}</p>
   {!listing.items.length&&<p>Chưa cấu hình tuyến vận chuyển ngoài.</p>}
   <ul className="externalTariffList">{listing.items.map(row=><li key={row.id}><strong>{carriers.find(([id])=>id===row.carrier)?.[1]||row.carrier} · {row.service}</strong>
    <p>{registry.items.find(r=>r.code===row.origin_code)?.name} → {registry.items.find(r=>r.code===row.destination_code)?.name}</p>
    <p>{money(row.base_fee_vnd)} / {row.included_g} g đầu; thêm {money(row.step_fee_vnd)} / {row.step_g} g. Quy đổi /{row.divisor}.</p>
    <p>{vietnamDateTime(row.starts_at)} đến {vietnamDateTime(row.ends_at)}{row.retired_at?` · Đã dừng ${vietnamDateTime(row.retired_at)}`:''}</p>
    {!row.retired_at&&<button type="button" className="secondary" disabled={!canWrite||busy} onClick={()=>{setError('');setStop(row)}}>Dừng biểu phí {row.service}</button>}
   </li>)}</ul>
   <div className="externalTariffPager"><button type="button" disabled={page<=1||busy} onClick={()=>setPage(n=>n-1)}>Trang trước</button><button type="button" disabled={page*25>=listing.total||busy} onClick={()=>setPage(n=>n+1)}>Trang sau</button></div>
   {stop&&<form aria-label="Dừng phiên bản biểu phí" onSubmit={event=>{event.preventDefault();const fields=new FormData(event.currentTarget);mutate('retire:'+stop.id,{expected_revision:stop.revision,reason:String(fields.get('reason')).trim()},body=>api.retireExternalTariff(shopId,stop.id,body))}}><p>Dừng {stop.carrier} · {stop.service} kể từ lúc xác nhận; giữ lịch sử và thời hạn cũ.</p><fieldset disabled={!canWrite||busy}><label>Lý do dừng<textarea name="reason" minLength={5} maxLength={1000} required/></label><button type="submit" className="secondary">Xác nhận dừng biểu phí</button><button type="button" onClick={()=>setStop(null)}>Đóng</button></fieldset></form>}
   {!!listing.items.filter(row=>!row.retired_at).length&&<form aria-label="Ước tính phí một SKU" onSubmit={preview} onChange={()=>setEstimate(null)}><h4>Ước tính phí một SKU</h4><p>Dùng hồ sơ đóng gói đã lưu. Phí không phải báo giá đã được hãng xác nhận và không tạo đơn.</p><fieldset disabled={!canWrite||busy}><div className="externalTariffGrid">
    <label>Biểu phí thử<select aria-label="Biểu phí thử" name="tariff_id" required><option value="">Chọn phiên bản</option>{listing.items.filter(r=>!r.retired_at).map(row=><option key={row.id} value={row.id}>{row.carrier} · {row.service} · {row.origin_code} → {row.destination_code}</option>)}</select></label>
    <label>SKU cần tính<select aria-label="SKU cần tính" name="variant_id" required><option value="">Chọn SKU</option>{products.flatMap(p=>(p.variants||[]).filter(v=>v.is_active!==false).map(v=><option key={v.id} value={v.id}>{p.name} · {v.name}</option>))}</select></label>
    <label>Số lượng đóng gói<input type="number" name="quantity" min={1} max={1000} step="1" defaultValue={1} required/></label></div><button type="submit" className="secondary">Ước tính phí giao</button></fieldset></form>}
   {estimate&&<div role="status"><p>Ước tính do Seller cấu hình: <strong>{money(estimate.fee_vnd)}</strong></p><p>Thực tế {estimate.geometry?.mass_g} g · Quy đổi {estimate.volumetric_g} g · Tính cước {estimate.billable_g} g.</p><p>Tại {vietnamDateTime(estimate.as_of)}. Chưa đủ điều kiện checkout; không có xác nhận thanh toán hoặc xác nhận từ hãng.</p></div>}
  </>}
 </section>
}
export default function SellerExternalTariffs(props){const {user,storefrontModeStatus}=useStore();if(user?.role!=='SELLER'||storefrontModeStatus!=='ready')return null;return <Workspace key={user.id+':'+props.shopId} {...props}/>}
