import {useEffect,useRef,useState} from 'react'
import {Link,useNavigate,useSearchParams} from 'react-router-dom'
import {api} from '../services/api'
import {useStore} from '../context/StoreContext'
import {businessDate,checkoutErrorMessage,exactPayosPilotNotice,voucherMinimumNotice} from '../utils/checkoutSchedule'
import {cartSelectionSignature,checkoutSelection,checkoutFingerprint,readCheckoutAttempt,saveCheckoutAttempt} from '../utils/cartCheckout'
import {maskPhone} from '../utils/privacy'
import './external-checkout.css'

const plusDays=(day,count)=>new Date(Date.parse(day+'T12:00:00Z')+count*86400000).toISOString().slice(0,10)
const money=value=>Number(value).toLocaleString('vi-VN')+'đ'
const goodsVoucherTotal=quote=>(quote.goods_vouchers ?? (quote.goods_voucher?[quote.goods_voucher]:[]))
 .reduce((total,voucher)=>total+Number(voucher.discount_vnd),0)
function Content({group}){
 const {user,cart,cartStatus,refreshCart,storefrontMode,storefrontModeStatus}=useStore(),nav=useNavigate(),[params]=useSearchParams()
 const selection=group?{ids:group.ids,error:false}:checkoutSelection(params),ids=selection.ids,idsKey=ids?.join(',')||''
 const cartRevision=cartSelectionSignature(group?cart.filter(item=>ids.includes(item.cartId)):cart)
 const scope=group?.scope, Container=group?'section':'main'
 const [addresses,setAddresses]=useState([]),[address,setAddress]=useState(''),[options,setOptions]=useState(null),[choices,setChoices]=useState({})
 const [dispatch,setDispatch]=useState(()=>plusDays(businessDate(),1)),[arrival,setArrival]=useState(()=>plusDays(businessDate(),3)),[voucher,setVoucher]=useState('')
 const [quote,setQuote]=useState(null),[error,setError]=useState(''),[status,setStatus]=useState('loading'),[busy,setBusy]=useState(false),[reload,setReload]=useState(0)
 const [eligibility,setEligibility]=useState(null)
 const [platformVoucher,setPlatformVoucher]=useState('')
 const [attempt,setAttempt]=useState(()=>readCheckoutAttempt(user?.id,scope)),inFlight=useRef(false),generation=useRef(0),attemptRef=useRef(attempt)
 const writable=storefrontModeStatus==='ready'&&!storefrontMode?.demo_read_only&&
  (!storefrontMode?.operations||storefrontMode.operations.operational_guard===false||
   (storefrontMode.operations.operational_guard===true&&options?.isolated_payos_pilot===true&&options.payment_available===true))
 const persist=value=>{attemptRef.current=value;setAttempt(value);saveCheckoutAttempt(value,user.id,scope);group?.onPending(Boolean(value))}
 const invalidate=(keepEligibility=false)=>{generation.current++;setQuote(null);setError('');if(!keepEligibility)setEligibility(null)}
 useEffect(()=>{
  let active=true
  api.addresses().then(rows=>{if(!active)return;if(!Array.isArray(rows)||rows.some(row=>!Number.isSafeInteger(row.id)||row.id<=0||!['recipient_name','recipient_phone','address'].every(key=>typeof row[key]==='string')||row.city!=null&&typeof row.city!=='string'))throw Error('Không đọc được sổ địa chỉ.');setAddresses(rows);setAddress(previous=>rows.some(row=>String(row.id)===previous)?previous:rows[0]?.id?String(rows[0].id):'');if(!rows.length)setStatus('ready')}).catch(()=>{if(active){setStatus('error');setError('Không tải được địa chỉ nhận hàng.')}})
  return()=>{active=false}
 },[user.id,reload])
 useEffect(()=>{
  if(!address)return
  const controller=new AbortController();invalidate();setOptions(null);setStatus('loading')
  api.externalOptions(Number(address),ids,controller.signal).then(result=>{
   if(controller.signal.aborted)return
   if(!result||!Array.isArray(result.shops)||typeof result.payment_available!=='boolean'||result.shops.some(shop=>!Number.isSafeInteger(shop.shop_id)||typeof shop.shop_name!=='string'||typeof shop.eligible!=='boolean'||!Array.isArray(shop.lines)||!Array.isArray(shop.tariffs)||shop.lines.some(line=>!Number.isSafeInteger(line.cart_id)||typeof line.name!=='string'||typeof line.variant_name!=='string'||!Number.isSafeInteger(line.quantity))||shop.tariffs.some(rate=>!/^[0-9a-f]{32}$/.test(rate.id)||typeof rate.carrier!=='string'||typeof rate.service!=='string'||!Number.isInteger(rate.eta_min_days)||!Number.isInteger(rate.eta_max_days))))throw Error('Thông tin tuyến giao chưa đầy đủ.')
   setOptions(result);setChoices({});setStatus('ready')
  }).catch(e=>{if(!controller.signal.aborted){setStatus([403,404].includes(e.status)?'unavailable':'error');setError(checkoutErrorMessage(e))}})
  return()=>controller.abort()
 },[address,idsKey,reload,cartRevision])
 const groupVoucher=group?.voucher
 const voucherPlanId=group?.voucherPlanId
 const shippingHoldId=group?.shippingHoldId
 const canStack=Boolean(options?.stacked_goods_vouchers && groupVoucher?.trim() && !voucherPlanId)
 const appliedPlatformVoucher=canStack?platformVoucher.trim():''
 useEffect(()=>{if(!canStack)setPlatformVoucher('')},[canStack])
 useEffect(()=>{if(groupVoucher!==undefined)invalidate(true)},[groupVoucher,voucherPlanId])
 useEffect(()=>{
  if(!group)return
  invalidate(true)
  setEligibility(prior=>prior?{shippingVoucherProof:prior.shippingVoucherProof,
    shippingProofExpiresAt:prior.shippingProofExpiresAt}:null)
 },[shippingHoldId])
 const body=()=>{
  const target=addresses.find(row=>row.id===Number(address))
  if(!target)throw Error('Chọn địa chỉ nhận hàng đã lưu.')
  return {address_id:target.id,recipient_name:target.recipient_name,recipient_phone:target.recipient_phone,shipping_address:target.address,
   requested_delivery_date:arrival,external_dispatch_date:dispatch,external_tariffs:choices,delivery_type:'EXTERNAL',payment_method:'PAYOS',
   ...((groupVoucher??voucher).trim()?{voucher_code:(groupVoucher??voucher).trim()}:{}),...(ids?{cart_item_ids:ids}:{}),
   ...(group?{mixed_shop_id:group.shopId}:{}),...(voucherPlanId?{mixed_voucher_plan_id:voucherPlanId}:{}),
   ...(shippingHoldId?{shipping_voucher_hold_id:shippingHoldId}:{}),
   ...(appliedPlatformVoucher?{platform_voucher_code:appliedPlatformVoucher}:{})}
 }
 const ready=writable&&!group?.voucherConflict&&cartStatus==='ready'&&status==='ready'&&options?.payment_available&&options.shops.length>0&&options.shops.every(shop=>shop.eligible&&choices[shop.shop_id])&&!selection.error
 const reportQuote=group?.onQuote
 useEffect(()=>{
  const expiresAt=Date.parse(quote?.quote_expires_at)
  const priced=quote?.delivery_quote_token&&Number.isFinite(expiresAt)?{amount:Number(quote.total_amount),method:'PAYOS',expiresAt,
    goodsVoucher:quote.goods_vouchers?.find(voucher=>voucher.scope==='SHOP') ?? quote.goods_voucher,
    stackedPlatformVoucher:quote.goods_vouchers?.find(voucher=>voucher.scope==='PLATFORM')}:null
  reportQuote?.(ready&&(priced||eligibility)?{...priced,...eligibility}:null)
 },[quote,reportQuote,ready,eligibility])
 const fetchQuote=async event=>{
  event.preventDefault();if(inFlight.current||!ready)return
  inFlight.current=true;setBusy(true);setError('');setQuote(null);const request=generation.current
  try{
   const result=await api.externalOrderQuote(body())
   if(request!==generation.current)return
   const preview = result?.delivery_quote_token === null && Number.isSafeInteger(result?.pilot_amount_required_vnd)
     && result.pilot_amount_required_vnd > 0
   if(!result||result.eligible!==true||(!preview&&typeof result.delivery_quote_token!=='string')||!['total_amount','subtotal','delivery_fee','discount_amount'].every(key=>(typeof result[key]==='number'||typeof result[key]==='string'&&result[key].trim())&&Number.isSafeInteger(Number(result[key]))&&Number(result[key])>=0)||Number(result.total_amount)<=0||Number(result.subtotal)+Number(result.delivery_fee)-Number(result.discount_amount)!==Number(result.total_amount))throw Error('Báo giá chưa đầy đủ. Chưa thể tạo đơn.')
   if(result.minimum_payable_vnd!=null&&(!Number.isSafeInteger(result.minimum_payable_vnd)||(!preview&&Number(result.total_amount)<result.minimum_payable_vnd)))
    throw Error('Báo giá chưa đáp ứng giá trị thanh toán tối thiểu của đơn.')
   if(result.goods_vouchers!==undefined&&(!Array.isArray(result.goods_vouchers)||
      result.goods_vouchers.length!==2||result.goods_vouchers.some((voucher,index)=>
       voucher?.scope!==['SHOP','PLATFORM'][index]||typeof voucher?.code!=='string'||
       !Number.isSafeInteger(Number(voucher.discount_vnd))||Number(voucher.discount_vnd)<=0)||
      goodsVoucherTotal(result)!==Number(result.discount_amount)))
    throw Error('Báo giá thiếu thông tin các lớp voucher. Chưa thể tạo đơn.')
   if(group){
    const expiresAt=Date.parse(result.quote_expires_at)
    setEligibility(prior=>({
     ...prior,
     ...(result.mixed_voucher_proof?{voucherProof:result.mixed_voucher_proof,voucherProofExpiresAt:expiresAt}:{}),
     ...(result.shipping_voucher_proof?{shippingVoucherProof:result.shipping_voucher_proof,shippingProofExpiresAt:expiresAt}:{}),
    }))
   }
   setQuote(group?{...result,voucherForGroup:groupVoucher,voucherPlanId,shippingHoldId,appliedPlatformVoucher}:result)
  }catch(e){if(request===generation.current)setError(checkoutErrorMessage(e))}
  finally{inFlight.current=false;setBusy(false)}
 }
 const recover=async()=>{
  if(inFlight.current||!attemptRef.current)return
  inFlight.current=true;setBusy(true)
  try{const found=await api.checkoutRecovery(attemptRef.current.key);if(Number.isSafeInteger(found.order_id)&&found.order_id>0){if(group)group.onOrder(await api.order(found.order_id));persist(null);void refreshCart();if(!group)nav(`/orders/${found.order_id}/payment`)}else setError('Chưa thấy đơn của yêu cầu cũ. Giữ nguyên thông tin để gửi lại cùng mã; không tạo yêu cầu mới khi chưa rõ kết quả.')}
  catch{setError('Chưa tra cứu được yêu cầu cũ. Vui lòng thử lại sau.')}
  finally{inFlight.current=false;setBusy(false)}
 }
 const submit=async()=>{
  if(inFlight.current||!ready||!quote?.delivery_quote_token||(group&&(group.voucherBlocked||quote.voucherForGroup!==groupVoucher||quote.voucherPlanId!==voucherPlanId||quote.shippingHoldId!==shippingHoldId||quote.appliedPlatformVoucher!==appliedPlatformVoucher)))return
  if(group&&Date.parse(quote.quote_expires_at)<=Date.now()){setQuote(null);setError('Báo giá đã hết hạn. Hãy xem báo giá mới trước khi thử lại.');return}
  inFlight.current=true;setBusy(true);setError('');let retried=false
  try{
   const payload=body(),fingerprintHash=await checkoutFingerprint(payload),prior=attemptRef.current
   if(prior&&prior.fingerprintHash!==fingerprintHash){setError('Thông tin khác yêu cầu đang chờ. Tra cứu yêu cầu cũ trước khi đặt tiếp.');return}
   const pending=prior||{key:crypto.randomUUID(),accountId:user.id,fingerprintHash};retried=Boolean(prior);persist(pending)
   const result=await api.checkout({...payload,delivery_quote_token:quote.delivery_quote_token,expected_total:String(quote.total_amount)},pending.key)
   if(!Number.isSafeInteger(result?.id)||result.id<=0)throw Error('Chưa xác nhận được đơn đã tạo; hãy tra cứu yêu cầu.')
   if(group)group.onOrder(result);persist(null);void refreshCart();if(!group)nav(`/orders/${result.id}/payment`)
  }catch(e){
   const rejected=e.status>=400&&e.status<500&&![408,425,429].includes(e.status)
   if(rejected&&!retried)persist(null)
   const message=group&&!rejected&&attemptRef.current
    ? 'Chưa xác nhận được phản hồi đặt nhóm. Hãy tra cứu yêu cầu trước khi thử lại.'
    : checkoutErrorMessage(e)
   setError(message);if(['DELIVERY_QUOTE_CHANGED','CHECKOUT_TOTAL_CHANGED'].includes(e.message))setQuote(null);group?.onFailure(message)
  }finally{inFlight.current=false;setBusy(false)}
 }
 if(status==='unavailable'&&!attempt)return <Container className="page"><h1>Giao qua hãng chưa khả dụng</h1><p>Phương thức này chưa được mở cho tài khoản hoặc môi trường hiện tại.</p><Link to="/cart">Về giỏ hàng</Link></Container>
 return <Container className="page externalCheckout"><h1>Giao hàng qua hãng vận chuyển</h1><p>Seller tự đóng gói và đặt hãng. Thời gian giao là dự kiến; chưa tích hợp API hãng. Chỉ thanh toán trước qua payOS, chưa hỗ trợ COD hoặc ví cho kiện này.</p>
  <Link to="/cart">← Kiểm tra lại sản phẩm trong giỏ</Link>
  {error&&<p role="alert">{error}</p>}{selection.error&&<p role="alert">Danh sách sản phẩm chọn chưa hợp lệ.</p>}
  {status==='error'&&<button type="button" className="secondary" disabled={busy} onClick={()=>setReload(value=>value+1)}>Tải lại thông tin giao hàng</button>}
  {attempt&&<section aria-label="Tra cứu yêu cầu đặt hàng"><p>Có yêu cầu trước đó chưa xác nhận được kết quả.</p><button type="button" className="secondary" disabled={busy} onClick={recover}>Tra cứu đơn đã tạo</button></section>}
  {!writable&&<p>Hiện chỉ được xem, chưa mở đặt hàng qua hãng.</p>}{status==='loading'&&<p role="status">Đang tải tuyến giao…</p>}
  {status==='ready'&&!addresses.length&&<p>Chưa có địa chỉ nhận hàng. <Link to="/profile">Mở hồ sơ để thêm địa chỉ</Link>.</p>}
  <form onSubmit={fetchQuote}><fieldset disabled={busy||!writable}><label>Địa chỉ nhận hàng<select aria-label="Địa chỉ nhận hàng" value={address} onChange={e=>{invalidate();setAddress(e.target.value)}} required><option value="">Chọn địa chỉ</option>{addresses.map(row=><option key={row.id} value={row.id}>{row.recipient_name} · {maskPhone(row.recipient_phone)} · {row.address}, {row.city}</option>)}</select></label>
   <div className="externalCheckoutGrid"><label>Ngày Seller bàn giao dự kiến<input type="date" min={businessDate()} value={dispatch} onChange={e=>{invalidate();setDispatch(e.target.value)}} required/></label><label>Ngày nhận mong muốn<input type="date" min={dispatch||businessDate()} value={arrival} onChange={e=>{invalidate();setArrival(e.target.value)}} required/></label></div>
   {options?.shops.map(shop=><section className="dataCard" key={shop.shop_id}><h2>{shop.shop_name}</h2><ul>{shop.lines.map(line=><li key={line.cart_id}>{line.name} · {line.variant_name} × {line.quantity}</li>)}</ul>
    {!shop.eligible?<p role="alert">Có sản phẩm chưa hỗ trợ giao qua hãng. Chọn riêng các sản phẩm phù hợp trong giỏ.</p>:<label>Hãng và dịch vụ cho {shop.shop_name}<select aria-label={'Hãng và dịch vụ cho '+shop.shop_name} value={choices[shop.shop_id]||''} required onChange={e=>{invalidate();setChoices(previous=>({...previous,[shop.shop_id]:e.target.value}))}}><option value="">Chọn hãng/dịch vụ</option>{shop.tariffs.map(rate=><option key={rate.id} value={rate.id}>{rate.carrier} · {rate.service} · dự kiến {rate.eta_min_days}–{rate.eta_max_days} ngày sau bàn giao</option>)}</select></label>}
    {shop.eligible&&!shop.tariffs.length&&<p>Chưa có tuyến đang hiệu lực cho địa chỉ này.</p>}</section>)}
   {!group&&<label>Mã voucher<input value={voucher} maxLength={40} onChange={e=>{invalidate();setVoucher(e.target.value)}}/></label>}
   {canStack&&<label>Voucher toàn sàn cho nhóm này
    <input value={platformVoucher} maxLength={40} autoComplete="off" onChange={event=>{
      invalidate(true);setPlatformVoucher(event.target.value)
    }}/>
   </label>}
   {options&&!options.payment_available&&<p>Thanh toán trước chưa được mở cho tài khoản này.</p>}
   <button className="secondary" type="submit" disabled={!ready}>Xem báo giá</button>
  </fieldset></form>
  {quote&&<section className="dataCard" aria-label="Báo giá kiện ngoài"><h2>Kiểm tra báo giá</h2><dl><div><dt>Tiền hàng</dt><dd>{money(quote.subtotal)}</dd></div>
   {quote.shipping_voucher&&<><div><dt>Cước gốc</dt><dd>{money(quote.shipping_voucher.original_shipping_vnd)}</dd></div><div><dt>Giảm cước</dt><dd>{money(quote.shipping_voucher.shipping_discount_vnd)}</dd></div></>}
   <div><dt>{quote.shipping_voucher?'Cước thực trả':'Phí giao'}</dt><dd>{money(quote.delivery_fee)}</dd></div>
   {(quote.goods_vouchers ?? (quote.goods_voucher?[quote.goods_voucher]:[])).map(voucher=>
     <div key={voucher.scope}><dt>{voucher.scope==='SHOP'?'Voucher Shop':'Voucher tiền hàng toàn sàn'}{quote.goods_vouchers&&' ('+voucher.code+')'}</dt>
       <dd>{money(voucher.discount_vnd)}</dd></div>)}
   {Number(quote.discount_amount)>goodsVoucherTotal(quote)&&
     <div><dt>Giảm tiền hàng khác</dt><dd>{money(Number(quote.discount_amount)-goodsVoucherTotal(quote))}</dd></div>}<div><dt>Tổng thanh toán trước</dt><dd>{money(quote.total_amount)}</dd></div></dl>
   {quote.pilot_amount_required_vnd ? <p role="status">{exactPayosPilotNotice(quote.pilot_amount_required_vnd)}</p>
     : (quote.voucher_discount_adjusted || quote.minimum_payable_vnd > 1000) && <p role="status">{voucherMinimumNotice(quote, 'PAYOS')}</p>}
   <p>Chưa thanh toán. Tạo đơn sẽ giữ tồn kho để chờ xác minh tiền từ payOS.</p><button type="button" className="primary" disabled={!ready||busy||!quote.delivery_quote_token||group?.voucherBlocked} onClick={submit}>{group?'Tạo đơn nhóm trả trước':'Tạo đơn và sang thanh toán payOS'}</button></section>}
 </Container>
}
export default function ExternalCheckout({group}={}){const {user}=useStore();if(!user)return <main className="page"><Link to="/login">Đăng nhập để đặt hàng</Link></main>;if(user.role!=='CUSTOMER')return <main className="page">Chỉ Customer được tạo đơn mua.</main>;return <Content key={user.id} group={group}/>}
