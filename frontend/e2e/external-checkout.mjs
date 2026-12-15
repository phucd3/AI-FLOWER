import assert from 'node:assert/strict'
import {chromium} from 'playwright'
import fs from 'node:fs/promises'
const [executablePath,origin,out]=process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));await fs.mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath}),writes=[],errors=[],expectedConsole=[],cases=[]
try{
 const page=await browser.newPage({viewport:{width:390,height:844}});let checkoutCalls=0,guard=false,malformed=false
 page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')expectedConsole.push(m.text())})
 await page.route('**/*',route=>{
  const r=route.request(),u=new URL(r.url())
  if(u.origin!==origin)return route.abort()
  if(!u.pathname.startsWith('/api/'))return route.continue()
  const path=u.pathname.replace('/api/v1','')
  if(path==='/auth/me')return route.fulfill({json:{id:2,role:'CUSTOMER',full_name:'Khách TEST'}})
  if(path==='/storefront-mode')return route.fulfill({json:{demo_read_only:false,operations:{operational_guard:guard,cod_checkout:false,wallet_spending:false}}})
  if(path==='/customer/addresses')return route.fulfill({json:[{id:1,recipient_name:'Khách TEST',recipient_phone:'0900000001',address:'12 Đường Tổng Hợp TEST',city:'Hồ Chí Minh'}]})
  if(path==='/cart')return route.fulfill({json:{items:[{id:1,product_id:1,variant_id:7,name:'Hoa sáp TEST',variant_name:'Hộp TEST',quantity:1,unit_price:400000,line_total:400000,shop_id:1,shop_name:'Shop TEST',stock_quantity:2,availability_type:'IN_STOCK',shipping_method:'EXTERNAL'}]}})
  if(path==='/orders/external/capabilities')return route.fulfill({json:{available:true,payment_method:'PAYOS',cod:false,wallet:false}})
  if(path==='/orders/external/options')return route.fulfill({json:malformed?null:{payment_available:true,shops:[{shop_id:1,shop_name:'Shop TEST',eligible:true,lines:[{cart_id:1,name:'Hoa sáp TEST',variant_name:'Hộp TEST',quantity:1}],tariffs:[{id:'a'.repeat(32),carrier:'GHTK',service:'EXPRESS',eta_min_days:2,eta_max_days:4}]}]}})
  if(path==='/orders/external/quote'){
   const body=r.postDataJSON();writes.push({path,body});assert.equal(body.payment_method,'PAYOS');assert.equal(body.delivery_type,'EXTERNAL');assert.deepEqual(body.cart_item_ids,[1])
   return route.fulfill({json:{eligible:true,delivery_quote_token:'opaque-TEST-quote',subtotal:'400000',delivery_fee:'60000',discount_amount:'0',total_amount:'460000'}})
  }
  if(path==='/orders/checkout'){
   const body=r.postDataJSON();writes.push({path,body,key:r.headers()['idempotency-key']});checkoutCalls++
   if(checkoutCalls===1)return route.fulfill({status:500,json:{detail:'TEST mất phản hồi có chủ đích'}})
   return route.fulfill({status:201,json:{id:42,status:'PENDING_PAYMENT',payment:{method:'PAYOS',status:'PENDING'}}})
  }
  assert.equal(r.method(),'GET','Unexpected write in browser harness')
  return route.fulfill({json:[]})
 })
 const url=origin+'/e2e/external-checkout-harness.html?fulfillment=external&items=1'
 await page.goto(url)
 await page.getByLabel('Hãng và dịch vụ cho Shop TEST',{exact:true}).waitFor();assert.equal(writes.length,0)
 await page.evaluate(()=>{history.pushState({},'','/cart');window.dispatchEvent(new PopStateEvent('popstate'))})
 const internal=page.getByRole('button',{name:/Tiến hành thanh toán/}),external=page.getByRole('button',{name:'Giao qua hãng vận chuyển · thanh toán trước',exact:true})
 await external.waitFor();assert(await internal.isDisabled());assert(await external.isEnabled());assert.equal(writes.length,0)
 await external.click();await page.getByLabel('Hãng và dịch vụ cho Shop TEST',{exact:true}).waitFor()
 await page.getByLabel('Hãng và dịch vụ cho Shop TEST',{exact:true}).selectOption('a'.repeat(32))
 for(const [width,height] of [[1920,1080],[1366,768],[1024,768],[768,1024],[390,844],[360,800]]){
  await page.setViewportSize({width,height});const box=await page.evaluate(()=>({viewport:innerWidth,document:document.documentElement.scrollWidth}));assert(box.document<=width+1);cases.push({width,height,...box})
 }
 await page.getByRole('button',{name:'Xem báo giá',exact:true}).click();await page.getByRole('region',{name:'Báo giá kiện ngoài',exact:true}).waitFor()
 assert.equal(writes.length,1);await page.screenshot({path:out+'/quote-360.png',fullPage:true})
 await page.getByLabel('Mã voucher',{exact:true}).fill('TEST');assert.equal(await page.getByRole('region',{name:'Báo giá kiện ngoài',exact:true}).count(),0)
 await page.getByLabel('Mã voucher',{exact:true}).fill('');await page.getByRole('button',{name:'Xem báo giá',exact:true}).click()
 await page.getByRole('button',{name:'Tạo đơn và sang thanh toán payOS',exact:true}).click();await page.getByRole('alert').waitFor()
 assert.equal(checkoutCalls,1);await page.getByRole('button',{name:'Tạo đơn và sang thanh toán payOS',exact:true}).click()
 await page.getByRole('heading',{name:'Đơn TEST chờ thanh toán · chưa gọi provider',exact:true}).waitFor()
 const created=writes.filter(r=>r.path==='/orders/checkout');assert.equal(created.length,2);assert.equal(created[0].key,created[1].key);assert.equal(created[0].body.expected_total,'460000')
 guard=true;await page.goto(url);await page.getByText('Hiện chỉ được xem, chưa mở đặt hàng qua hãng.',{exact:true}).waitFor();assert(await page.getByRole('button',{name:'Xem báo giá',exact:true}).isDisabled())
 guard=false;malformed=true;await page.reload();await page.getByRole('alert').waitFor();assert.equal(checkoutCalls,2);assert.equal(await page.getByRole('region',{name:'Báo giá kiện ngoài',exact:true}).count(),0)
 assert.deepEqual(errors,[]);assert.equal(expectedConsole.length,1);assert.match(expectedConsole[0],/500/)
 await fs.writeFile(out+'/results.json',JSON.stringify({scope:'Actual checkout components, synthetic loopback APIs; provider page is a harness marker, no payment',browser_executable:executablePath,browser_version:browser.version(),cases,writes,errors,expectedConsole,quoteInvalidated:true,idempotentUnknownRetry:true,guard:true,malformed:true},null,2))
 console.log('PASS External checkout six widths, Backend quote, invalidation, same-key unknown retry, guard and malformed API')
}finally{await browser.close()}
