import assert from 'node:assert/strict'
import {chromium} from 'playwright'
import fs from 'node:fs/promises'
const [executablePath,origin,out]=process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));await fs.mkdir(out,{recursive:true})
const registry={version:'VN-19-2025',checksum:'a'.repeat(64),items:Object.entries({
 '01':'Hà Nội','04':'Cao Bằng','08':'Tuyên Quang','11':'Điện Biên','12':'Lai Châu','14':'Sơn La','15':'Lào Cai','19':'Thái Nguyên','20':'Lạng Sơn','22':'Quảng Ninh','24':'Bắc Ninh','25':'Phú Thọ','31':'Hải Phòng','33':'Hưng Yên','37':'Ninh Bình','38':'Thanh Hóa','40':'Nghệ An','42':'Hà Tĩnh','44':'Quảng Trị','46':'Huế','48':'Đà Nẵng','51':'Quảng Ngãi','52':'Gia Lai','56':'Khánh Hòa','66':'Đắk Lắk','68':'Lâm Đồng','75':'Đồng Nai','79':'Hồ Chí Minh','80':'Tây Ninh','82':'Đồng Tháp','86':'Vĩnh Long','91':'An Giang','92':'Cần Thơ','96':'Cà Mau'
}).map(([code,name])=>({code,name}))}
const browser=await chromium.launch({executablePath}),writes=[],errors=[],consoleErrors=[],cases=[]
try{
 const page=await browser.newPage({viewport:{width:390,height:844}});let rows=[],guard=false,mode='normal',failed=false
 page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')consoleErrors.push(m.text())})
 await page.route('**/*',route=>{
  const r=route.request(),u=new URL(r.url())
  if(u.origin!==origin)return route.abort()
  if(!u.pathname.startsWith('/api/'))return route.continue()
  if(u.pathname.endsWith('/auth/me'))return route.fulfill({json:{id:3,role:'SELLER',full_name:'Seller TEST'}})
  if(u.pathname.endsWith('/storefront-mode'))return route.fulfill({json:{demo_read_only:false,operations:{operational_guard:guard}}})
  if(u.pathname.endsWith('/external-shipping/regions'))return mode==='unsupported'?route.fulfill({status:404,json:{detail:'Not Found'}}):route.fulfill({json:registry})
  if(u.pathname.endsWith('/external-tariffs')&&r.method()==='GET')return route.fulfill({json:mode==='null'?null:{items:rows,total:rows.length,page:1,page_size:25,checkout_enabled:false}})
  if(u.pathname.endsWith('/external-tariffs')&&r.method()==='POST'){
   const body=r.postDataJSON();writes.push({path:u.pathname,body})
   if(!failed){failed=true;return route.fulfill({status:500,json:{detail:'Lỗi TEST có chủ đích; chưa rõ kết quả.'}})}
   const now=new Date().toISOString();rows=[{...body,id:'1'.repeat(32),revision:'b'.repeat(64),shop_id:1,starts_at:now,created_at:now,retired_at:null}]
   return route.fulfill({json:rows[0]})
  }
  if(u.pathname.endsWith('/external-tariff-preview')){
   const body=r.postDataJSON();writes.push({path:u.pathname,body});assert.deepEqual(Object.keys(body).sort(),['items','tariff_id'])
   return route.fulfill({json:{fee_vnd:60000,billable_g:4000,volumetric_g:4000,geometry:{mass_g:800},as_of:new Date().toISOString(),checkout_eligible:false,payment_authorized:false,carrier_api_integrated:false}})
  }
  if(u.pathname.endsWith('/retire')){
   const body=r.postDataJSON();writes.push({path:u.pathname,body});assert.equal(body.expected_revision,'b'.repeat(64));rows=[{...rows[0],retired_at:new Date().toISOString(),revision:'c'.repeat(64)}];return route.fulfill({json:rows[0]})
  }
  assert.equal(r.method(),'GET','Unrelated writes forbidden in browser harness');return route.fulfill({json:[]})
 })
 await page.goto(origin+'/e2e/external-tariffs-harness.html')
 await page.getByText('Chưa cấu hình tuyến vận chuyển ngoài.',{exact:true}).waitFor();assert.equal(writes.length,0)
 await page.getByText('Thêm phiên bản biểu phí',{exact:true}).click()
 await page.getByLabel('Tỉnh/thành xuất phát',{exact:true}).selectOption('01');await page.getByLabel('Tỉnh/thành nhận',{exact:true}).selectOption('79')
 const values={'Khối lượng đã gồm trong phí gốc (g)':'1000','Bước khối lượng tính thêm (g)':'500','Khối lượng tính cước tối đa (g)':'20000','Hệ số quy đổi (cm³/kg)':'6000','Chiều dài kiện tối đa (mm)':'1000','Chiều rộng kiện tối đa (mm)':'1000','Chiều cao kiện tối đa (mm)':'1000','Phí gốc (đ)':'30000','Phí mỗi bước thêm (đ)':'5000','Giao dự kiến sớm nhất (ngày)':'2','Giao dự kiến muộn nhất (ngày)':'4'}
 for(const [label,value] of Object.entries(values))await page.getByLabel(label,{exact:true}).fill(value)
 const end=new Date(Date.now()+30*86400000+7*3600000).toISOString().slice(0,16)
 await page.getByLabel('Kết thúc (giờ Việt Nam)',{exact:true}).fill(end);await page.getByLabel('Lý do cấu hình',{exact:true}).fill('Biểu phí tổng hợp TEST')
 for(const [width,height] of [[1920,1080],[1366,768],[1024,768],[768,1024],[390,844],[360,800]]){
  await page.setViewportSize({width,height});const bounds=await page.evaluate(()=>({viewport:innerWidth,document:document.documentElement.scrollWidth,checkbox:document.querySelector('input[type=checkbox]').getBoundingClientRect().width}));assert(bounds.document<=width+1);assert(bounds.checkbox>=15&&bounds.checkbox<=24);cases.push({width,height,...bounds})
 }
 await page.screenshot({path:out+'/form-360.png',fullPage:true})
 await page.getByRole('button',{name:'Lưu phiên bản biểu phí',exact:true}).click();await page.getByRole('alert').filter({hasText:'Lỗi TEST có chủ đích'}).waitFor()
 await page.getByRole('button',{name:'Lưu phiên bản biểu phí',exact:true}).click();await page.getByText('Hà Nội → Hồ Chí Minh',{exact:true}).waitFor()
 assert.equal(writes.length,2);assert.equal(writes[0].body.idempotency_key,writes[1].body.idempotency_key)
 assert.equal(writes[1].body.starts_at,null);assert.equal(writes[1].body.base_fee_vnd,30000);assert.equal(writes[1].body.ends_at,new Date(end+':00+07:00').toISOString())
 await page.getByLabel('Biểu phí thử',{exact:true}).selectOption('1'.repeat(32));await page.getByLabel('SKU cần tính',{exact:true}).selectOption('7')
 await page.getByRole('button',{name:'Ước tính phí giao',exact:true}).click();await page.getByText('Ước tính do Seller cấu hình:',{exact:false}).waitFor()
 assert.equal(writes.length,3);await page.getByLabel('Số lượng đóng gói',{exact:true}).fill('2');assert.equal(await page.getByText('Ước tính do Seller cấu hình:',{exact:false}).count(),0)
 await page.getByRole('button',{name:'Dừng biểu phí EXPRESS',exact:true}).click();await page.getByLabel('Lý do dừng',{exact:true}).fill('Seller dừng phí TEST')
 await page.getByRole('button',{name:'Xác nhận dừng biểu phí',exact:true}).click();await page.getByText('Đã dừng',{exact:false}).waitFor();assert.equal(writes.length,4)
 guard=true;await page.reload();await page.getByText('Chỉ xem biểu phí; thao tác cấu hình chưa được mở.',{exact:true}).waitFor();await page.getByText('Thêm phiên bản biểu phí',{exact:true}).click();assert(await page.getByRole('button',{name:'Lưu phiên bản biểu phí',exact:true}).isDisabled());assert.equal(writes.length,4)
 guard=false;mode='null';await page.reload();await page.getByRole('alert').filter({hasText:'Chưa đọc được biểu phí mới nhất.'}).waitFor();assert.equal(await page.getByText('Thêm phiên bản biểu phí',{exact:true}).count(),0)
 assert.deepEqual(errors,[]);assert.equal(consoleErrors.length,1);assert.match(consoleErrors[0],/500/)
 mode='unsupported';await page.reload();await page.waitForTimeout(400);assert.equal(await page.getByRole('region',{name:'Biểu phí hãng vận chuyển'}).count(),0);assert.equal(writes.length,4)
 assert.equal(consoleErrors.length,2);assert.match(consoleErrors[1],/404/)
 await fs.writeFile(out+'/results.json',JSON.stringify({scope:'Actual Chrome component with synthetic loopback API; real Backend/PG verified separately',cases,writes,errors,expectedConsoleErrors:consoleErrors,staleEstimateInvalidated:true,guarded:true,malformedResponse:true},null,2))
  console.log('PASS External tariff browser six widths, stable-key retry, explicit preview/retire, stale estimate, read-only, unsupported and malformed API')
}finally{await browser.close()}
