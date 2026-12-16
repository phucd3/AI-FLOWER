import {useCallback,useEffect,useRef,useState} from 'react'
import {api} from '../services/api'
import ExternalClaimWorkspace from './ExternalClaimWorkspace'
import {vietnamDateTime} from '../utils/vietnamTime'
import './external-shipment.css'

const labels={CONFIRM:'Xác nhận đơn',PREPARE:'Bắt đầu chuẩn bị',PACK:'Đã đóng gói',HANDOFF:'Bàn giao hãng',
 REPORT_DELIVERED:'Báo hãng đã giao',REPORT_FAILED:'Báo giao không thành công',REPORT_RETURNED:'Báo hàng hoàn về',
 RECEIVE:'Xác nhận đã nhận đủ hàng',RECEIVE_DISPUTED:'Đã nhận hàng · giữ hồ sơ tranh chấp',DISPUTE:'Mở tranh chấp'}
const valid=value=>value&&typeof value==='object'&&Number.isSafeInteger(value.revision)&&value.revision>=0&&
 typeof value.business_write_allowed==='boolean'&&['CUSTOMER','SELLER'].includes(value.actor_role)&&typeof value.label==='string'&&typeof value.carrier==='string'&&Array.isArray(value.actions)&&value.actions.every(action=>Object.hasOwn(labels,action))&&
 typeof value.service==='string'&&typeof value.arrives_from==='string'&&typeof value.arrives_to==='string'&&
 (value.tracking_code==null||typeof value.tracking_code==='string')&&(value.handoff_blocked_reason==null||typeof value.handoff_blocked_reason==='string')&&
 (value.receipt_blocked_reason==null||typeof value.receipt_blocked_reason==='string')&&
 Array.isArray(value.events)&&value.events.every(event=>event&&Number.isSafeInteger(event.id)&&typeof event.label==='string'&&typeof event.reason==='string')&&
 Array.isArray(value.receipt_lines)&&value.receipt_lines.every(line=>Number.isSafeInteger(line.order_item_id)&&Number.isSafeInteger(line.quantity)&&line.quantity>0)

export default function ExternalShipment({parcelId,role,items=[],onChange}){
 const [data,setData]=useState(null),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false)
 const [action,setAction]=useState(''),[reason,setReason]=useState(''),[tracking,setTracking]=useState(''),[checked,setChecked]=useState({})
 const pending=useRef(null),generation=useRef(0)
 const [showClaims,setShowClaims]=useState(false)
 const load=useCallback(async()=>{
  const version=++generation.current
  try{const value=await api.externalShipment(parcelId);if(version!==generation.current)return
   if(!valid(value))throw new Error('Phản hồi vận chuyển chưa đầy đủ. Vui lòng tải lại.')
   setData(value);setError('')
  }catch(err){if(version===generation.current){setData(null);setError(err.message||'Chưa tải được kiện giao qua hãng.')}}
 },[parcelId])
 useEffect(()=>{pending.current=null;setData(null);setAction('');setChecked({});load();return()=>{generation.current++}},[load])
 const choose=value=>{setAction(value);setReason('');setChecked({});setNotice('')}
 const perform=async()=>{
  if(busy||!data||!data.business_write_allowed||data.actor_role!==role)return
  let body=pending.current
  if(!body){
   if(!data.actions.includes(action)||reason.trim().length<5||reason.trim().length>1000){setError('Chọn thao tác và nhập ghi chú từ 5 đến 1.000 ký tự.');return}
   if(action==='HANDOFF'&&!/^[A-Z0-9][A-Z0-9-]{4,59}$/.test(tracking.trim())){setError('Mã vận đơn gồm 5–60 chữ hoa, số hoặc dấu gạch ngang.');return}
   if(['RECEIVE','RECEIVE_DISPUTED'].includes(action)&&(!data.handoff_event_id||!data.receipt_lines.length||!data.receipt_lines.every(line=>checked[line.order_item_id]))){setError('Kiểm tra và xác nhận từng dòng hàng. Nếu thiếu hoặc sai hàng, chọn mở tranh chấp.');return}
   body={action,expected_revision:data.revision,idempotency_key:crypto.randomUUID(),reason:reason.trim()}
   if(action==='HANDOFF')Object.assign(body,{carrier:data.carrier,tracking_code:tracking.trim()})
   if(['RECEIVE','RECEIVE_DISPUTED'].includes(action))Object.assign(body,{handoff_event_id:data.handoff_event_id,receipt_lines:data.receipt_lines.map(({order_item_id,quantity})=>({order_item_id,quantity}))})
   pending.current=body
  }
  setBusy(true);setError('');setNotice('')
  try{
   const result=await api.externalShipmentAction(parcelId,body)
   if(!Number.isSafeInteger(result?.event_id)||!valid(result?.shipment))throw new Error('Chưa xác định được kết quả. Tải trạng thái hoặc thử lại cùng yêu cầu.')
   pending.current=null;setData(result.shipment);setAction('');setChecked({});setReason('');setNotice('Đã ghi nhận cập nhật kiện.');onChange?.()
  }catch(err){
   if(err.status&&err.status<500&&![408,429].includes(err.status)){pending.current=null;setAction('');await load()}
   setError(err.message||'Chưa xác định được kết quả. Chỉ thử lại khi bạn chủ động nhấn nút.')
  }finally{setBusy(false)}
 }
 return <section className="externalShipment" aria-label={`Kiện giao qua hãng ${parcelId}`}>
  <div className="externalShipmentHeading"><h4>Giao qua hãng vận chuyển</h4><button type="button" disabled={busy} onClick={load}>Tải trạng thái</button></div>
  {error&&<p className="formError" role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
  {!data&&!error&&<p role="status">Đang tải kiện…</p>}
  {data&&<>
   <p><b>{data.label}</b></p>
   <dl><div><dt>Hãng / dịch vụ</dt><dd>{data.carrier} · {data.service}</dd></div>
    <div><dt>Cước đã chốt</dt><dd>{Number.isSafeInteger(data.freight_vnd)?`${data.freight_vnd.toLocaleString('vi-VN')}đ`:'Chưa xác định'}</dd></div>
    <div><dt>Mã vận đơn</dt><dd>{data.tracking_code||'Chưa bàn giao hãng'}</dd></div>
    <div><dt>Dự kiến nhận</dt><dd>{data.arrives_from} – {data.arrives_to}</dd></div></dl>
   <p className="externalShipmentNote">Trạng thái hãng do Shop cập nhật; chưa tích hợp API hãng. Dùng mã vận đơn để tra cứu trên kênh chính thức của hãng.</p>
   {role==='SELLER'&&<p className="externalShipmentNote">Shop tự đặt vận chuyển và chịu chi phí hãng. Báo đã giao không thay thế xác nhận của Khách và không tự quyết toán.</p>}
   {!data.business_write_allowed&&<p role="status">Hệ thống đang chỉ xem; không thể ghi cập nhật kiện.</p>}
   {data.handoff_blocked_reason&&<p role="status">Chứng từ xuất kho chưa sẵn sàng. Chưa thể bàn giao hãng; vui lòng liên hệ quản trị viên.</p>}
   {data.receipt_blocked_reason&&<p role="status">{data.receipt_blocked_reason}</p>}
   {data.financial_case_pending&&<p role="status">Kiện đang có hồ sơ tài chính chờ xử lý; chưa thể cập nhật giao nhận.</p>}
   {!!data.actions.length&&data.business_write_allowed&&data.actor_role===role&&!pending.current&&<label>Thao tác<select aria-label="Thao tác" value={action} disabled={busy} onChange={e=>choose(e.target.value)}><option value="">Chọn thao tác</option>{data.actions.map(value=><option key={value} value={value}>{labels[value]}</option>)}</select></label>}
   {data.business_write_allowed&&data.actor_role===role&&(action||pending.current)&&<div className="externalShipmentForm">
    {action==='HANDOFF'&&<label>Mã vận đơn ({data.carrier})<input value={tracking} maxLength={60} disabled={busy||!!pending.current} onChange={e=>setTracking(e.target.value.toUpperCase())} autoComplete="off"/></label>}
    {['RECEIVE','RECEIVE_DISPUTED'].includes(action)&&<fieldset disabled={busy||!!pending.current}><legend>Chỉ xác nhận khi đã kiểm tra đủ phần hàng còn nhận</legend>{data.physical_returned_units>0&&<p>{data.physical_returned_units} đơn vị đã có chứng từ hoàn thực tế về Shop; chỉ xác nhận các số lượng còn lại dưới đây. Khoản hoàn tiền không tự thay đổi số lượng nhận.</p>}{data.receipt_lines.map(line=>{
     const item=Array.isArray(items)?items.find(item=>item.id===line.order_item_id):null
     return <label className="externalReceiptLine" key={line.order_item_id}><input type="checkbox" checked={!!checked[line.order_item_id]} onChange={e=>setChecked(value=>({...value,[line.order_item_id]:e.target.checked}))}/><span>Đã nhận đủ {line.quantity} × {item?.product_name||'sản phẩm trong kiện'}{item?.variant_name?` · ${item.variant_name}`:''}</span></label>
    })}<small>Thiếu, sai hoặc hư hỏng: mở tranh chấp thay vì xác nhận đã nhận đủ.</small></fieldset>}
    <label>Ghi chú<textarea value={reason} minLength={5} maxLength={1000} rows={3} disabled={busy||!!pending.current} onChange={e=>setReason(e.target.value)} placeholder="Mô tả sự kiện, không nhập thông tin ngân hàng hoặc mật khẩu"/></label>
    <button type="button" className="primary" disabled={busy} onClick={perform}>{busy?'Đang ghi nhận…':pending.current?'Thử lại cùng yêu cầu':labels[action]}</button>
    {pending.current&&!busy&&<p role="status">Kết quả chưa xác định. Nút thử lại giữ nguyên yêu cầu để tránh ghi trùng.</p>}
   </div>}
   {data.state==='DISPUTED'&&<><button type="button" onClick={()=>setShowClaims(value=>!value)}>{showClaims?'Ẩn hồ sơ khiếu nại':'Xem hồ sơ khiếu nại'}</button>{showClaims&&<ExternalClaimWorkspace parcelId={parcelId} role={role} onChange={onChange}/>}</>}
   {!!data.events.length&&<details><summary>Lịch sử giao nhận ({data.events.length})</summary><ol>{data.events.map(event=><li key={event.id}><b>{event.label}</b><small>{vietnamDateTime(event.created_at)}</small><p>{event.reason}</p></li>)}</ol></details>}
  </>}
 </section>
}
