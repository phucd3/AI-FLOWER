import assert from 'node:assert/strict'
import {chromium} from 'playwright'
import fs from 'node:fs/promises'
const [executablePath,origin,out]=process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));await fs.mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath}),writes=[],errors=[],cases=[]
try{
 const page=await browser.newPage({viewport:{width:390,height:844}})
 page.on('pageerror',e=>errors.push(e.message))
 let mode='ready',guard=false,saved=false
 await page.route('**/*',route=>{
  const req=route.request(),u=new URL(req.url())
  if(u.origin!==origin)return route.abort()
  if(!u.pathname.startsWith('/api/'))return route.continue()
  if(u.pathname.endsWith('/auth/me'))return route.fulfill({json:{id:3,role:'SELLER',full_name:'Seller TEST'}})
  if(u.pathname.endsWith('/storefront-mode'))return route.fulfill({json:{demo_read_only:false,operations:{operational_guard:guard}}})
  if(u.pathname.includes('/availability/')){
   const day=u.pathname.split('/').at(-1)
   if(req.method()==='PUT'){
    const body=req.postDataJSON();writes.push(body)
    if(mode==='conflict')return route.fulfill({status:409,json:{detail:'TEST optimistic conflict'}})
    saved=true;return route.fulfill({json:{variant_id:7,current_sale_mode:'PRE_ORDER',sale_mode:null,date:day,exists:true,capacity:body.capacity,reserved_quantity:0,is_closed:body.is_closed,revision:'b'.repeat(64)}})
   }
   if(mode==='null')return route.fulfill({json:null})
   return route.fulfill({json:{variant_id:7,current_sale_mode:mode==='changed-mode'?'MADE_TO_ORDER':'PRE_ORDER',sale_mode:null,date:day,exists:saved,capacity:saved?4:null,reserved_quantity:0,is_closed:false,revision:(saved?'b':'a').repeat(64)}})
  }
  assert.equal(req.method(),'GET','No unrelated write allowed')
  return route.fulfill({json:[]})
 })
 await page.goto(origin+'/e2e/inventory-calendar-harness.html')
 await page.getByText('Chưa có lịch ngày · Đã giữ: 0',{exact:true}).waitFor()
 assert.equal(writes.length,0)
 assert.equal(await page.getByLabel('Công suất nhận trong ngày').inputValue(),'5')
 await page.getByLabel('Công suất nhận trong ngày').fill('4')
 await page.getByLabel('Lý do cập nhật công suất').fill('Shop cấu hình ngày giao TEST')
 mode='conflict'
 await page.getByRole('button',{name:'Lưu công suất ngày',exact:true}).click()
 await page.getByRole('alert').filter({hasText:'Lịch hoặc số đã giữ vừa thay đổi'}).waitFor()
 await page.getByRole('button',{name:'Lưu công suất ngày',exact:true}).click()
 assert.equal(writes.length,2);assert.equal(writes[0].idempotency_key,writes[1].idempotency_key)
 mode='ready';await page.getByRole('button',{name:'Lưu công suất ngày',exact:true}).click()
 await page.getByText('Đã lưu công suất và nhật ký thay đổi.',{exact:true}).waitFor()
 assert.equal(writes.length,3);assert.equal(writes[2].idempotency_key,writes[0].idempotency_key)
 for(const [width,height] of [[1920,1080],[1366,768],[1024,768],[768,1024],[390,844],[360,800]]){
  await page.setViewportSize({width,height});const bounds=await page.evaluate(()=>({width:innerWidth,document:document.documentElement.scrollWidth,checkbox:document.querySelector('input[type=checkbox]').getBoundingClientRect().width}))
  assert(bounds.document<=width+1);assert(bounds.checkbox>=15&&bounds.checkbox<=24);cases.push({width,height,...bounds})
 }
 await page.screenshot({path:out+'/calendar-360.png',fullPage:true})
 guard=true;await page.reload();await page.getByText('Môi trường đang chỉ xem, chưa mở thay đổi công suất.',{exact:true}).waitFor()
 assert(await page.getByLabel('Công suất nhận trong ngày').isDisabled());assert.equal(writes.length,3)
 guard=false;mode='changed-mode';await page.reload();await page.getByText('SKU đã đổi hình thức bán. Tải lại danh sách sản phẩm trước khi xác nhận công suất.',{exact:true}).waitFor()
 assert(await page.getByLabel('Công suất nhận trong ngày').isDisabled());assert.equal(writes.length,3)
 mode='null';await page.reload();await page.getByRole('alert').filter({hasText:'Chưa đọc được công suất'}).waitFor()
 assert.equal(await page.getByRole('button',{name:'Lưu công suất ngày'}).count(),0)
 assert.deepEqual(errors,[])
 await fs.writeFile(out+'/results.json',JSON.stringify({scope:'Loopback browser with synthetic API, Backend/PG tested separately',cases,writes,errors,readOnlyGuard:true,staleModeGuard:true,malformedResponse:true},null,2))
 console.log('PASS Calendar six widths, explicit write, idempotent retry, conflict, guard and malformed API')
}finally{await browser.close()}
