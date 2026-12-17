import {refundSelection,validRefundPreview} from '../services/refundPreview'
import {useEffect,useRef,useState} from 'react'
import {api} from '../services/api'
import {vietnamDateTime} from '../utils/vietnamTime'
import AuthorizedDeliveryPhoto from './AuthorizedDeliveryPhoto'
import './external-claims.css'

const kinds={NOT_RECEIVED:'Chưa nhận hàng',DAMAGED:'Hàng hỏng',WRONG_ITEM:'Sai mẫu',MISSING_ITEMS:'Thiếu hàng'}
const actions={OPEN:'Mở hồ sơ chi tiết',EVIDENCE:'Bổ sung chứng từ',AUTHORIZE_RETURN:'Yêu cầu hoàn hàng',REPORT_RETURN:'Báo kiểm hàng hoàn',VERIFY_RETURN:'Xác minh kiểm hàng hoàn',RESOLVE:'Kết luận hồ sơ'}
const conditions={GOOD:'Có thể nhập lại kho',DAMAGED:'Hàng hỏng',EXPIRED:'Đã hết hạn',UNSALEABLE:'Không thể tái bán'}
const integer=value=>/^\d+$/.test(String(value))&&Number.isSafeInteger(Number(value))
const valid=data=>data&&Number.isSafeInteger(data.revision)&&Number.isSafeInteger(data.current_user_id)&&typeof data.business_write_allowed==='boolean'&&
 ['CUSTOMER','SELLER','ADMIN'].includes(data.actor_role)&&typeof data.can_open==='boolean'&&typeof data.hold==='boolean'&&Number.isSafeInteger(data.goods_cap_vnd)&&Number.isSafeInteger(data.freight_cap_vnd)&&Array.isArray(data.lines)&&data.lines.every(line=>line&&Number.isSafeInteger(line.order_item_id)&&Number.isSafeInteger(line.quantity)&&typeof line.name==='string')&&
 Array.isArray(data.documents)&&data.documents.every(doc=>doc&&/^[a-f0-9]{32}$/.test(doc.id)&&Number.isSafeInteger(doc.uploaded_by))&&
 Array.isArray(data.cases)&&data.cases.every(item=>item&&Number.isSafeInteger(item.id)&&item.claim&&Object.hasOwn(kinds,item.claim.claim_type)&&Array.isArray(item.events)&&item.events.every(event=>event&&Number.isSafeInteger(event.id)&&typeof event.reason==='string'&&typeof event.label==='string')&&Array.isArray(item.actions)&&item.actions.every(action=>Object.hasOwn(actions,action)))&&
 Array.isArray(data.returnable_lots)&&data.returnable_lots.every(lot=>lot&&Number.isSafeInteger(lot.order_item_id)&&(lot.batch_id===null||Number.isSafeInteger(lot.batch_id))&&Number.isSafeInteger(lot.quantity))&&
 Number.isSafeInteger(data.shop_id)&&typeof data.can_record_return==='boolean'&&Array.isArray(data.physical_returns)&&data.physical_returns.every(line=>line&&Number.isSafeInteger(line.inspection_event_id)&&Number.isSafeInteger(line.order_item_id)&&(line.batch_id===null||Number.isSafeInteger(line.batch_id))&&Number.isSafeInteger(line.remaining)&&line.remaining>=0&&Object.hasOwn(conditions,line.condition)&&Object.hasOwn(conditions,line.record_condition))

export default function ExternalClaimWorkspace({parcelId,role,onChange}){
 const [data,setData]=useState(null),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false),[attempt,setAttempt]=useState(0)
 const [root,setRoot]=useState(''),[action,setAction]=useState(''),[reason,setReason]=useState(''),[kind,setKind]=useState('NOT_RECEIVED')
 const [quantities,setQuantities]=useState({}),[returns,setReturns]=useState({}),[docs,setDocs]=useState({}),[shown,setShown]=useState({}),[file,setFile]=useState(null)
 const [outcome,setOutcome]=useState('REFUND_AUTHORIZED'),[responsibility,setResponsibility]=useState('SELLER'),[goods,setGoods]=useState(''),[freight,setFreight]=useState('')
 const [grantReturn,setGrantReturn]=useState('')
 const [unitQuote,setUnitQuote]=useState(null),[quoteError,setQuoteError]=useState('')
 const unitSelection=refundSelection(quantities),unitSignature=JSON.stringify(unitSelection)
 const pending=useRef(null),generation=useRef(0),invoking=useRef(false),stockKeys=useRef(new Map()),identity=useRef(null),owner=useRef(null)
 useEffect(()=>{
  const version=++generation.current,controller=new AbortController();setData(null);setError('');setRoot('');setAction('');setDocs({});setShown({});setBusy(false)
  const nextIdentity=`${parcelId}:${role}`
  if(identity.current!==nextIdentity){pending.current=null;stockKeys.current.clear();owner.current=null;identity.current=nextIdentity;setFile(null)}
  api.externalClaims(parcelId,role==='ADMIN',controller.signal).then(value=>{if(version!==generation.current)return;if(!valid(value))throw new Error('Phản hồi hồ sơ chưa đầy đủ.');
   if(owner.current!==null&&owner.current!==value.current_user_id){pending.current=null;stockKeys.current.clear();setFile(null)}
   owner.current=value.current_user_id;setData(value)})
   .catch(err=>{if(version===generation.current&&!controller.signal.aborted)setError([403,404].includes(err.status)?'Hồ sơ chưa khả dụng cho tài khoản hoặc môi trường này.':err.message)})
  return()=>{generation.current++;controller.abort()}
 },[parcelId,role,attempt])
 const writable=data?.business_write_allowed===true&&data.actor_role===role
 const current=data?.cases.find(item=>String(item.id)===root)
 const available=current?.actions||(!root&&data?.can_open?['OPEN']:[])
 useEffect(()=>{
  setUnitQuote(null);setQuoteError('')
  if(role!=='ADMIN'||action!=='RESOLVE'||outcome!=='REFUND_AUTHORIZED'||!unitSelection.length)return
  let active=true;const controller=new AbortController()
  const timer=setTimeout(()=>api.adminRefundPreview(parcelId,unitSelection,controller.signal).then(value=>{
   if(!validRefundPreview(value,unitSelection))throw new Error('Phân bổ checkout chưa đầy đủ; chưa thể kết luận tiền hàng.')
   if(active){setUnitQuote({signature:unitSignature,parcel:parcelId,root,value});setGoods(String(value.goods_vnd))}
  }).catch(error=>{if(active&&!controller.signal.aborted)setQuoteError(error.message)}),250)
  return()=>{active=false;clearTimeout(timer);controller.abort()}
 },[parcelId,role,action,outcome,root,unitSignature])
 const currentUnitQuote=unitQuote?.signature===unitSignature&&unitQuote.parcel===parcelId&&unitQuote.root===root?unitQuote.value:null
 const quotePending=action==='RESOLVE'&&outcome==='REFUND_AUTHORIZED'&&unitSelection.length>0&&!currentUnitQuote
 const choose=value=>{setAction(value);setReason('');setQuantities({});setReturns({});setDocs({});setNotice('');setGoods('');setFreight('');setGrantReturn('')}
 const recordReturn=async line=>{
  if(busy||invoking.current||!writable||!data.can_record_return||!line.remaining)return
  invoking.current=true;setBusy(true);setError('');const version=generation.current
  const reference=`${parcelId}:${line.inspection_event_id}:${line.order_item_id}:${line.batch_id}`
  let request=stockKeys.current.get(reference)
  if(!request){request={key:crypto.randomUUID(),body:{batch_id:line.batch_id,quantity:line.remaining,external_inspection_event_id:line.inspection_event_id,
    condition:line.condition,evidence:`external-inspection:${line.inspection_event_id}`}};stockKeys.current.set(reference,request)}
  try{
   const result=await api.recordExternalReturn(data.shop_id,line.order_item_id,request.body,request.key)
   if(version!==generation.current)return
   if(!Number.isSafeInteger(result?.id))throw new Error('Chưa xác định được kết quả nhập hàng hoàn; tải hồ sơ và kiểm tra trước khi thử lại.')
   stockKeys.current.delete(reference);setNotice('Đã ghi nhận hàng hoàn theo biên bản; chưa thực hiện hoàn tiền.');setAttempt(value=>value+1);onChange?.()
  }catch(err){if(version===generation.current){if(err.status&&err.status<500&&![408,429].includes(err.status))stockKeys.current.delete(reference);setError(err.message)}}
  finally{invoking.current=false;if(version===generation.current)setBusy(false)}
 }
 const submit=async upload=>{
  if(busy||invoking.current||!writable)return
  invoking.current=true
  try{
  const version=generation.current
  let request=pending.current
  if(!request){
   if(upload){
    if(!file||!['image/png','image/jpeg'].includes(file.type)||file.size>1048576||file.size===0){setError('Chọn ảnh PNG/JPEG tối đa 1 MB.');return}
    const image=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=reject;reader.readAsDataURL(file)})
    if(version!==generation.current)return
    request={upload:true,body:{image,idempotency_key:crypto.randomUUID()}}
   }else{
    if(!available.includes(action)||reason.trim().length<5||reason.trim().length>1000){setError('Chọn thao tác và nhập ghi chú từ 5 đến 1.000 ký tự.');return}
    const document_ids=Object.keys(docs).filter(id=>docs[id]);let details={document_ids}
    if(action==='OPEN'||action==='AUTHORIZE_RETURN'){
     const lines=Object.entries(quantities).filter(([,value])=>value!=='').map(([id,value])=>({order_item_id:Number(id),quantity:Number(value)}))
     if(!lines.length||lines.some(line=>!integer(line.quantity)||line.quantity<=0||line.quantity>(data.lines.find(item=>item.order_item_id===line.order_item_id)?.quantity||0))){setError('Chọn dòng hàng và số lượng trong phạm vi đã mua.');return}
     details.lines=lines;if(action==='OPEN')details.claim_type=kind
    }
    if(action==='REPORT_RETURN'){
     const return_lines=Object.entries(returns).filter(([,value])=>value.quantity!=='').map(([key,value])=>({order_item_id:Number(key.split(':')[0]),batch_id:key.split(':')[1]==='null'?null:Number(key.split(':')[1]),quantity:Number(value.quantity),condition:value.condition}))
     if(!return_lines.length||return_lines.some(line=>!integer(line.quantity)||line.quantity<=0||!Object.hasOwn(conditions,line.condition)||line.quantity>(data.returnable_lots.find(lot=>lot.batch_id===line.batch_id&&lot.order_item_id===line.order_item_id)?.quantity||0))){setError('Chọn dòng đã bàn giao, số lượng và phân loại hàng hoàn.');return}
     details.return_lines=return_lines
    }
    if(action==='VERIFY_RETURN'){
     const report=[...(current?.events||[])].reverse().find(event=>event.action==='REPORT_RETURN')
     if(!Array.isArray(report?.details?.return_lines)||!Array.isArray(report?.details?.document_ids)){setError('Chưa có biên bản kiểm hàng cần xác minh.');return}
     details={...details,report_event_id:report.id,return_lines:report.details.return_lines,document_ids:[...new Set([...document_ids,...report.details.document_ids])]}
    }
    if(action==='RESOLVE'){
     details={...details,outcome,responsibility}
     if(outcome==='REFUND_AUTHORIZED'){
      const reversal = grantReturn === '' ? 0 : Number(grantReturn)
      if(grantReturn && (!integer(grantReturn) || reversal>(data.platform_freight_reversal_cap_vnd||0))){
       setError('Nhập VND nguyên trong phần tài trợ cước còn lại.');return
      }
      if(quotePending||quoteError||!integer(goods)||!integer(freight)||Number(goods)>data.goods_cap_vnd||Number(freight)>data.freight_cap_vnd||Number(goods)+Number(freight)<=0&&!unitSelection.length&&!reversal){setError('Nhập tiền hàng và cước đề nghị hoàn theo số đã thu của kiện.');return}
      details.goods_vnd=unitSelection.length?currentUnitQuote.goods_vnd:Number(goods);details.freight_vnd=Number(freight)
      if(reversal)details.platform_freight_reversal_vnd=reversal
      if(unitSelection.length)details.refund_units=unitSelection.map(line=>({order_item_id:line.item_id,quantity:line.quantity}))
      else if(Number(goods)>0){setError('Chọn rõ dòng và số lượng hàng được duyệt hoàn.');return}
     }
    }
    if(details.document_ids.length>5){setError('Mỗi thao tác dẫn tối đa 5 chứng từ. Bỏ chọn ảnh không cần thiết.');return}
    if(action!=='OPEN'&&!details.document_ids.length){setError('Chọn ít nhất một chứng từ cho thao tác này.');return}
    request={upload:false,body:{action,root_id:root?Number(root):null,expected_revision:data.revision,reason:reason.trim(),idempotency_key:crypto.randomUUID(),details}}
   }
   pending.current=request
  }
  setBusy(true);setError('');setNotice('')
  try{
   const result=request.upload?await api.externalClaimDocument(parcelId,request.body):await api.externalClaimEvent(parcelId,request.body,role==='ADMIN')
   if(version!==generation.current)return
   if(request.upload){if(!/^[a-f0-9]{32}$/.test(result?.id))throw new Error('Chưa xác định được kết quả lưu chứng từ.')}
   else if(!Number.isSafeInteger(result?.event_id)||!valid(result?.case))throw new Error('Chưa xác định được kết quả cập nhật hồ sơ.')
   pending.current=null;setFile(null);setNotice('Đã ghi nhận. Kết luận hoàn tiền chưa phải xác nhận đã chuyển tiền.');setAttempt(value=>value+1);onChange?.()
  }catch(err){if(version===generation.current){if(err.status&&err.status<500&&![408,429].includes(err.status))pending.current=null;setError(err.message||'Chưa xác định được kết quả. Chỉ thử lại khi bạn chủ động nhấn nút.')}}
  finally{if(version===generation.current)setBusy(false)}
  }finally{invoking.current=false}
 }
 return <section className="externalClaims" aria-label={`Hồ sơ giao nhận kiện ${parcelId}`}>
  <header><h4>Hồ sơ giao nhận và khiếu nại</h4><button type="button" disabled={busy} onClick={()=>setAttempt(value=>value+1)}>Tải hồ sơ</button></header>
  {error&&<p role="alert" className="formError">{error}</p>}{notice&&<p role="status">{notice}</p>}{!data&&!error&&<p role="status">Đang tải hồ sơ…</p>}
  {data&&<>
   <p>{data.hold?'Khoản tiền liên quan đang được giữ để xử lý hồ sơ.':'Chưa có hồ sơ đang giữ tiền.'} Thông báo này không thay thế đối soát tài chính.</p>
   {!writable&&<p role="status">Hồ sơ đang chỉ xem.</p>}
   <label>Chứng từ ảnh<input type="file" accept="image/png,image/jpeg" disabled={!writable||busy||!!pending.current} onChange={event=>setFile(event.target.files?.[0]||null)}/></label>
   <small>Ảnh tối đa 1 MB, cạnh không quá 2.048 px. Chỉ người mua, Shop và Admin có quyền được xem. Không gửi mật khẩu hoặc thông tin ngân hàng.</small>
   <button type="button" disabled={!writable||busy||!!pending.current||!file} onClick={()=>submit(true)}>Lưu chứng từ</button>
   <div className="externalClaimDocuments">{data.documents.map(doc=><div key={doc.id}>
    <label><input type="checkbox" checked={!!docs[doc.id]} disabled={!writable||busy||!!pending.current||(role!=='ADMIN'&&doc.uploaded_by!==data.current_user_id)} onChange={event=>setDocs(value=>({...value,[doc.id]:event.target.checked}))}/><span>Chứng từ {data.documents.indexOf(doc)+1} · {vietnamDateTime(doc.created_at)}</span></label>
    <button type="button" onClick={()=>setShown(value=>({...value,[doc.id]:!value[doc.id]}))}>{shown[doc.id]?'Ẩn ảnh':'Xem ảnh'}</button>
    {shown[doc.id]&&<AuthorizedDeliveryPhoto url={`/api/v1/orders/external/parcels/${parcelId}/claims/documents/${doc.id}`} alt="Chứng từ hồ sơ giao nhận"/>}
   </div>)}</div>
   <label>Hồ sơ cần thao tác<select aria-label="Hồ sơ cần thao tác" value={root} disabled={busy||!!pending.current} onChange={event=>{setRoot(event.target.value);choose('')}}><option value="">{data.can_open?'Mở hồ sơ mới':'Chọn hồ sơ'}</option>{data.cases.map(item=><option key={item.id} value={item.id}>Hồ sơ #{item.id} · {kinds[item.claim.claim_type]}</option>)}</select></label>
   {writable&&!!available.length&&<label>Thao tác hồ sơ<select aria-label="Thao tác hồ sơ" value={action} disabled={busy||!!pending.current} onChange={event=>choose(event.target.value)}><option value="">Chọn thao tác</option>{available.map(value=><option value={value} key={value}>{actions[value]}</option>)}</select></label>}
   {action&&<div className="externalClaimForm">
    {action==='OPEN'&&<label>Lý do khiếu nại<select aria-label="Lý do khiếu nại" value={kind} onChange={event=>setKind(event.target.value)} disabled={busy||!!pending.current}>{Object.entries(kinds).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label>}
    {(['OPEN','AUTHORIZE_RETURN'].includes(action)||action==='RESOLVE'&&outcome==='REFUND_AUTHORIZED')&&<fieldset disabled={busy||!!pending.current}><legend>Dòng hàng và số lượng</legend>{data.lines.map(line=><label key={line.order_item_id}>{line.name} · đã mua {line.quantity}<input aria-label={`Số lượng ${line.name}`} type="number" min="1" max={line.quantity} step="1" value={quantities[line.order_item_id]||''} onChange={event=>{setUnitQuote(null);setGoods('');setQuantities(value=>({...value,[line.order_item_id]:event.target.value}))}}/></label>)}</fieldset>}
    {action==='REPORT_RETURN'&&<fieldset disabled={busy||!!pending.current}><legend>Kiểm hàng theo chứng từ bàn giao</legend>{data.returnable_lots.map(lot=>{const key=`${lot.order_item_id}:${lot.batch_id}`;return <div key={key}><b>{data.lines.find(line=>line.order_item_id===lot.order_item_id)?.name} · {lot.batch_id===null?'không theo lô':`lô ${lot.batch_id}`} · đã bàn giao {lot.quantity}</b><label>Số lượng kiểm<input type="number" min="1" max={lot.quantity} step="1" value={returns[key]?.quantity||''} onChange={event=>setReturns(value=>({...value,[key]:{condition:value[key]?.condition||'GOOD',quantity:event.target.value}}))}/></label><label>Phân loại<select aria-label="Phân loại" value={returns[key]?.condition||'GOOD'} onChange={event=>setReturns(value=>({...value,[key]:{quantity:value[key]?.quantity||'',condition:event.target.value}}))}>{Object.entries(conditions).map(([value,label])=><option value={value} key={value}>{label}</option>)}</select></label></div>})}{!data.returnable_lots.length&&<p>Chưa có lô xuất được chứng nhận cho luồng kiểm hàng này. Bổ sung chứng từ để Admin đối soát.</p>}</fieldset>}
    {action==='VERIFY_RETURN'&&<p>Quyết định xác minh giữ nguyên các dòng, số lượng, phân loại và ảnh của biên bản Shop mới nhất. Nếu thông tin sai, yêu cầu Shop bổ sung biên bản trước khi xác minh.</p>}
    {action==='RESOLVE'&&<>
     <label>Kết luận<select aria-label="Kết luận" value={outcome} disabled={busy||!!pending.current} onChange={event=>setOutcome(event.target.value)}><option value="REFUND_AUTHORIZED">Cho phép lập hồ sơ hoàn tiền · tiếp tục giữ tiền</option><option value="RELEASE">Kết thúc giữ tiền · cần xác nhận nhận hàng của Customer</option></select></label>
     <label>Trách nhiệm<select aria-label="Trách nhiệm" value={responsibility} disabled={busy||!!pending.current} onChange={event=>setResponsibility(event.target.value)}><option value="SELLER">Shop</option><option value="CARRIER">Hãng vận chuyển</option><option value="CUSTOMER">Customer</option></select></label>
     {outcome==='REFUND_AUTHORIZED'&&<><label>Tiền hàng đề nghị hoàn (VND)<input type="number" min="0" max={data.goods_cap_vnd} step="1" value={goods} disabled={busy||!!pending.current} readOnly={unitSelection.length>0} onChange={event=>setGoods(event.target.value)}/></label><label>Cước đề nghị hoàn (VND)<input type="number" min="0" max={data.freight_cap_vnd} step="1" value={freight} disabled={busy||!!pending.current} onChange={event=>setFreight(event.target.value)}/></label>{data.platform_freight_reversal_cap_vnd>0&&<label>Đảo tài trợ cước của sàn (VND)
       <input type="text" inputMode="numeric" pattern="[0-9]+" maxLength={9}
         value={grantReturn} disabled={busy||!!pending.current}
         onChange={event=>setGrantReturn(event.target.value.replace(/[^0-9]/g,''))}/>
       <small>Còn {data.platform_freight_reversal_cap_vnd.toLocaleString('vi-VN')} ₫. Khoản này điều chỉnh tài trợ, tách khỏi tiền hoàn khách.</small>
     </label>}{quotePending&&<p role="status">Đang xác minh tiền thực trả theo số lượng…</p>}{quoteError&&<p role="alert">{quoteError}</p>}<p>Không tự trừ phí hoàn hàng. Hồ sơ tiền thực tế phải được đối soát theo kênh đã thu.</p></>}
    </>}
    <label>Ghi chú hồ sơ<textarea rows={3} minLength={5} maxLength={1000} value={reason} disabled={busy||!!pending.current} onChange={event=>setReason(event.target.value)}/></label>
    <button type="button" className="primary" disabled={!writable||busy||!!pending.current||quotePending||!!quoteError} onClick={()=>submit(false)}>{actions[action]}</button>
   </div>}
   {pending.current&&!busy&&<button type="button" disabled={!writable} onClick={()=>submit(pending.current.upload)}>Thử lại cùng yêu cầu hồ sơ</button>}
   {!!data.physical_returns.length&&<section aria-label="Ghi nhận hàng hoàn đã xác minh"><h5>Hàng hoàn đã được Admin xác minh</h5>{data.physical_returns.map(line=><article key={`${line.inspection_event_id}:${line.order_item_id}:${line.batch_id}`}><p>{data.lines.find(item=>item.order_item_id===line.order_item_id)?.name} · {line.batch_id===null?'không theo lô':`lô ${line.batch_id}`} · {conditions[line.record_condition]} · Còn {line.remaining} chưa ghi nhận</p>{line.record_condition!==line.condition&&<p>Lô đã hết hạn sau khi kiểm hàng; chỉ ghi hao hụt, không đưa lại vào tồn bán.</p>}{data.can_record_return&&line.remaining>0&&<button type="button" disabled={busy||!!pending.current} onClick={()=>recordReturn(line)}>Ghi nhận {line.remaining} hàng hoàn · {conditions[line.record_condition]}</button>}</article>)}<small>Giữ nguyên chứng từ xuất kho. Ghi nhận hàng hoàn không tự hoàn tiền hoặc giải phóng công suất đã sử dụng.</small></section>}
   {data.cases.map(item=><details key={item.id}><summary>Hồ sơ #{item.id} · {kinds[item.claim.claim_type]}</summary><ol>{item.events.map(event=><li key={event.id}><b>{event.label}</b><small>{vietnamDateTime(event.created_at)}</small><p>{event.reason}</p></li>)}</ol></details>)}
  </>}
 </section>
}
