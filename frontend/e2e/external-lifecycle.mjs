import assert from 'node:assert/strict'
import {chromium} from 'playwright'
import fs from 'node:fs/promises'
const [executablePath,origin,out]=process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));await fs.mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath}),errors=[],consoleErrors=[],writes=[],cases=[]
const steps={CONFIRM:['CONFIRMED','Shop đã xác nhận',['PREPARE']],PREPARE:['PREPARING','Shop đang chuẩn bị',['PACK']],
 PACK:['PACKED','Đã đóng gói',['HANDOFF']],HANDOFF:['IN_TRANSIT','Shop báo đã bàn giao hãng',['REPORT_DELIVERED','REPORT_FAILED','REPORT_RETURNED']],
 REPORT_DELIVERED:['DELIVERY_REPORTED','Shop báo đã giao · chờ bạn xác nhận',['REPORT_FAILED','REPORT_RETURNED']],
 RECEIVE:['RECEIVED','Khách đã xác nhận nhận hàng',['DISPUTE']],DISPUTE:['DISPUTED','Có tranh chấp · chờ xử lý',[]]}
let model,bad=false,unsupported=false,unknown=false,failed=false,readonly=false,role='SELLER'
function reset(){model={parcel_id:1,revision:0,state:'AWAITING_CONFIRMATION',label:'Chờ Shop xác nhận',carrier:'GHTK',service:'EXPRESS',freight_vnd:60000,
 tracking_code:null,dispatch_date:'2026-12-16',arrives_from:'2026-12-18',arrives_to:'2026-12-20',actions:['CONFIRM'],events:[],receipt_lines:[{order_item_id:11,quantity:2}],handoff_event_id:null}}
try{
 const page=await browser.newPage({viewport:{width:390,height:844},timezoneId:'Asia/Bangkok'})
 page.on('pageerror',error=>errors.push(error.message));page.on('console',m=>{if(m.type()==='error')consoleErrors.push(m.text())})
 await page.route('**/*',route=>{
  const request=route.request(),url=new URL(request.url());if(url.origin!==origin)return route.abort()
  if(!url.pathname.startsWith('/api/'))return route.continue()
  const path=url.pathname.replace('/api/v1','')
  if(path==='/storefront-mode')return route.fulfill({json:{demo_read_only:false,operations:{operational_guard:false}}})
  if(path==='/auth/me')return route.fulfill({json:{id:2,role:'CUSTOMER',status:'ACTIVE',full_name:'Khách TEST'}})
  if(path==='/products')return route.fulfill({json:[]})
  if(path==='/cart')return route.fulfill({json:{items:[]}})
  if(path==='/notifications/inbox'&&request.method()==='GET')return route.fulfill({json:{items:[{id:7,title:'Cập nhật kiện #1',body:'Shop đã xác nhận kiện TEST.',created_at:'2026-12-15T03:00:00',read_at:null}],total:1,page:1,page_size:25,unread:1}})
  if(path==='/orders/external/parcels/1'&&request.method()==='GET')return route.fulfill({status:unsupported?404:200,json:unsupported?{detail:'TEST chưa hỗ trợ'}:bad===true?null:{...model,business_write_allowed:!readonly,actor_role:role,...(bad||{})}})
  if(path==='/orders/external/parcels/1/events'&&request.method()==='POST'){
   const body=request.postDataJSON();writes.push(body)
   if(unknown&&!failed){failed=true;return route.fulfill({status:500,json:{detail:'TEST mất phản hồi có chủ đích'}})}
   assert.equal(body.expected_revision,model.revision);assert.equal(body.reason,'Kiểm tra kiện tổng hợp TEST')
   const [state,label,actions]=steps[body.action];model={...model,revision:model.revision+1,state,label,actions}
   if(body.action==='HANDOFF'){assert.equal(body.carrier,'GHTK');assert.equal(body.tracking_code,'GHTK-TEST123');model.tracking_code=body.tracking_code;model.handoff_event_id=model.revision}
   if(body.action==='RECEIVE'){assert.equal(body.handoff_event_id,4);assert.deepEqual(body.receipt_lines,[{order_item_id:11,quantity:2}])}
   model.events.push({id:model.revision,label,reason:body.reason,state,action:body.action,created_at:'2026-12-15T03:00:00Z'})
   return route.fulfill({json:{event_id:model.revision,shipment:{...model,business_write_allowed:!readonly,actor_role:role},replayed:false}})
  }
  throw new Error(`Unexpected request ${request.method()} ${path}`)
 })
 reset();await page.goto(origin+'/e2e/external-lifecycle-harness.html?role=SELLER')
 await page.getByText('Chờ Shop xác nhận',{exact:true}).waitFor();assert.equal(writes.length,0)
 for(const action of ['CONFIRM','PREPARE','PACK','HANDOFF','REPORT_DELIVERED']){
  await page.getByLabel('Thao tác',{exact:true}).selectOption(action)
  await page.getByLabel('Ghi chú',{exact:true}).fill('Kiểm tra kiện tổng hợp TEST')
  if(action==='HANDOFF'){
   await page.getByLabel('Mã vận đơn (GHTK)',{exact:true}).fill('xx')
   const count=writes.length;await page.getByRole('button',{name:'Bàn giao hãng',exact:true}).click();await page.getByRole('alert').waitFor();assert.equal(writes.length,count)
   await page.getByLabel('Mã vận đơn (GHTK)',{exact:true}).fill('GHTK-TEST123')
  }
  if(action==='PREPARE')unknown=true
  const button=page.getByRole('button',{name:({CONFIRM:'Xác nhận đơn',PREPARE:'Bắt đầu chuẩn bị',PACK:'Đã đóng gói',HANDOFF:'Bàn giao hãng',REPORT_DELIVERED:'Báo hãng đã giao'})[action],exact:true})
  await button.click()
  if(action==='PREPARE'){
   await page.getByText('Kết quả chưa xác định.',{exact:false}).waitFor();const count=writes.length
   await page.getByRole('button',{name:'Thử lại cùng yêu cầu',exact:true}).click();assert.deepEqual(writes[count-1],writes[count]);unknown=false
  }
  await page.getByText('Đã ghi nhận cập nhật kiện.',{exact:true}).waitFor()
 }
 cases.push('Seller confirm/prepare/pack/handoff/report, invalid tracking rejected without POST, same-body manual retry after500')
 for(const width of [1920,1366,1024,768,390,360]){
  await page.setViewportSize({width,height:900});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
  await page.screenshot({path:`${out}/seller-${width}.png`,fullPage:true})
 }
 role='CUSTOMER';model.actions=['RECEIVE','DISPUTE'];await page.goto(origin+'/e2e/external-lifecycle-harness.html?role=CUSTOMER')
 await page.getByLabel('Thao tác',{exact:true}).selectOption('RECEIVE');await page.getByLabel('Ghi chú',{exact:true}).fill('Kiểm tra kiện tổng hợp TEST')
 const count=writes.length;await page.getByRole('button',{name:'Xác nhận đã nhận đủ hàng',exact:true}).click();await page.getByRole('alert').waitFor();assert.equal(writes.length,count)
 await page.getByLabel('Đã nhận đủ 2 × Hộp hoa sáp TEST · Mẫu đỏ',{exact:true}).check()
 for(const width of [1920,1366,1024,768,390,360]){
  await page.setViewportSize({width,height:900});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
  await page.screenshot({path:`${out}/customer-${width}.png`,fullPage:true})
 }
 await page.getByRole('button',{name:'Xác nhận đã nhận đủ hàng',exact:true}).click();await page.getByText('Đã ghi nhận cập nhật kiện.',{exact:true}).waitFor()
 await page.getByLabel('Thao tác',{exact:true}).selectOption('DISPUTE');await page.getByLabel('Ghi chú',{exact:true}).fill('Kiểm tra kiện tổng hợp TEST')
 await page.getByRole('button',{name:'Mở tranh chấp',exact:true}).click();await page.getByText('Có tranh chấp · chờ xử lý',{exact:true}).first().waitFor()
 cases.push('Customer exact-line receipt requires explicit checkbox, dispute, both roles six viewport widths')
 model.actions=['RECEIVE'];readonly=true;await page.reload();await page.getByText('Hệ thống đang chỉ xem; không thể ghi cập nhật kiện.',{exact:true}).waitFor();assert.equal(await page.getByLabel('Thao tác',{exact:true}).count(),0);readonly=false
 cases.push('Readonly projection disables every write control')
 role='SELLER';model={...model,revision:3,state:'PACKED',label:'Đã đóng gói',tracking_code:null,handoff_event_id:null,events:model.events.slice(0,3),actions:[],handoff_blocked_reason:'Chưa đủ chứng từ xuất kho TEST; chưa thể bàn giao hãng.'}
 const beforeBlocked=writes.length
 await page.goto(origin+'/e2e/external-lifecycle-harness.html?role=SELLER')
 await page.getByText('Chứng từ xuất kho chưa sẵn sàng. Chưa thể bàn giao hãng; vui lòng liên hệ quản trị viên.',{exact:true}).waitFor()
 assert.equal(await page.getByLabel('Thao tác',{exact:true}).count(),0);assert.equal(writes.length,beforeBlocked)
 await page.screenshot({path:`${out}/handoff-blocked-360.png`,fullPage:true})
 cases.push('Missing immutable stock-proof prerequisite hides handoff and explains why without POST')
 role='CUSTOMER';model={...model,revision:4,state:'IN_TRANSIT',label:'Shop báo đã bàn giao hãng',tracking_code:'GHTK-TEST123',handoff_event_id:4,events:[...model.events,{id:4,label:'Shop báo đã bàn giao hãng',reason:'Kiện TEST thiếu chứng từ xuất kho',created_at:'2026-12-15T03:00:00Z'}],actions:['DISPUTE'],handoff_blocked_reason:null,receipt_blocked_reason:'Chứng từ bàn giao TEST chưa đầy đủ; cần đối soát trước khi xác nhận nhận hàng.'}
 await page.goto(origin+'/e2e/external-lifecycle-harness.html?role=CUSTOMER')
 await page.getByText('Chứng từ bàn giao TEST chưa đầy đủ; cần đối soát trước khi xác nhận nhận hàng.',{exact:true}).waitFor()
 assert.equal(await page.getByRole('option',{name:'Xác nhận đã nhận đủ hàng',exact:true}).count(),0)
 assert.equal(writes.length,beforeBlocked)
 cases.push('Older unproven handoff stays readable with dispute available and receipt blocked')
 for(const shape of [true,{tracking_code:{}},{handoff_blocked_reason:{}},{receipt_blocked_reason:{}}]){
  bad=shape;await page.reload();await page.getByRole('alert').waitFor();assert.equal(await page.getByLabel('Thao tác',{exact:true}).count(),0)
 }
 bad=false;unsupported=true;await page.reload();await page.getByRole('alert').waitFor();assert.equal(await page.getByLabel('Thao tác',{exact:true}).count(),0)
 cases.push('Malformed and unsupported404 fail closed')
 unsupported=false;const beforeInbox=writes.length
 await page.goto(origin+'/e2e/external-lifecycle-harness.html?inbox=1&role=CUSTOMER')
 await page.getByRole('heading',{name:'Thông báo tài khoản và đơn hàng',exact:true}).waitFor()
 await page.getByText(/10:00:00.*15\/12\/2026/).waitFor()
 assert.equal(writes.length,beforeInbox)
 await page.screenshot({path:`${out}/inbox-360.png`,fullPage:true})
 cases.push('Actual shared inbox renders UTC-naive notice at10:00ICT, not03:00 local; no automatic mark-read')
 assert.deepEqual(errors,[]);assert(consoleErrors.every(text=>/500|404/.test(text)),JSON.stringify(consoleErrors))
 await fs.writeFile(out+'/results.json',JSON.stringify({recorded_at:new Date().toISOString(),status:'PASS',scope:'Real shared component, synthetic Backend; no real payment/carrier or online-LIVE acceptance',browser:browser.version(),executablePath,cases,writes,errors,expectedConsole:consoleErrors},null,2))
 console.log(JSON.stringify({status:'PASS',out,cases:cases.length,writes:writes.length}))
}finally{await browser.close()}
