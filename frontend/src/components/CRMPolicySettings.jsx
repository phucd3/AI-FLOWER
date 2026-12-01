import { useEffect, useState } from 'react'
import { api } from '../services/api'
import './crm-policy-settings.css'

const defaults = {
  RFM:{new_order_count:1,returning_order_count_min:2,loyal_order_count_min:5,loyal_window_days:180,vip_spend_min_vnd:5000000,vip_window_days:365,at_risk_days:90,inactive_days:180},
  LOYALTY:{earn_vnd:10000,earn_points:1,redeem_vnd:100,expiry_days:365,max_redeem_percent:10},
  SUPPORT:{response_minutes:{URGENT:30,HIGH:120,NORMAL:1440,LOW:2880},business_hours:{enabled:false,weekdays:[0,1,2,3,4],start:'09:00',end:'18:00',timezone:'Asia/Ho_Chi_Minh'}}
}
const titles={RFM:'Phân nhóm khách hàng (RFM)',LOYALTY:'Điểm thành viên',SUPPORT:'SLA chăm sóc'}
const inputs={RFM:[['new_order_count','Đơn để xếp khách mới'],['returning_order_count_min','Đơn để xếp quay lại'],['loyal_order_count_min','Đơn thân thiết trong kỳ'],['loyal_window_days','Cửa sổ thân thiết (ngày)'],['vip_spend_min_vnd','Ngưỡng VIP (VND)'],['vip_window_days','Cửa sổ VIP (ngày)'],['at_risk_days','Nguy cơ rời bỏ (ngày)'],['inactive_days','Không hoạt động (ngày)']],LOYALTY:[['earn_vnd','Tiền hàng để tích điểm (VND)'],['earn_points','Điểm nhận được'],['redeem_vnd','Giá trị giảm mỗi điểm (VND)'],['expiry_days','Hạn điểm (ngày)'],['max_redeem_percent','Tỷ lệ đổi tối đa (%)']]}

export default function CRMPolicySettings(){
  const [values,setValues]=useState(defaults); const [policies,setPolicies]=useState([]); const [preview,setPreview]=useState(null)
  const [busy,setBusy]=useState(false); const [error,setError]=useState(''); const [message,setMessage]=useState('')
  const [loyaltyApproval,setLoyaltyApproval]=useState(false)
  const refresh=async()=>{const result=await api.adminCRMPolicies();setPolicies(result.policies||[]);setLoyaltyApproval(result.loyalty_test_approval===true)}
  useEffect(()=>{refresh().catch(()=>setError('Không tải được chính sách CRM.'))},[])
  const update=(type,key,value)=>setValues(old=>({...old,[type]:{...old[type],[key]:Number(value)}}))
  const saveDraft=async type=>{setBusy(true);setError('');setMessage('');setPreview(null);try{const row=await api.createAdminCRMPolicyDraft({policy_type:type,policy_json:values[type]});setMessage(`Đã lưu bản nháp ${titles[type]} v${row.version}.`);await refresh()}catch(e){setError(e.message||'Không lưu được bản nháp.')}finally{setBusy(false)}}
  const loadPreview=async id=>{setBusy(true);setError('');try{setPreview(await api.previewAdminCRMPolicy(id))}catch(e){setError(e.message||'Không xem trước được.')}finally{setBusy(false)}}
  const confirm=async row=>{if(!window.confirm(`Xác nhận kích hoạt ${titles[row.policy_type]} phiên bản ${row.version}? Việc này áp dụng chính sách cho dữ liệu Commercial.`))return;setBusy(true);setError('');setMessage('');try{if(row.policy_type==='LOYALTY') await api.confirmLoyaltyPolicy(row.id); else await api.confirmAdminCRMPolicy(row.id);setMessage(`Đã xác nhận ${titles[row.policy_type]} v${row.version}.`);await refresh()}catch(e){setError(e.message||'Không xác nhận được chính sách.')}finally{setBusy(false)}}
  return <section className="crmPolicySettings"><header><span className="eyebrow">QUẢN TRỊ CRM</span><h3>Chính sách và phiên bản</h3><p>Thông số đề xuất được lưu dưới dạng DRAFT. Chỉ áp dụng sau khi Admin xem trước và xác nhận.</p></header>
    {error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
    {(['RFM','LOYALTY','SUPPORT']).map(type=><article key={type}><h4>{titles[type]}</h4><div className="crmPolicyInputs">{inputs[type]?.map(([key,label])=><label key={key}>{label}<input type="number" min="1" value={values[type][key]} onChange={e=>update(type,key,e.target.value)}/></label>)}
      {type==='SUPPORT'&&<><label className="crmPolicyCheckbox"><input type="checkbox" checked={values.SUPPORT.business_hours.enabled} onChange={e=>setValues(old=>({...old,SUPPORT:{...old.SUPPORT,business_hours:{...old.SUPPORT.business_hours,enabled:e.target.checked}}}))}/>Tính hạn theo giờ làm việc</label><label>Giờ bắt đầu<input type="time" value={values.SUPPORT.business_hours.start} onChange={e=>setValues(old=>({...old,SUPPORT:{...old.SUPPORT,business_hours:{...old.SUPPORT.business_hours,start:e.target.value}}}))}/></label><label>Giờ kết thúc<input type="time" value={values.SUPPORT.business_hours.end} onChange={e=>setValues(old=>({...old,SUPPORT:{...old.SUPPORT,business_hours:{...old.SUPPORT.business_hours,end:e.target.value}}}))}/></label><div className="crmPolicyWeekdays" aria-label="Ngày làm việc">{['T2','T3','T4','T5','T6','T7','CN'].map((day,index)=><label key={day}><input type="checkbox" checked={values.SUPPORT.business_hours.weekdays.includes(index)} onChange={e=>setValues(old=>{const weekdays=e.target.checked?[...old.SUPPORT.business_hours.weekdays,index]:old.SUPPORT.business_hours.weekdays.filter(value=>value!==index);return {...old,SUPPORT:{...old.SUPPORT,business_hours:{...old.SUPPORT.business_hours,weekdays}}}})}/>{day}</label>)}</div></>}
    </div>{type==='SUPPORT'&&<p>Khẩn cấp 30 phút · Cao 2 giờ · Bình thường 24 giờ · Thấp 48 giờ · Giờ VN</p>}{type==='LOYALTY'&&<p>{loyaltyApproval?'Chính sách được áp dụng trên TEST sau khi Admin xác thực.':'Chương trình điểm chưa mở phê duyệt trong môi trường này.'}</p>}<button type="button" disabled={busy} onClick={()=>saveDraft(type)}>Lưu phiên bản DRAFT</button>
      <div className="crmPolicyVersions">{policies.filter(row=>row.policy_type===type).map(row=><div key={row.id}><span>v{row.version} · {row.status==='APPROVED'?'Đang áp dụng':row.status==='RETIRED'?'Đã thay thế':'Bản nháp'}</span><div>{row.status==='DRAFT'&&type==='RFM'&&<button type="button" disabled={busy} onClick={()=>loadPreview(row.id)}>Xem trước nhóm</button>}{row.status==='DRAFT'&&(type!=='LOYALTY'||loyaltyApproval)&&<button type="button" disabled={busy} onClick={()=>confirm(row)}>Xác nhận kích hoạt</button>}</div></div>)}</div>
    </article>)}
    {preview&&<aside className="crmPolicyPreview"><strong>Xem trước v{preview.version} · chưa kích hoạt</strong><div>{Object.entries(preview.counts).map(([key,count])=><span key={key}>{({NEW:'Mới',RETURNING:'Quay lại',LOYAL:'Thân thiết',VIP:'VIP',AT_RISK:'Nguy cơ rời bỏ',INACTIVE:'Không hoạt động',POTENTIAL:'Tiềm năng'})[key]}: {count}</span>)}</div>{preview.sample?.length>0&&<ul>{preview.sample.map(row=><li key={row.customer_id}>{row.customer_name} · {row.orders} đơn · {row.segment}</li>)}</ul>}</aside>}
  </section>
}
