import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import {chromium} from 'playwright'
const [executablePath,origin='http://127.0.0.1:5239',out='output/marketplace-admin']=process.argv.slice(2)
assert(executablePath&&/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));await fs.mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath}),records=[],writes=[]
try{
 const page=await browser.newPage({viewport:{width:1366,height:768}}),errors=[]
 page.on('pageerror',e=>errors.push(e.message))
 const rows=Array.from({length:25},(_,i)=>({id:i+2,full_name:`Khách Thử ${i+1}`,role:'CUSTOMER',status:'ACTIVE',created_at:'2026-12-14T00:00:00',email:`test${i+1}@example.invalid`,revision:'a'.repeat(64),manageable:true}))
 let guarded=false,delayDetails=false
 await page.route('**/*',async route=>{
  const req=route.request(),u=new URL(req.url())
  if(u.origin!==origin)return route.fulfill({body:'',contentType:'text/css'})
  if(!u.pathname.startsWith('/api/'))return route.continue()
  const p=u.pathname.replace('/api/v1','')
  if(p==='/auth/me')return route.fulfill({json:{id:1,full_name:'Admin TEST',role:'ADMIN'}})
  if(p==='/storefront-mode')return route.fulfill({json:{demo_read_only:false,operations:{operational_guard:guarded}}})
  if(p==='/admin/finance/approval-policy')return route.fulfill({json:{single_admin:true,limit_vnd:100000000}})
  if(p==='/admin/finance/confirmation'){assert.equal(req.postDataJSON().password,'TEST fixture only');return route.fulfill({json:{confirmation:'TEST signed contract handled in backend suite'}})}
  if(p==='/admin/accounts'){
   const q=u.searchParams.get('q')||'',pageNumber=Number(u.searchParams.get('page')||1),size=20
   const filtered=rows.filter(r=>r.full_name.includes(q));return route.fulfill({json:{items:filtered.slice((pageNumber-1)*size,pageNumber*size),total:filtered.length,page:pageNumber,page_size:size}})
  }
  if(delayDetails&&p==='/admin/accounts/2')await new Promise(r=>setTimeout(r,350))
  if(p==='/notifications/inbox'){const page=Number(u.searchParams.get('page')||1);const notices=Array.from({length:35},(_,i)=>({id:i+1,title:'Thông báo TEST '+(i+1),body:'Nội dung tổng hợp',created_at:'2026-12-14T00:00:00',read_at:null}));return route.fulfill({json:{items:notices.slice((page-1)*25,page*25),page,page_size:25,total:35,unread:35}})}
  if(/^\/notifications\/inbox\/\d+\/read$/.test(p))return route.fulfill({json:{id:Number(p.split('/')[3]),read_at:'2026-12-14T01:00:00'}})
  if(/^\/admin\/accounts\/\d+$/.test(p))return route.fulfill({json:{...rows.find(r=>r.id===Number(p.split('/').at(-1))),activity:[],activity_scope:'Nhật ký TEST'}})
  if(p.endsWith('/actions')){const body=req.postDataJSON();writes.push({p,body});assert(body.idempotency_key&&body.reason.length>=5);const r=rows.find(r=>r.id===Number(p.split('/')[3]));r.status=body.action==='LOCK'?'LOCKED':'ACTIVE';return route.fulfill({json:r})}
  if(p==='/admin/notifications'){const body=req.postDataJSON();writes.push({p,body});return route.fulfill({json:{count:body.recipient_ids?.length||25,channel:'IN_APP'}})}
  if(p==='/admin/operations/inbox')return route.fulfill({json:{items:[{parcel_id:71,order_id:31,order_code:'TEST-31',shop:'Shop TEST',customer_id:2,flags:['CONFIRMATION_PENDING'],has_job:false,due_status:'UNKNOWN'}],total:1,page:1,page_size:20}})
  if(req.method()!=='GET')throw Error('Unexpected mutation '+p)
  return route.fulfill({json:p==='/cart'?{items:[]}:[]})
 })
 await page.goto(origin+'/e2e/admin-accounts-harness.html')
 await page.getByRole('button',{name:'Xem hồ sơ #2',exact:true}).waitFor()
 assert.equal(await page.locator('.accountWorkspace').first().locator('.accountRows article').count(),20)
 await page.getByRole('navigation',{name:'Trang tài khoản'}).getByRole('button',{name:'Trang sau'}).click()
 await page.getByRole('button',{name:'Xem hồ sơ #26',exact:true}).waitFor()
 assert.equal(await page.locator('.accountWorkspace').first().locator('.accountRows article').count(),5)
 await page.getByLabel('Tìm họ tên hoặc email').fill('Khách Thử 1')
 await page.getByRole('button',{name:'Xem hồ sơ #2',exact:true}).waitFor()
 await page.getByRole('button',{name:'Xem hồ sơ #2',exact:true}).click()
 await page.getByLabel('Lý do',{exact:true}).fill('Owner kiểm tra khóa tài khoản TEST')
 await page.getByRole('button',{name:'Khóa tài khoản',exact:true}).click()
 const dialog=page.getByRole('dialog',{name:'Xác nhận thao tác quản trị'})
 await dialog.waitFor();await dialog.getByText('Khóa tài khoản · Tài khoản #2',{exact:true}).waitFor()
 assert.equal(writes.length,0,'Opening confirmation must not submit the operation')
 await dialog.getByLabel('Mật khẩu Admin').fill('TEST fixture only')
 await dialog.getByRole('button',{name:'Xác nhận thao tác'}).click()
 await page.getByRole('button',{name:'Mở lại tài khoản',exact:true}).waitFor()
 assert.equal(writes.filter(r=>r.p.endsWith('/actions')).length,1)
 await page.getByRole('button',{name:'Xem đơn',exact:true}).click();assert.equal(await page.locator('#action').textContent(),'ORDER:31')
 await page.getByLabel('Tìm họ tên hoặc email').fill('')
 await page.getByRole('button',{name:'Xem hồ sơ #3',exact:true}).waitFor()
 delayDetails=true
 await page.getByRole('button',{name:'Xem hồ sơ #2',exact:true}).click()
 await page.getByRole('button',{name:'Xem hồ sơ #3',exact:true}).click()
 await page.getByRole('heading',{name:'Khách Thử 2 · #3',exact:true}).waitFor()
 await page.waitForTimeout(450)
 assert.equal(await page.getByRole('region',{name:'Hồ sơ tài khoản'}).locator('h4').first().textContent(),'Khách Thử 2 · #3')
 delayDetails=false
 await page.getByRole('button',{name:'Liên hệ qua hồ sơ'}).click()
 await page.getByRole('heading',{name:'Khách Thử 1 · #2',exact:true}).waitFor()
 const inbox=page.getByRole('region',{name:'Thông báo từ quản trị'})
 assert.equal(await inbox.locator('.accountRows article').count(),25)
 await inbox.getByRole('navigation',{name:'Trang thông báo'}).getByRole('button',{name:'Trang sau'}).click()
 await inbox.getByText('Thông báo TEST 35',{exact:true}).waitFor()
 assert.equal(await inbox.locator('.accountRows article').count(),10)
 await page.getByText('Thông báo cho nhóm tài khoản',{exact:true}).click()
 await page.getByLabel('Tiêu đề nhóm').fill('Thông báo TEST')
 await page.getByLabel('Nội dung nhóm').fill('Nội dung thử nghiệm gửi đúng vai trò')
 await page.getByLabel('Lý do gửi nhóm').fill('Owner nghiệm thu thông báo TEST')
 await page.getByRole('button',{name:'Gửi cho nhóm đã chọn'}).click()
 await dialog.waitFor();await dialog.getByText('Gửi thông báo trong ứng dụng · Nhóm CUSTOMER',{exact:true}).waitFor()
 await dialog.getByText('Nội dung thử nghiệm gửi đúng vai trò',{exact:true}).waitFor()
 assert.equal(writes.filter(r=>r.p==='/admin/notifications').length,0)
 await dialog.getByLabel('Mật khẩu Admin').fill('TEST fixture only')
 await dialog.getByRole('button',{name:'Xác nhận thao tác'}).click()
 await page.getByText('Đã gửi thông báo trong ứng dụng cho 25 tài khoản.',{exact:true}).waitFor()
 for(const [width,height] of [[1920,1080],[1366,768],[1024,768],[768,1024],[390,844],[360,800]]){
  await page.setViewportSize({width,height});const geometry=await page.evaluate(()=>({width:innerWidth,document:document.documentElement.scrollWidth}));assert(geometry.document<=width+1);records.push({width,height,...geometry})
 }
 assert.deepEqual(errors,[])
 await page.screenshot({path:path.join(out,'admin-360.png'),fullPage:true})
 await fs.writeFile(path.join(out,'results.json'),JSON.stringify({scope:'Synthetic API/browser only; backend contracts separately tested',records,writes,errors},null,2))
 console.log('PASS Admin pagination/search/profile/action/group notice/pre-job inbox and six viewports')
}finally{await browser.close()}
