import {useEffect,useRef,useState} from 'react'
import './seller-availability.css'
import {api} from '../services/api'
import {useStore} from '../context/StoreContext'
import {businessDate} from '../utils/checkoutSchedule'
import {CART_INTEGER_MAX} from '../utils/cartCheckout'

const modes=['IN_STOCK','PRE_ORDER','MADE_TO_ORDER','SAME_DAY']
function CalendarForm({variant}){
 const {storefrontMode,storefrontModeStatus}=useStore()
 const canWrite=storefrontModeStatus==='ready'&&!storefrontMode?.demo_read_only&&(!storefrontMode?.operations||storefrontMode.operations.operational_guard===false)
 const [day,setDay]=useState(businessDate),[view,setView]=useState(null),[capacity,setCapacity]=useState(''),[closed,setClosed]=useState(false)
 const [reason,setReason]=useState(''),[error,setError]=useState(''),[notice,setNotice]=useState(''),[loading,setLoading]=useState(false),[saving,setSaving]=useState(false),[reload,setReload]=useState(0)
 const staleVariant=Boolean(view&&view.current_sale_mode!==variant.availability_type)
 const attempt=useRef(null)
 useEffect(()=>{
  const controller=new AbortController();setView(null);setLoading(true);setError('');setNotice('');attempt.current=null
  if(!/^\d{4}-\d{2}-\d{2}$/.test(day)){setLoading(false);setError('Chọn ngày giao cần cấu hình.');return()=>controller.abort()}
  api.sellerAvailability(variant.id,day,controller.signal).then(result=>{
   if(controller.signal.aborted)return
   if(!result||result.variant_id!==variant.id||result.date!==day||!/^[0-9a-f]{64}$/.test(result.revision)||!Number.isInteger(result.reserved_quantity)||result.reserved_quantity<0||!modes.includes(result.current_sale_mode)||typeof result.exists!=='boolean'||typeof result.is_closed!=='boolean'||result.sale_mode!=null&&!modes.includes(result.sale_mode)||result.exists&&(!Number.isInteger(result.capacity)||result.capacity<result.reserved_quantity))throw Error('Chưa đọc được công suất ngày này.')
   setView(result);setCapacity(result.capacity??variant.daily_capacity??'');setClosed(result.is_closed)
  }).catch(e=>{if(!controller.signal.aborted)setError(e.message||'Không tải được lịch ngày.')}).finally(()=>{if(!controller.signal.aborted)setLoading(false)})
  return()=>controller.abort()
 },[variant.id,day,reload])
 const save=async event=>{
  event.preventDefault()
  const n=Number(capacity)
  if(!canWrite||saving||!view||staleVariant||!String(capacity).trim()||!Number.isSafeInteger(n)||n<0||n>CART_INTEGER_MAX||reason.trim().length<5)return
  const body={capacity:n,is_closed:closed,expected_revision:view.revision,reason:reason.trim()}
  const signature=JSON.stringify({variant:variant.id,day,...body})
  if(!attempt.current||attempt.current.signature!==signature)attempt.current={signature,key:crypto.randomUUID()}
  setSaving(true);setError('');setNotice('')
  try{
   const result=await api.saveSellerAvailability(variant.id,day,{...body,idempotency_key:attempt.current.key})
   setView(result);attempt.current=null;setReason('');setNotice('Đã lưu công suất và nhật ký thay đổi.')
  }catch(e){setError(e.status===409?'Lịch hoặc số đã giữ vừa thay đổi. Tải lại lịch và kiểm tra trước khi lưu.':e.message||'Chưa rõ kết quả. Kiểm tra lịch trước khi thử lại; nội dung giữ nguyên khóa yêu cầu.')}
  finally{setSaving(false)}
 }
 return <section className="dataCard sellerAvailabilityCalendar" aria-label="Công suất theo ngày"><h3>Công suất theo ngày</h3>
  <p>Đặt trước/làm theo đơn cần lịch ngày đã lưu. Công suất tham chiếu của SKU chưa tự tạo lịch. Không sửa số đã giữ cho đơn.</p>
  <label>Ngày giao cần cấu hình<input type="date" min={businessDate()} value={day} disabled={saving} onChange={e=>{setView(null);setDay(e.target.value)}} required/></label>
  <button type="button" className="secondary" disabled={saving||loading||!day} onClick={()=>setReload(r=>r+1)}>Tải lại lịch ngày</button>
  {loading&&<p role="status">Đang tải công suất…</p>}{error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
  {view&&<form onSubmit={save}><p>{(variant.availability_type==='MADE_TO_ORDER'&&view.sale_mode!=='MADE_TO_ORDER'||view.sale_mode&&view.sale_mode!==variant.availability_type)?'Cần xác nhận công suất cho hình thức bán hiện tại':view.exists?'Lịch ngày đã xác nhận':'Chưa có lịch ngày'} · Đã giữ: {view.reserved_quantity}</p>
   {staleVariant&&<p role="status">SKU đã đổi hình thức bán. Tải lại danh sách sản phẩm trước khi xác nhận công suất.</p>}
   <fieldset disabled={!canWrite||saving||staleVariant}><label>Công suất nhận trong ngày<input type="number" min={view.reserved_quantity} max={CART_INTEGER_MAX} step="1" required value={capacity} onChange={e=>setCapacity(e.target.value)}/></label>
    <label className="availabilityToggle"><input type="checkbox" checked={closed} onChange={e=>setClosed(e.target.checked)}/>Đóng ngày này khi không còn số đã giữ</label>
    <label>Lý do cập nhật công suất<textarea minLength={5} maxLength={1000} required value={reason} onChange={e=>setReason(e.target.value)}/></label>
    <button type="submit" className="secondary" disabled={reason.trim().length<5}>Lưu công suất ngày</button>
   </fieldset>{!canWrite&&<p>Môi trường đang chỉ xem, chưa mở thay đổi công suất.</p>}
  </form>}
 </section>
}
export default function SellerAvailabilityCalendar(props){const {user}=useStore();return <CalendarForm key={user?.id} {...props}/>}
