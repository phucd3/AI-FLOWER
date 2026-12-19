import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {execFile} from 'node:child_process'
import {promisify} from 'node:util'
import {chromium} from 'playwright'
const run=promisify(execFile),[container,out]=process.argv.slice(2)
assert(/^flower-marketplace-pg-[a-f0-9]+-tests$/u.test(container))
const meta=JSON.parse(await fs.readFile(path.join(out,'browser-ready.json'),'utf8'))
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..')
process.env.VITE_COMMERCIAL_LIVE='true';process.env.VITE_ACADEMIC_DEMO='false'
const {createServer}=await import('vite'),vite=await createServer({root,server:{host:'127.0.0.1',port:0},logLevel:'error'});await vite.listen()
const origin=`http://127.0.0.1:${vite.httpServer.address().port}`
const tokenCode="import os,sys,psycopg;from types import SimpleNamespace;from app.auth import create_token;i=int(sys.argv[1]);assert i in (1,2,3);c=psycopg.connect(os.environ['CATALOG_UPGRADE_POSTGRES_URL']);u,r,s=c.execute('SELECT id,role,session_version FROM users WHERE id=%s',(i,)).fetchone();print(create_token(SimpleNamespace(id=u,role=r,session_version=s)))"
const tokenFor=async id=>(await run('docker',['exec',container,'python','-c',tokenCode,String(id)])).stdout.trim()
let identity=2,token=await tokenFor(identity)

const bridge="import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=30);c.request(r['method'],r['path'],body=base64.b64decode(r['body']),headers=r['headers']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const executablePath=meta.shipping_preview==='edge'?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
 : 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({executablePath})
const page=await browser.newPage({viewport:{width:390,height:900},timezoneId:'Asia/Bangkok'})
const calls=[],errors=[],external=[],cases=[]
const voucherPlanPath='/orders/mixed/voucher-reservations'
const redacted=value=>JSON.parse(JSON.stringify(value,(key,item)=>
 ['delivery_quote_token','mixed_voucher_proof','shipping_voucher_proof','quote_proofs','proofs'].includes(key)?'[REDACTED]':item))
page.on('pageerror',error=>errors.push(error.message))
try{
 await page.route('**/*',async route=>{
  const req=route.request(),url=new URL(req.url())
  if(url.origin!==origin){if(!['fonts.googleapis.com','fonts.gstatic.com'].includes(url.hostname))external.push(url.origin);return route.abort()}
  if(!url.pathname.startsWith('/api/'))return route.continue()
  const prefixed=meta.shipping_order&&['/api/v1/admin/shipping-vouchers','/api/v1/admin/finance/confirmation',
    '/api/v1/admin/finance/approval-policy'].includes(url.pathname)
  const endpoint=(prefixed?url.pathname:url.pathname.slice('/api/v1'.length))+url.search
  const voucherPost=(meta.shared_voucher||meta.stacked)&&(endpoint==='/orders/mixed/voucher-preview'||endpoint===voucherPlanPath||
    /^\/orders\/mixed\/voucher-reservations\/[0-9a-f-]{36}\/cancel$/u.test(endpoint))
  const allowed=meta.shipping_preview?['/orders/external/quote','/orders/mixed/shipping-voucher-preview']:
    ['/orders/external/quote','/orders/checkout']
  const shippingPost=meta.shipping_order&&['/orders/mixed/shipping-voucher-holds','/orders/checkout'].includes(endpoint)
  const issuancePost=meta.shipping_order&&((identity===1&&['/api/v1/admin/shipping-vouchers',
    '/api/v1/admin/finance/confirmation'].includes(endpoint))||(identity===3&&endpoint==='/seller/shipping-vouchers'))
  assert(req.method()==='GET'||allowed.includes(endpoint)||voucherPost||shippingPost||issuancePost,'Only explicit TEST checkout writes allowed')
  const response=JSON.parse((await run('docker',['exec',container,'python','-c',bridge,JSON.stringify({method:req.method(),path:endpoint,
    headers:{...req.headers(),cookie:`__Host-ai_flower_session=${token}`,
      ...(meta.shipping_order?{'x-shipping-test-actor':String(identity)}:{})},body:Buffer.from(req.postDataBuffer()||[]).toString('base64')})],{maxBuffer:12000000})).stdout)
  const body=Buffer.from(response.body,'base64'),data=JSON.parse(body.toString('utf8'))
  calls.push({method:req.method(),path:endpoint,status:response.status,...(req.method()==='POST'&&
    endpoint!=='/api/v1/admin/finance/confirmation'?{request:redacted(req.postDataJSON()),response:redacted(data)}:{})})
  if(meta.shared_voucher&&req.method()==='POST'&&endpoint===voucherPlanPath&&response.status===201){
   cases.push('Voucher reservation committed before deliberately dropping its browser response')
   return route.abort('connectionreset')
  }
  if(meta.grouped&&!meta.shared_voucher&&!meta.shipping_order&&req.method()==='POST'&&endpoint==='/orders/checkout'&&response.status===201){
   cases.push('Scoped TEST checkout committed before deliberately dropping its browser response')
   return route.abort('connectionreset')
  }
  const headers={...response.headers};delete headers['content-length'];delete headers['transfer-encoding'];delete headers.connection
  await route.fulfill({status:response.status,headers,body})
 })
 if(meta.shipping_order){
  await issueShippingVoucher(1,'SHIP-TEST')
  await issueShippingVoucher(3,'SHIP-SELLER')
  await page.goto(origin+'/e2e/external-mixed-real.html')
  await page.evaluate(()=>localStorage.clear())
  identity=2
  token=await tokenFor(identity)
 }
 const auth=page.waitForResponse(r=>r.url().endsWith('/auth/me')&&r.status()===200)
 await page.goto(origin+'/e2e/external-mixed-real.html');await auth
 await page.waitForFunction(()=>Boolean(localStorage.getItem('flowerai_browser_session')))
 await page.getByRole('checkbox',{name:'Chọn '+meta.internal_name,exact:true}).waitFor()
 const externalButton=page.getByRole('button',{name:'Giao qua hãng vận chuyển · thanh toán trước',exact:true})
 await externalButton.waitFor()
 assert(await externalButton.isDisabled(),'Mixed selection must not silently choose one fulfillment method')
 assert(await page.getByRole('button',{name:/Tiến hành thanh toán/u}).isDisabled())
 cases.push('Mixed cart keeps both checkout methods blocked until Customer selects a compatible group')
 if(meta.shipping_preview){
  await checkShippingVoucherPreview()
  assert.deepEqual(errors,[]);assert.deepEqual(external,[])
  await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'PASS',
   scope:meta.three_vouchers?'Admin and Seller issue shipping vouchers; Customer applies Shop, platform and shipping vouchers and creates one pending carrier order through real Backend/PostgreSQL':
   meta.stacked?'Admin and Seller issue shipping vouchers; Customer reserves two independent vouchers and creates one pending carrier order through real Backend/PostgreSQL':
   meta.shipping_order?'Admin, Seller and Customer shipping voucher issuance, budget, hold and pending order via isolated Backend/PostgreSQL':'Customer shipping voucher preview via isolated Backend/PostgreSQL',browser:meta.shipping_preview,cases,calls,errors},null,2))
 }else if(meta.shared_voucher){
  await checkSharedVoucher()
  assert.deepEqual(errors,[]);assert.deepEqual(external,[])
  await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'PASS',
   scope:'Chrome, actual API and PostgreSQL. Provider eligibility fixture only. No provider payment.',cases,calls,errors},null,2))
 }else if(meta.grouped){
  await checkGroupedCheckout()
  assert.deepEqual(errors,[]);assert.deepEqual(external,[])
  await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({
   status:'PASS',scope:'Common screen with real Customer UI/FastAPI/PostgreSQL; synthetic provider availability; intercepted lost acknowledgement.',
   cases,calls,errors},null,2))
 }else{
 await page.getByRole('checkbox',{name:'Chọn '+meta.internal_name,exact:true}).uncheck()
 await externalButton.click()
 await page.getByLabel('Địa chỉ nhận hàng',{exact:true}).waitFor()
 await page.getByLabel('Ngày Seller bàn giao dự kiến',{exact:true}).fill(meta.dispatch)
 await page.getByLabel('Ngày nhận mong muốn',{exact:true}).fill(meta.arrival)
 for(const shop of meta.shops)await page.getByLabel('Hãng và dịch vụ cho '+shop.name,{exact:true}).selectOption(shop.tariff)
 await page.getByLabel('Mã voucher',{exact:true}).fill(meta.voucher)
 await page.getByRole('button',{name:'Xem báo giá',exact:true}).click()
 const quote=page.getByRole('region',{name:'Báo giá kiện ngoài'})
 // Existing semantic section has an accessible name; do not infer values from
 // formatted text alone: verify the actual response and then rendered totals.
 await page.getByRole('heading',{name:'Kiểm tra báo giá',exact:true}).waitFor()
 const actual=calls.findLast(x=>x.path==='/orders/external/quote')
 assert.equal(actual.status,200)
 for(const [key,expected] of Object.entries({subtotal:meta.subtotal,delivery_fee:meta.freight,discount_amount:meta.discount,total_amount:meta.total}))assert.equal(Number(actual.response[key]),expected)
 assert.equal(actual.request.cart_item_ids.length,3)
 assert.equal(actual.request.payment_method,'PAYOS')
 await page.getByText(meta.total.toLocaleString('vi-VN')+'đ',{exact:true}).waitFor()
 cases.push('Three external SKUs / two Shops use authoritative geometry freight and scoped voucher allocation')
 for(const width of [390,1366]){await page.setViewportSize({width,height:900});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));await page.screenshot({path:path.join(out,`mixed-real-quote-${width}.png`),fullPage:true})}
 await page.getByRole('button',{name:'Tạo đơn và sang thanh toán payOS',exact:true}).click()
 await page.getByRole('heading',{name:'Đơn TEST chờ thanh toán',exact:true}).waitFor()
 const checkout=calls.filter(x=>x.path==='/orders/checkout')
 assert.equal(checkout.length,1,'No automatic POST retry')
 assert.equal(Number(checkout[0].response.total_amount),meta.total)
 cases.push('One explicit checkout creates pending prepaid order without invoking a provider or recording payment')
 await page.getByRole('link',{name:'Về giỏ hàng',exact:true}).click()
 await page.getByRole('checkbox',{name:'Chọn '+meta.internal_name,exact:true}).waitFor()
 // The checkout refreshes the shared cart after the order commits.
 await page.getByText('Đang tải giỏ hàng…',{exact:true}).waitFor({state:'hidden'})
 assert.equal(await page.locator('.cartLine').count(),1,'Unselected internal line must remain in the cart')
 await page.getByRole('checkbox',{name:'Chọn '+meta.internal_name,exact:true}).check()
 await page.getByRole('button',{name:/Tiến hành thanh toán/u}).click()
 await page.waitForURL(url=>url.pathname==='/checkout'&&!url.searchParams.has('fulfillment'))
 assert.equal(new URL(page.url()).searchParams.get('items').split(',').length,1)
 cases.push('Remaining internal SKU is explicitly handed to a separate internal checkout; no atomic mixed-order claim')
 assert.deepEqual(errors,[]);assert.deepEqual(external,[])
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'PASS',scope:'Actual shared Customer UI, FastAPI HTTP and disposable PostgreSQL. Synthetic authenticated user/provider-availability only. No provider API/payment/automatic POST retry.',cases,calls,errors},null,2))
 }
}catch(error){await page.screenshot({path:path.join(out,'mixed-real-failure.png'),fullPage:true});await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'FAIL',error:error.message,cases,calls,errors,external},null,2));throw error}
finally{await browser.close();await vite.close()}

async function checkGroupedCheckout(){
 await page.getByRole('button',{name:'Thanh toán theo nhóm giao hàng',exact:true}).click()
 await page.waitForURL(url=>url.pathname==='/checkout'&&url.searchParams.get('fulfillment')==='mixed')
 await page.getByRole('button',{name:'Xác nhận nhóm giao',exact:true}).click()
 const groups=page.locator('article.mixedGroup')
 await groups.nth(2).waitFor()
 assert.equal(await groups.count(),3)
 const first=groups.filter({has:page.getByRole('heading',{name:meta.shops[0].name,exact:true})}).filter({hasText:'Giao qua hãng'})
 const totals=page.getByRole('complementary',{name:'Tổng checkout theo phương thức'})
 await first.getByRole('button',{name:'Mở báo giá và đặt nhóm',exact:true}).click()
 await first.getByLabel('Ngày Seller bàn giao dự kiến',{exact:true}).fill(meta.dispatch)
 await first.getByLabel('Ngày nhận mong muốn',{exact:true}).fill(meta.arrival)
 await first.getByLabel('Hãng và dịch vụ cho '+meta.shops[0].name,{exact:true}).selectOption(meta.shops[0].tariff)
 await first.getByLabel('Mã voucher Shop của nhóm',{exact:true}).fill(meta.voucher)
 await first.getByRole('button',{name:'Xem báo giá',exact:true}).click()
 await first.getByRole('heading',{name:'Kiểm tra báo giá',exact:true}).waitFor()
 const quote=calls.findLast(x=>x.path==='/orders/external/quote')
 assert.equal(quote.status,200)
 assert.equal(quote.request.mixed_shop_id,1)
 assert.equal(quote.request.payment_method,'PAYOS')
 assert.equal(quote.request.cart_item_ids.length,2)
 assert.equal(Number(quote.response.total_amount),899999)
 const prepay=totals.locator('dl > div').filter({hasText:'Thanh toán trước'}).locator('dd')
 const cod=totals.locator('dl > div').filter({hasText:'Thanh toán khi nhận hàng'}).locator('dd')
 await totals.getByRole('status').filter({hasText:'1/3 nhóm có số tiền xác nhận · 0/3 nhóm đã tạo đơn'}).waitFor()
 assert.equal(await prepay.innerText(),'899.999 ₫')
 assert.equal(await cod.innerText(),'0 ₫')
 cases.push('Same-Shop local/carrier groups and a second Shop stay distinct; real scoped prepaid quote and COD subtotal are displayed separately')
 for(const width of [390,1366]){
  await page.setViewportSize({width,height:900})
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
  await page.screenshot({path:path.join(out,`checkout-groups-${width}.png`),fullPage:true})
 }
 await first.getByRole('button',{name:'Tạo đơn nhóm trả trước',exact:true}).click()
 await first.getByText('Chờ đối chiếu yêu cầu',{exact:true}).waitFor()
 await first.getByRole('alert').waitFor()
 await page.reload()
 await first.getByRole('button',{name:'Mở để tra cứu hoặc gửi lại',exact:true}).click()
 await first.getByRole('button',{name:'Tra cứu đơn đã tạo',exact:true}).click()
 await first.getByRole('link',{name:/Xem đơn #/u}).waitFor()
 const commits=calls.filter(x=>x.path==='/orders/checkout')
 assert.equal(commits.length,1,'Read-only recovery may not submit any checkout again')
 assert.equal(commits[0].request.mixed_shop_id,1)
 assert.equal(commits[0].response.payment_status,'UNPAID')
 assert.equal(calls.filter(x=>x.path==='/orders/checkout/recovery'&&x.status===200).length,1)
 await totals.getByRole('status').filter({hasText:'1/3 nhóm có số tiền xác nhận · 1/3 nhóm đã tạo đơn'}).waitFor()
 assert.equal(await prepay.innerText(),'899.999 ₫')
 assert.equal(await cod.innerText(),'0 ₫')
 assert.equal(await groups.getByText('Chưa tạo đơn',{exact:true}).count(),2)
 cases.push('Refresh restores the per-group attempt, recovers one order with a GET, and keeps two peer groups uncommitted')
}

async function checkSharedVoucher(){
 await page.getByRole('checkbox',{name:'Chọn '+meta.internal_name,exact:true}).uncheck()
 await page.getByRole('button',{name:'Thanh toán theo nhóm giao hàng',exact:true}).click()
 await page.getByRole('button',{name:'Xác nhận nhóm giao',exact:true}).click()
 const card=page.getByRole('region',{name:'Voucher toàn sàn'})
 const groupFor=shop=>page.locator('article.mixedGroup').filter({has:page.getByRole('heading',{name:shop.name,exact:true})})
 async function quote(shop){
  const group=groupFor(shop)
  await group.getByRole('button',{name:'Mở báo giá và đặt nhóm',exact:true}).click()
  await group.getByLabel('Ngày Seller bàn giao dự kiến',{exact:true}).fill(meta.dispatch)
  await group.getByLabel('Ngày nhận mong muốn',{exact:true}).fill(meta.arrival)
  await group.getByLabel('Hãng và dịch vụ cho '+shop.name,{exact:true}).selectOption(shop.tariff)
  await group.getByRole('button',{name:'Xem báo giá',exact:true}).click()
  await group.getByRole('heading',{name:'Kiểm tra báo giá',exact:true}).waitFor()
  return group
 }
 for(const shop of meta.shops) await quote(shop)
 await card.getByLabel('Nhập mã voucher toàn sàn',{exact:true}).fill(meta.voucher)
 await card.getByRole('button',{name:'Xem phân bổ',exact:true}).click()
 await card.getByText(/Tổng giảm 3 ₫/u).waitFor()
 const held=card.getByRole('button',{name:'Giữ một lượt cho các nhóm',exact:true})
 await held.click()
 await card.getByRole('alert').waitFor()
 await page.reload()
 await card.getByRole('button',{name:'Tra cứu giữ lượt',exact:true}).click()
 await card.getByRole('button',{name:'Bỏ ưu đãi các nhóm chưa đặt',exact:true}).waitFor()
 assert.equal(calls.filter(row=>row.path===voucherPlanPath&&row.method==='POST').length,1)
 assert.equal(calls.filter(row=>row.path.startsWith(voucherPlanPath+'/')&&row.method==='GET'&&row.status===200).length,1)
 const first=await quote(meta.shops[0])
 assert.equal(Number(calls.findLast(row=>row.path==='/orders/external/quote').response.total_amount),899998)
 await first.getByRole('button',{name:'Tạo đơn nhóm trả trước',exact:true}).click()
 await first.getByRole('link',{name:/Xem đơn #/u}).waitFor()
 const second=await quote(meta.shops[1])
 await second.getByRole('button',{name:'Tạo đơn nhóm trả trước',exact:true}).click()
 await second.getByRole('alert').first().waitFor()
 assert.deepEqual(calls.filter(row=>row.path==='/orders/checkout').map(row=>row.status),[201,409])
 await card.getByRole('button',{name:'Bỏ ưu đãi các nhóm chưa đặt',exact:true}).click()
 await card.getByText(/Đã bỏ ưu đãi/u).waitFor()
 for(const width of [390,1366]){
  await page.setViewportSize({width,height:900})
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
  await page.screenshot({path:path.join(out,`shared-voucher-${width}.png`),fullPage:true})
 }
 cases.push('Preview allocates 3 VND once. Reload recovers reservation via one GET without repeat POST.')
 cases.push('First group creates one unpaid 899998 VND order. Second payOS order is rejected while the first is pending.')
 cases.push('Cancelling the unplaced group leaves the first order and its voucher entitlement intact.')
}

async function issueShippingVoucher(account,code){
 identity=account
 token=await tokenFor(account)
 await page.goto(origin+'/e2e/external-mixed-real.html')
 await page.evaluate(()=>localStorage.clear())
 await page.goto(origin+'/e2e/external-mixed-real.html?shipping-issuance')
 const section=page.locator('details.voucherEntry').filter({hasText:'Voucher vận chuyển'})
 await section.locator('summary').click()
 await section.getByLabel('Mã voucher',{exact:true}).fill(code)
 if(account===3)await section.locator('select[name=shop]').selectOption('1')
 const now=Date.now()+7*60*60*1000
 await section.getByLabel('Bắt đầu theo giờ thiết bị').fill(new Date(now-60*60*1000).toISOString().slice(0,16))
 await section.getByLabel('Kết thúc theo giờ thiết bị').fill(new Date(now+60*60*1000).toISOString().slice(0,16))
 await section.getByLabel('Mức giảm (VND)',{exact:true}).fill('x20000')
 assert.equal(await section.getByLabel('Mức giảm (VND)',{exact:true}).inputValue(),'20000')
 await section.getByLabel('Ngân sách (VND)').fill('20000')
 await section.getByLabel('Tổng lượt dùng').fill('3')
 await section.getByLabel('Lượt mỗi khách').fill('1')
 await section.getByRole('button',{name:'Phát hành voucher cước',exact:true}).click()
 if(account===1){
  const dialog=page.getByRole('dialog',{name:'Xác nhận nghiệp vụ tài chính'})
  await dialog.getByLabel('Mật khẩu Admin').fill('Synthetic-stepup-test-only')
  await dialog.getByRole('button',{name:'Xác nhận thao tác'}).click()
 }
 await section.getByText('Đã phát hành voucher cước '+code+'.',{exact:true}).waitFor()
 if(account===1){
  await section.getByLabel('Tra ngân sách theo mã voucher').fill(code)
  await section.getByRole('button',{name:'Tra ngân sách',exact:true}).click()
  await section.getByText('Tài trợ đã quyết toán',{exact:true}).waitFor()
 }
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
 cases.push(account===1?'Single Admin re-authenticates to issue platform-funded voucher and reads the budget.':
  'Seller issues an own-Shop voucher from the existing voucher workspace.')
}

async function checkShippingVoucherPreview(){
 if(meta.stacked){
  for(const name of meta.stack_excluded)await page.getByRole('checkbox',{name:'Chọn '+name,exact:true}).uncheck()
 }
 await page.getByRole('button',{name:'Thanh toán theo nhóm giao hàng',exact:true}).click()
 await page.getByRole('button',{name:'Xác nhận nhóm giao',exact:true}).click()
 const shop=meta.shops[0]
 const group=page.locator('article.mixedGroup').filter({has:page.getByRole('heading',{name:shop.name,exact:true})})
  .filter({hasText:'Giao qua hãng'})
 await group.getByRole('button',{name:'Mở báo giá và đặt nhóm',exact:true}).click()
 await group.getByLabel('Ngày Seller bàn giao dự kiến',{exact:true}).fill(meta.dispatch)
 await group.getByLabel('Ngày nhận mong muốn',{exact:true}).fill(meta.arrival)
 await group.getByLabel('Hãng và dịch vụ cho '+shop.name,{exact:true}).selectOption(shop.tariff)
 await group.getByRole('button',{name:'Xem báo giá',exact:true}).click()
 await group.getByRole('heading',{name:'Kiểm tra báo giá',exact:true}).waitFor()
 const dialog=page.getByRole('dialog',{name:'Voucher thanh toán'})
 if(meta.shipping_order)await page.getByRole('button',{name:'Chọn voucher',exact:true}).click()
 const preview=page.getByRole('region',{name:'Xem trước voucher giảm cước'})
 if(meta.stacked){
  const platformPreview=dialog.getByRole('region',{name:'Voucher toàn sàn'})
  const shopInput=dialog.getByRole('region',{name:'Voucher Shop'}).getByRole('textbox')
  await shopInput.fill('SHOP-STACK-TEST')
  await platformPreview.getByLabel('Nhập mã voucher toàn sàn').fill(meta.voucher)
  await platformPreview.getByRole('button',{name:'Xem phân bổ',exact:true}).click()
  await platformPreview.getByText(/Giảm tiền hàng từ Shop 50\.000 ₫/u).waitFor()
  assert.equal(await platformPreview.getByRole('button',{name:'Giữ một lượt cho các nhóm',exact:true}).count(),0)
  if(!meta.three_vouchers)await shopInput.clear()
  await preview.getByLabel('Mã voucher giảm cước',{exact:true}).fill('SHIP-UNKNOWN')
  await preview.getByRole('button',{name:'Xem mức giảm cước',exact:true}).click()
  await preview.getByRole('alert').getByText('Không tìm thấy voucher cước.',{exact:true}).waitFor()
 }

 await preview.getByLabel('Mã voucher giảm cước',{exact:true}).fill('SHIP-TEST')
 await preview.getByRole('button',{name:'Xem mức giảm cước',exact:true}).click()
 await preview.getByText(/Cước gốc 100\.000 ₫ · Giảm 20\.000 ₫ · Cước dự kiến 80\.000 ₫/u).waitFor()
 assert.equal(calls.filter(call=>call.path==='/orders/checkout').length,0)
 const result=calls.findLast(call=>call.path==='/orders/mixed/shipping-voucher-preview')
 assert.equal(result.status,200)
 assert.equal(result.response.status,'PREVIEW_ONLY')
 assert.equal(result.response.groups[0].seller_freight_entitlement_vnd,100000)
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
 await page.screenshot({path:path.join(out,`shipping-preview-${meta.shipping_preview}.png`),fullPage:true})
 cases.push('Applied TEST tariff quote shows 100000 gross, 20000 discount, and 80000 projected cash shipping.')
 if(!meta.shipping_order)return
 await preview.getByRole('button',{name:'Giữ voucher cước cho nhóm đã báo giá',exact:true}).click()
 await preview.getByText(/Đã giữ voucher cước/u).waitFor()
 if(meta.stacked&&!meta.three_vouchers){
  await dialog.getByRole('button',{name:'Đồng ý',exact:true}).click()
  await group.getByRole('button',{name:'Xem báo giá',exact:true}).click()
  await group.getByText('Cước thực trả',{exact:true}).waitFor()
  await page.getByRole('button',{name:'Chọn voucher · 1 đã chọn',exact:true}).click()
  const platform=dialog.getByRole('region',{name:'Voucher toàn sàn'})
  await platform.getByLabel('Nhập mã voucher toàn sàn',{exact:true}).fill(meta.voucher)
  await platform.getByRole('button',{name:'Xem phân bổ',exact:true}).click()
  await platform.getByText(/Tổng giảm 30\.000 ₫/u).waitFor()
  await platform.getByRole('button',{name:'Giữ một lượt cho các nhóm',exact:true}).click()
  await dialog.getByText('2 voucher đã chọn',{exact:true}).waitFor()
  await dialog.getByText('Tổng giảm cho nhóm chưa đặt 50.000 ₫',{exact:true}).waitFor()
  for(const width of [320,360,390,768,1024,1440]){
   await page.setViewportSize({width,height:820})
   const control=await dialog.getByRole('button',{name:'Đồng ý',exact:true}).boundingBox()
   assert(control&&control.x>=0&&control.x+control.width<=width+1&&control.y+control.height<=820)
   assert(await dialog.locator('.voucherPickerBody').evaluate(body=>body.scrollWidth<=body.clientWidth+1))
   await page.screenshot({path:path.join(out,`voucher-picker-${meta.shipping_preview}-${width}.png`),fullPage:true})
  }
  cases.push('Two independent selections remain selected at all six requested widths and show a confirmed 50000 VND saving.')
 }
 await dialog.getByRole('button',{name:'Đồng ý',exact:true}).click()
 if(meta.three_vouchers)await group.getByLabel('Voucher toàn sàn cho nhóm này',{exact:true}).fill(meta.voucher)
 await group.getByRole('button',{name:'Xem báo giá',exact:true}).click()
 await group.getByText('Cước gốc',{exact:true}).waitFor()
 const revised=calls.findLast(call=>call.path==='/orders/external/quote')
 const expectedPayable=meta.three_vouchers?800000:meta.stacked?850000:880000
 assert.equal(Number(revised.response.delivery_fee),80000)
 assert.equal(Number(revised.response.total_amount),expectedPayable)
 if(meta.three_vouchers){
  assert.equal(Number(revised.response.subtotal),800000)
  assert.equal(Number(revised.response.discount_amount),80000)
  assert.equal(Number(revised.response.shipping_voucher.shipping_discount_vnd),20000)
  assert.deepEqual(revised.response.goods_vouchers.map(({scope,code,discount_vnd})=>[scope,code,Number(discount_vnd)]),[
   ['SHOP','SHOP-STACK-TEST',50000],['PLATFORM',meta.voucher,30000],
  ])
  const summary=group.getByRole('region',{name:'Báo giá kiện ngoài'})
  for(const [label,amount] of [
   ['Voucher Shop (SHOP-STACK-TEST)','50.000đ'],[`Voucher tiền hàng toàn sàn (${meta.voucher})`,'30.000đ'],
   ['Giảm cước','20.000đ'],['Tổng thanh toán trước','800.000đ'],
  ])await summary.getByText(label,{exact:true}).locator('xpath=..').getByText(amount,{exact:true}).waitFor()
  for(const width of [320,360,390,768,1024,1440]){
   await page.setViewportSize({width,height:820})
   const pay=summary.getByRole('button',{name:'Tạo đơn nhóm trả trước',exact:true})
   await pay.scrollIntoViewIfNeeded()
   const box=await pay.boundingBox()
   assert(box&&box.x>=0&&box.x+box.width<=width+1&&box.y>=0&&box.y+box.height<=821)
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
   assert(await summary.locator('dd').evaluateAll(amounts=>amounts.every(amount=>{
    const text=document.createRange()
    text.selectNodeContents(amount)
    return text.getClientRects().length===1
   })),'Each quoted amount must fit on one line')
   await page.screenshot({path:path.join(out,`three-vouchers-${meta.shipping_preview}-${width}.png`),fullPage:true})
  }
  await page.getByRole('button',{name:'Chọn voucher · 3 đã chọn',exact:true}).click()
  await dialog.getByText('3 voucher đã chọn',{exact:true}).waitFor()
  await dialog.getByText('Tổng giảm cho nhóm chưa đặt 100.000 ₫',{exact:true}).waitFor()
  await dialog.getByRole('button',{name:'Đồng ý',exact:true}).click()
  cases.push('All three voucher layers match the quote and rendered amounts at six viewport widths.')
 }else if(meta.stacked)assert.equal(Number(revised.response.goods_voucher.discount_vnd),30000)
 await group.getByRole('button',{name:'Tạo đơn nhóm trả trước',exact:true}).click()
 await group.getByRole('link',{name:/thanh toán/iu}).waitFor()
 const checkout=calls.filter(call=>call.path==='/orders/checkout')
 assert.equal(checkout.length,1)
 assert.equal(checkout[0].status,201)
 assert.equal(Number(checkout[0].response.total_amount),expectedPayable)
 cases.push('One confirmed hold and quote create one pending order with discounted cash, without reaching the provider.')
 await page.screenshot({path:path.join(out,`shipping-order-${meta.shipping_preview}.png`),fullPage:true})
 if(meta.three_vouchers){
  await group.getByRole('link',{name:/Xem đơn/u}).click()
  const summary=page.locator('.customerSummary')
  await summary.getByText(/Voucher Shop \(SHOP-STACK-TEST\)/u).waitFor()
  await summary.getByText(/Voucher toàn sàn \(TEST-M2-FUND\)/u).waitFor()
  await summary.getByText(/Voucher cước đã trừ vào phí giao \(SHIP-TEST\)/u).waitFor()
  await summary.getByText('Tổng thanh toán',{exact:true}).locator('..').getByText(/800\.000/u).waitFor()
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
  await page.screenshot({path:path.join(out,`three-voucher-receipt-${meta.shipping_preview}.png`),fullPage:true})
  cases.push('The Customer opens the actual Order detail and verifies all original voucher amounts in the receipt.')
 }
}
