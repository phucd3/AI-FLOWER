import assert from 'node:assert/strict'
import {randomUUID,createHash} from 'node:crypto'
import {mkdir,writeFile} from 'node:fs/promises'
import {join} from 'node:path'
import {setTimeout as delay} from 'node:timers/promises'
import {chromium} from 'playwright'
import {observeBrowserStartup} from './browser-diagnostics.mjs'
const [port,executablePath]=process.argv.slice(2)
if(!/^[0-9]+$/.test(port))throw new Error('Disposable loopback port required')
const passwords=JSON.parse(await new Promise(resolve=>{let s='';process.stdin.setEncoding('utf8').on('data',x=>s+=x).on('end',()=>resolve(s))}))
const origin='https://pilot.flower.test'
const out=process.env.COD_BROWSER_EVIDENCE||join(process.cwd(),'test-results','cod-launch')
await mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath,args:['--no-proxy-server',`--host-resolver-rules=MAP pilot.flower.test 127.0.0.1:${port}`]})
const contexts=[],accounts={},checks=[]
const startupDiagnostics=[]
const failedReturn=process.env.COD_BROWSER_FAILED_RETURN==='1'
let step='start'
async function request(page, path, method = 'GET', data, headers = {}) {
  const send = () => page.evaluate(async ({ path, method, data, headers }) => {
    const res = await fetch(`/api/v1${path}`, { method, headers: { 'Content-Type': 'application/json', ...headers },
      body: data === undefined ? undefined : JSON.stringify(data) })
    return { status: res.status, data: await res.json().catch(() => null),
      retryAfter: res.headers.get('Retry-After') }
  }, { path, method, data, headers })
  const result = await send()
  // Dashboard reads share the Admin request budget with the following role checks.
  if (result.status !== 429 || !path.startsWith('/admin/') || path === '/admin/finance/confirmation') return result
  const seconds = Number(result.retryAfter)
  assert(Number.isInteger(seconds) && seconds > 0 && seconds <= 60)
  await delay(seconds * 1000 + 250)
  return send()
}

async function confirmAdminRequest(page, path, body) {
  const fingerprint = createHash('sha256').update(body === undefined ? '' : JSON.stringify(body)).digest('hex')
  const confirm = () => request(page, '/admin/finance/confirmation', 'POST',
    { password: passwords.ADMIN, path, fingerprint })
  let response = await confirm()
  if (response.status === 429) {
    await delay((Number(response.retryAfter) || 300) * 1000 + 500)
    response = await confirm()
  }
  const result = checked(response)
  return request(page, path, 'POST', body, { 'X-Finance-Confirmation': result.confirmation })
}

function evidence(page, path, field, data) {
  return page.evaluate(async ({ path, field, data }) => {
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('2d')
    context.fillStyle = data.phase === 'PICKUP' ? '#ca7590' : '#f17b44'
    context.fillRect(0, 0, 100, 100)
    const form = new FormData()
    const image = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
    form.append(field, image, 'test-evidence.png')
    for (const [key, value] of Object.entries(data)) form.append(key, value)
    const res = await fetch(`/api/v1${path}`, { method: 'POST', body: form })
    return { status: res.status, data: await res.json() }
  }, { path, field, data })
}

async function browserLogin(page, email, password, role) {
  // A revoked session has already redirected here. Preserve that completed
  // transition instead of reloading while two stale tabs are synchronizing.
  if (!page.url().startsWith(origin + '/login?session=replaced')) await page.goto(origin + '/login')
  await page.locator('input[type=email]').fill(email)
  await page.locator('input[type=password]').fill(password)
  const [login] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/v1/auth/login')),
    page.locator('form button.authSubmit').click(),
  ])
  assert.equal(login.status(), 204)
  assert.equal((await request(page, '/auth/me')).data.role, role)
  const cookies = await page.context().cookies(origin)
  assert(cookies.some(cookie => cookie.name.startsWith('__Host-') && cookie.httpOnly && cookie.secure))
  assert.equal(await page.evaluate(() => localStorage.getItem('flowerai_token')), null)
}

function checked(result, status = 200) {
  assert.equal(result.status, status, JSON.stringify(result.data))
  return result.data
}

const httpTrace=[]
const baseRequest=request
request=async (...args)=>{
 const result=await baseRequest(...args)
 httpTrace.push({path:args[1],status:result.status,detail:typeof result.data?.detail==='string'?result.data.detail.slice(0,180):undefined})
 return result
}
try {
 for(const role of ['CUSTOMER','SELLER','DRIVER','ADMIN']){
  step='login-'+role
  const context=await browser.newContext({baseURL:origin,ignoreHTTPSErrors:true,viewport:{width:1440,height:900}})
  contexts.push(context);const page=await context.newPage();accounts[role]=page
  startupDiagnostics.push({role,observer:observeBrowserStartup(page,Object.values(passwords))})
  await browserLogin(page,role.toLowerCase()+'@example.org',passwords[role],role)
 }
 const customer=accounts.CUSTOMER,seller=accounts.SELLER,driver=accounts.DRIVER,admin=accounts.ADMIN
 step='capabilities'
 const mode=checked(await request(customer,'/storefront-mode'))
 assert.equal(mode.demo_read_only,false);assert.equal(mode.operations.cod_checkout,true);assert.equal(mode.operations.wallet_spending,false)
 checks.push('prospective COD with Wallet closed')
 for(const path of ['/orders/4/cancel','/orders/5/cancel','/orders/6/cancel','/admin/delivery-jobs/6/assign']) {
  const result=await request(path.startsWith('/admin')?admin:customer,path,'POST',{driver_id:1})
  assert.equal(result.status,403)
 }
 assert.equal((await request(customer,'/payments/payos/webhook','POST',{})).status,503)
 assert.equal((await request(customer,'/wallet/fundings','POST',{amount:100000})).status,403)
 checks.push('historical HTTP writes and callback/funding refused')
 step='routing'
 const products=checked(await request(customer,'/products?limit=10'));const product=(products.items||products)[0]
 const location=checked(await request(admin,`/admin/routing-locations/shop/${product.shop_id}`))
 checked(await request(admin,`/admin/routing-locations/shop/${product.shop_id}`,'PUT',{fingerprint:location.fingerprint,evidence_reference:'SYNTHETIC-TEST-ONLY'}))
 const place=checked(await request(customer,'/locations/address-place','POST',{ref_id:'auto:fixture'}))
 const address=checked(await request(customer,'/customer/addresses','POST',{recipient_name:'Người Nhận Thử',recipient_phone:'0900000002',address:place.address,city:place.city,district:place.district,latitude:place.latitude,longitude:place.longitude,is_default:true,location_verification_token:place.location_verification_token,location_verification_confirmed:true}),201)
 checked(await request(customer,'/cart/items','POST',{product_id:product.id,variant_id:product.variants[0].id,quantity:1}))
 const date=new Date(Date.now()+172800000).toISOString().slice(0,10)
 step='quote'
 const quote=checked(await request(customer,`/delivery-quote?address_id=${address.id}&delivery_date=${date}&delivery_type=STANDARD`));assert.equal(quote.eligible,true)
 const body={address_id:address.id,recipient_name:address.recipient_name,recipient_phone:address.recipient_phone,shipping_address:address.address,shipping_city:address.city,shipping_district:address.district,requested_delivery_date:date,requested_time_slot:'17:00-18:00',delivery_type:'STANDARD',payment_method:'COD',delivery_quote_token:quote.delivery_quote_token,expected_total:quote.total_amount}
 const key={'Idempotency-Key':randomUUID()}
 assert.equal((await request(customer,'/orders/checkout','POST',{...body,payment_method:'WALLET'},key)).status,403)
 assert.equal((await request(customer,'/orders/checkout','POST',{...body,payment_method:'PAYOS'},key)).status,403)
 step='checkout'
 step='checkout-open';await customer.goto('/checkout')
 step='checkout-address';await customer.getByLabel('Sổ địa chỉ đã lưu').selectOption(String(address.id))
 step='checkout-date';await customer.locator('#checkout-date').fill(date)
 step='checkout-standard';await customer.getByRole('radio',{name:/Giao tiêu chuẩn/i}).check()
 step='checkout-slot';await customer.locator('.checkoutSlotGrid').getByRole('button',{name:/17:00-18:00/}).click()
 step='checkout-cod';await customer.getByRole('radio',{name:/Thanh toán tiền mặt khi nhận hoa/}).check()
 step='checkout-submit';const [createdResponse] = await Promise.all([
   customer.waitForResponse(response=>response.url().endsWith('/api/v1/orders/checkout')&&response.request().method()==='POST'),
   customer.getByRole('button',{name:/Xác nhận đặt hàng/}).click(),
 ])
 assert.equal(createdResponse.status(),201)
 const order=await createdResponse.json();assert(order.id>6)
 const exactBody=createdResponse.request().postDataJSON()
 const exactKey={'Idempotency-Key':createdResponse.request().headers()['idempotency-key']}
 assert(exactKey['Idempotency-Key'])
 assert.equal(checked(await request(customer,'/orders/checkout','POST',exactBody,exactKey)).id,order.id)
 checks.push('new COD checkout, same-key replay, non-COD denial')
 const parcel=checked(await request(seller,'/seller/orders')).find(x=>x.order_id===order.id);assert(parcel)
 step='seller-preparation'
 checked(await request(seller,`/seller/orders/${parcel.id}/status?status=PREPARING`,'PATCH'))
 checked(await request(seller,`/seller/orders/${parcel.id}/status?status=READY`,'PATCH'))
 const job=checked(await request(admin,'/admin/delivery-jobs')).find(x=>x.seller_order_id===parcel.id||x.delivery?.seller_order_id===parcel.id||x.order_id===order.id);assert(job)
 step='manual-assign'
 checked(await request(admin,`/admin/delivery-jobs/${job.id}/assign`,'POST',{driver_id:1,reason:'SYNTHETIC TEST manual dispatch'}))
 const path=`/drivers/jobs/${job.id}`
 checked(await request(driver,`${path}/accept`,'POST'))
 const atShop=checked(await request(driver,`${path}/arrived-shop`,'POST'))
 for(let i=0;i<2;i++)checked(await evidence(driver,`${path}/photos`,'file',{phase:'PICKUP'}),201)
 const advance=checked(await evidence(driver,`${path}/cod-advance`,'evidence_file',{amount:atShop.cod.goods_amount}),201)
 const sellerReceipt=checked(await evidence(seller,`/seller/orders/${parcel.id}/cod-collection/report`,'evidence_file',{outcome:'COLLECTED',reason_code:'FULL_AMOUNT_COLLECTED',amount:atShop.cod.goods_amount,note:'SYNTHETIC TEST cash advance'}),201)
 for(const report of [advance,sellerReceipt])checked(await confirmAdminRequest(admin,`/admin/cod-collection/reports/${report.report_id}/review`,{approved:true,reason:'SYNTHETIC TEST two-party cash evidence'}))
 const dispatch=checked(await request(seller,`/seller/inventory-costing/${product.shop_id}/dispatches`)).find(x=>x.id===parcel.id)
 assert(dispatch?.lots?.length>0)
 const lots=dispatch.lots.map(({code,...lot})=>lot)
 checked(await request(seller,`/seller/inventory-costing/${product.shop_id}/dispatches/${parcel.id}`,'PUT',{lots,evidence:'SYNTHETIC-TEST-PICKUP'}))
 step='pickup'
 checked(await request(driver,`${path}/picked-up`,'POST'))
 const arrived=checked(await request(driver,`${path}/arrived-customer`,'POST'))
 const coords={latitude:Number(arrived.delivery.latitude),longitude:Number(arrived.delivery.longitude)}
 let photo
 for(let i=0;i<2;i++)photo=checked(await evidence(driver,`${path}/photos`,'file',{...coords,phase:'DELIVERY'}),201)
 const otp=checked(await request(customer,`/orders/${order.id}/delivery-otp`)).jobs.find(x=>x.job_id===job.id).otp_code
 assert.match(otp,/^[0-9]{6}$/)
 if(failedReturn){
  step='failed-return'
  checked(await evidence(driver,`${path}/photos`,'file',{phase:'FAILED_CALL'}),201)
  assert.equal(checked(await request(driver,`${path}/failed-attempt`,'POST',{reason_code:'RECIPIENT_UNAVAILABLE',contact_outcome:'NO_ANSWER'})).status,'RETURN_PENDING')
  const returned=checked(await evidence(driver,`${path}/photos`,'file',{phase:'RETURN_TO_SHOP'}),201)
  checked(await evidence(seller,`/seller/orders/${parcel.id}/cod-advance-return`,'evidence_file',{amount:atShop.cod.goods_amount}),201)
  checked(await evidence(driver,`${path}/cod-advance-return-confirm`,'evidence_file',{amount:atShop.cod.goods_amount}),201)
  assert.equal(checked(await request(driver,`${path}/complete-return`,'POST')).status,'FAILED')
  const damaged=checked(await request(seller,`/delivery-incidents/${parcel.id}/return-inspection`,'POST',{photo_id:returned.id,condition:'DAMAGED',reason:'SYNTHETIC TEST negative damaged inspection'}))
  const firstLot=lots[0]
  assert.equal((await request(seller,`/seller/inventory-costing/${product.shop_id}/returns/${firstLot.item_id}`,'POST',
   {batch_id:firstLot.batch_id,quantity:firstLot.quantity,condition:'GOOD',evidence:'SYNTHETIC-TEST-INVALID-GOOD',incident_event_id:damaged.id},
   {'Idempotency-Key':randomUUID()})).status,409)
  const inspection=checked(await request(seller,`/delivery-incidents/${parcel.id}/return-inspection`,'POST',{photo_id:returned.id,condition:'GOOD',reason:'SYNTHETIC TEST separate reinspected flowers'}))
  for(const lot of lots){
   const payload={batch_id:lot.batch_id,quantity:lot.quantity,condition:'GOOD',evidence:'SYNTHETIC-TEST-RETURN',incident_event_id:inspection.id}
   const route=`/seller/inventory-costing/${product.shop_id}/returns/${lot.item_id}`
   const headers={'Idempotency-Key':randomUUID()}
   const restored=checked(await request(seller,route,'POST',payload,headers))
   assert.deepEqual(checked(await request(seller,route,'POST',payload,headers)),restored)
  }
  assert.notEqual(checked(await request(customer,`/orders/${order.id}`)).payment_status,'PAID')
  await writeFile(join(out,'results.json'),JSON.stringify({status:'PASS',scope:'SYNTHETIC_TEST_REAL_BROWSER_HTTP_FASTAPI_POSTGRES_NO_INTERNAL_API_MOCK',mode:'FAILED_RETURN',order_id:order.id,parcel_id:parcel.id,job_id:job.id,stock_returned:true,wallet_credit:false},null,2))
  console.log(JSON.stringify({cod_failed_return:'PASS'}))
 }else{
 step='deliver'
 assert.equal(checked(await request(driver,`${path}/complete`,'POST',{...coords,otp})).status,'DELIVERED')
 assert.equal((await request(driver,`${path}/complete`,'POST',{...coords,otp})).status,409)
 const cash=checked(await evidence(driver,`${path}/cod-collection`,'evidence_file',{amount:arrived.cod.total}),201)
 step='cash-review'
 checked(await confirmAdminRequest(admin,`/admin/cod-collection/reports/${cash.report_id}/review`,{approved:true,reason:'SYNTHETIC TEST evidence only'}))
 step='direct-reconciliation'
 await admin.goto('/admin?tab=incidents')
 await admin.getByRole('button',{name:/Đối soát COD/}).click()
 step='direct-settlement-form'
 const settleForm=admin.getByRole('form',{name:'Đối soát COD trực tiếp kiện '+parcel.id})
 await settleForm.getByLabel('Chi phí giao đã xác minh').fill(String(arrived.cod.delivery_fee))
 await settleForm.getByLabel('Mã chứng từ đối soát').fill('SYNTHETIC-TEST-NOT-BANK')
 await settleForm.getByRole('button',{name:'Ghi nhận đối soát COD'}).click()
 step='direct-settlement-confirmation'
 const confirmation=admin.getByRole('dialog')
 await confirmation.locator('input[type=password]').fill(passwords.ADMIN)
 const [settled] = await Promise.all([
   admin.waitForResponse(response=>response.url().endsWith('/admin/finance/settlements/'+parcel.id)&&response.request().method()==='POST'),
   confirmation.getByRole('button',{name:/Xác nhận/}).click(),
 ])
 assert.equal(settled.status(),200)
 const settlement=await settled.json();assert.equal(Number(settlement.credit),0)
 assert.equal(checked(await request(customer,`/orders/${order.id}`)).payment_status,'PAID')
 checks.push('Seller prepare, Admin assign, Driver OTP/photos, cash evidence, DIRECT settlement with zero wallet credit')
 step='screens'
 for(const [role,route] of [['CUSTOMER',`/orders/${order.id}`],['SELLER','/seller'],['DRIVER','/driver'],['ADMIN','/admin']]){
  const page=accounts[role]
  for(const width of [1440,360]){
   await page.setViewportSize({width,height:900});await page.goto(route);await page.locator('main').first().waitFor()
   assert.equal(await page.locator('.commercialTermsNotice').count(),0,'global terms banner removed; consent remains in registration')
   assert.equal(await page.getByText('Đang mở đặt hàng COD và giao hàng.',{exact:false}).count(),0,'payment notice is contextual to checkout and wallet')
   await page.waitForFunction(()=>document.querySelectorAll('.appLoading').length===0)
   await page.waitForLoadState('networkidle')
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false)
   await page.screenshot({path:join(out,role+'-'+width+'.png'),fullPage:true})
  }
 }
 await writeFile(join(out,'results.json'),JSON.stringify({status:'PASS',scope:'SYNTHETIC_TEST_REAL_BROWSER_HTTP_FASTAPI_POSTGRES_NO_INTERNAL_API_MOCK',roles:4,viewports:[360,1440],checkout_ui:true,direct_settlement_ui:true,order_id:order.id,parcel_id:parcel.id,job_id:job.id,checks},null,2))
 console.log(JSON.stringify({cod_browser:'PASS',checks:checks.length,roles:4,viewports:2}))
 }
}catch(error){
 await Promise.all(startupDiagnostics.map(({role,observer})=>observer.save(out,'startup-'+role+'.json').catch(()=>{})))
 let ui
 if(accounts.ADMIN){
  await accounts.ADMIN.screenshot({path:join(out,'admin-failure.png'),fullPage:true}).catch(()=>{})
 }
 if(accounts.CUSTOMER){
  await accounts.CUSTOMER.screenshot({path:join(out,'customer-failure.png'),fullPage:true}).catch(()=>{})
  ui=await accounts.CUSTOMER.locator('.checkoutPage').innerText({timeout:1000}).catch(()=>null)
  if(ui)ui=ui.replace(/0[0-9]{9}/g,'[TEST-PHONE]').slice(0,7000)
 }
 let message=String(error.message)
 for(const password of Object.values(passwords))message=message.replaceAll(password,'[REDACTED]')
 await writeFile(join(out,'failure.json'),JSON.stringify({status:'FAIL',step,error_name:error.name,message:message.slice(0,1600),http_trace:httpTrace,checkout_ui:ui},null,2));console.error(JSON.stringify({cod_browser:'FAIL',step,error_name:error.name}));process.exitCode=1}
finally{for(const context of contexts)await context.close();await browser.close()}
