import assert from 'node:assert/strict'
import { execFile, execFileSync } from 'node:child_process'
import { createHmac, randomUUID } from 'node:crypto'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import test from 'node:test'
import { chromium } from 'playwright'
import { preview } from 'vite'
import { verifySellerTabs } from './seller-w0846.mjs'

const apiContainer=process.env.W041_API_CONTAINER
const database=process.env.W041_PG_CONTAINER
const artifacts=process.env.W041_EVIDENCE_DIR
const w05=process.env.FLOWER_W05_BROWSER==='true'
assert.match(apiContainer||'',/^flower-w02-policy-[a-f0-9]{32}-api$/)
assert.match(database||'',/^flower-w02-policy-[a-f0-9]{32}$/)

async function relay(request,response,next) {
  if (!/^\/(api\/v1|media)\//.test(request.url)) return next()
  try {
    const parts=[]
    let bytes=0
    for await (const chunk of request) {
      bytes+=chunk.length
      if (bytes>1024*1024) { response.writeHead(413).end(); return }
      parts.push(chunk)
    }
    const checkout=request.url==='/api/v1/orders/checkout'
    const refundDecision=/^\/api\/v1\/admin\/finance\/w04\/refunds\/[a-f0-9-]{36}\/decision$/.test(request.url)
    const fault=w05 && (checkout || refundDecision) ? request.headers['x-w05-fixture-fault'] : null
    if (fault==='before') { response.destroy(); return }
    const result=await new Promise((resolve,reject)=>{
      const child=execFile('docker',['exec','-i',apiContainer,'python','-B',
        '/work/backend/tests/integration/w041_http_relay.py'],{maxBuffer:4*1024*1024,timeout:15000},
      (error,stdout)=>error?reject(error):resolve(stdout))
      child.stdin.on('error',reject)
      child.stdin.end(JSON.stringify({path:request.url,method:request.method,headers:request.headers,
        body:Buffer.concat(parts).toString('base64')}))
    })
    const reply=JSON.parse(result)
    if ((fault==='rollback' && reply.status===503) || (fault==='after' && reply.status===(checkout ? 201 : 200))) {
      response.destroy()
      return
    }
    const headers=reply.headers.filter(([key])=>!['connection','transfer-encoding','content-length'].includes(key.toLowerCase()))
    response.writeHead(reply.status,headers.flat()).end(Buffer.from(reply.body,'base64'))
  } catch(error) {
    console.error('Fixture HTTP relay execution failed',error.code || error.name)
    response.writeHead(502,{'Content-Type':'application/json'}).end(JSON.stringify({detail:'Fixture HTTP relay failed'}))
  }
}

function sql(query) {
  assert.match(query.trim(),/^SELECT\b/i)
  return execFileSync('docker',['exec',database,'psql','-X','-A','-t','-U','postgres','-d','flower_w02_policy',
    '-v','ON_ERROR_STOP=1','-c','BEGIN READ ONLY; '+query+'; COMMIT'],{encoding:'utf8'})
    .split(/\r?\n/).filter(line=>line!=='BEGIN' && line!=='COMMIT').join('\n').trim()
}

function reviewFixtureChange(action) {
  assert.equal(sql('SELECT data_mode FROM public.commercial_provenance'),'TEST')
  const statements={
    close:'UPDATE public.w084_review_control SET release_enabled=false',
    open:'UPDATE public.w084_review_control SET release_enabled=true',
    expire:`UPDATE public.w084_review_verification SET verified_at=now()-interval '2 days',expires_at=now()-interval '1 day'
      WHERE version=1 AND case_id=(SELECT id FROM public.w03_funding_resolution WHERE transaction_id='W041-BROWSER-PAYER')`,
  }
  assert(Object.hasOwn(statements,action))
  execFileSync('docker',['exec',database,'psql','-Xq','-v','ON_ERROR_STOP=1','-U','postgres','-d','flower_w02_policy',
    '-c',statements[action]],{stdio:'ignore'})
}
const walletBalance=id=>Number(sql('SELECT coalesce((SELECT balance FROM public.wallets WHERE user_id='+id+'),0)'))
const stock=id=>Number(sql('SELECT stock_quantity FROM public.product_variants WHERE id='+id))
const safeId=value=>{
  assert(Number.isSafeInteger(value) && value>0)
  return value
}

async function call(page,path,{body,status=200,key,method='GET',auth=true,fault}={}) {
  const token=auth ? await page.evaluate(()=>sessionStorage.getItem('flowerai_w04_test_session')) : null
  if (auth) assert(token)
  const headers={...(token ? {Authorization:'Bearer '+token} : {}),...(key ? {'Idempotency-Key':key} : {}),...(fault ? {'X-W05-Fixture-Fault':fault} : {})}
  const reply=await page.request.fetch('/api/v1'+path,{method,data:body,headers})
  assert.equal(reply.status(),status,path+' '+(reply.status()!==status?await reply.text():''))
  return status===204 ? null : reply.json()
}
const post=(page,path,body,key,status=200)=>call(page,path,{body,key,status,method:'POST'})

function providerEvent(link) {
  const orderCode=Number(BigInt('0x'+link))
  assert(Number.isSafeInteger(orderCode) && orderCode>0)
  const data={amount:1500000,code:'00',currency:'VND',orderCode,paymentLinkId:link,reference:'W041-BROWSER-TOPUP'}
  const serial=Object.keys(data).sort().map(key=>key+'='+data[key]).join('&')
  return {code:'00',success:true,data,signature:createHmac('sha256','w02-test-adapter-signature').update(serial).digest('hex')}
}

async function signIn(browser,origin,actor,path,width=1440) {
  const context=await browser.newContext({baseURL:origin,viewport:{width,height:900},serviceWorkers:'block'})
  // Deny external asset/provider navigation. Same-origin calls go through Vite
  // to FastAPI over the fixture-only HTTP relay.
  await context.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort())
  const page=await context.newPage()
  page.qaErrors=[]
  page.on('pageerror',error=>page.qaErrors.push(error.name))
  page.setDefaultTimeout(8000)
  await page.goto('/login')
  await page.getByLabel('Email',{exact:true}).fill('actor-'+actor+'@example.org')
  await page.getByLabel('Mật khẩu',{exact:true}).fill('w041-disposable-browser')
  const login=page.waitForResponse(reply=>reply.url().endsWith('/api/v1/auth/login'))
  await page.locator('form').getByRole('button',{name:'Đăng nhập',exact:true}).click()
  const response=await login
  assert.equal(response.status(),200,'LOGIN '+actor+' '+(response.ok()?'':await response.text()))
  await page.waitForURL(url=>url.pathname!=='/login')
  await page.goto(path)
  assert.equal((await call(page,'/auth/me')).id,actor)
  return page
}

async function snapshot(page,name,region) {
  await region.scrollIntoViewIfNeeded()
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),name+' overflows')
  if (artifacts) await page.screenshot({path:join(artifacts,name+'.png')})
  assert.deepEqual(page.qaErrors,[],name+' uncaught script errors')
}

async function verifyAiNavigation(page) {
  const signedIn = page.locator('.commercialTermsNotice').filter({ hasText: 'Điều khoản đã cập nhật' })
  await page.goto('/wallet')
  const wallet = page.getByRole('region', { name: 'Chi tiết ví' })
  for (const [width, height, label] of [
    [320, 640, '320'], [360, 800, '360'], [390, 844, '390'],
    [768, 900, '768'], [1024, 900, '1024'], [1440, 900, '1440'],
    [844, 390, 'landscape'], [390, 320, 'short-viewport'],
    [1152, 720, 'reflow-125'], [960, 600, 'reflow-150'], [720, 450, 'reflow-200'],
  ]) {
    await page.setViewportSize({ width, height })
    await wallet.scrollIntoViewIfNeeded()
    assert.equal(await page.locator('.aiFab, .chatOverlay').count(), 0, `Wallet AI overlay at ${label}`)
    if (label === '360') await snapshot(page, 'bl111-wallet-after-360', wallet)
  }

  await page.setViewportSize({ width: 360, height: 800 })
  // Owner restored the minimized assistant on shopping routes. It must remain
  // closed until explicitly opened and disappear behind navigation dialogs.
  for (const path of ['/', '/search', '/sellers']) {
    await page.goto(path)
    await signedIn.waitFor()
    const launcher=page.getByRole('button',{name:'Mở trợ lý AI',exact:true})
    await launcher.waitFor()
    assert.equal(await page.locator('.aiFab').count(),1,`Shopping AI launcher on ${path}`)
    assert.equal(await page.locator('.chatOverlay').count(),0,`Shopping assistant starts minimized on ${path}`)
    await launcher.press('Enter')
    await page.getByRole('dialog',{name:'Trợ lý AI nhanh',exact:true}).waitFor()
    await page.getByRole('button',{name:'Đóng trợ lý AI',exact:true}).click()
    assert.equal(await page.locator('.chatOverlay').count(),0)
    await page.getByRole('button',{name:'Mở menu',exact:true}).click()
    await page.getByRole('dialog',{name:'Menu điều hướng'}).waitFor()
    assert.equal(await page.locator('.aiFab,.chatOverlay').count(),0,`Navigation is not covered on ${path}`)
    await page.getByRole('dialog',{name:'Menu điều hướng'}).getByRole('button',{name:'Đóng menu',exact:true}).click()
  }
  for (const path of ['/cart', '/checkout', '/messages', '/profile', '/settings']) {
    await page.goto(path)
    await signedIn.waitFor()
    assert.equal(await page.locator('.aiFab, .chatOverlay').count(), 0, `Unexpected AI overlay on ${path}`)
  }

  await page.getByRole('button', { name: 'Mở menu', exact: true }).press('Enter')
  await page.getByRole('dialog', { name: 'Menu điều hướng' }).getByRole('link', { name: 'Trợ lý AI', exact: true }).press('Enter')
  await page.waitForURL(url => url.pathname === '/ai')
  const title = page.locator('#main-content').getByRole('heading', { name: 'Trợ lý chọn hoa' })
  await title.waitFor()
  assert(await title.evaluate(element => document.activeElement === element), 'Focus should move to the AI page heading')
  await page.getByRole('textbox', { name: 'Mô tả hoa muốn tìm' }).focus()
  await page.setViewportSize({ width: 390, height: 320 })
  const composer = page.getByRole('textbox', { name: 'Mô tả hoa muốn tìm' })
  assert(await composer.evaluate(element => document.activeElement === element), 'Composer focus lost on viewport resize')
  await snapshot(page, 'bl111-ai-short-viewport', composer)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await signedIn.waitFor()
  await page.getByRole('navigation', { name: 'Điều hướng chính' }).getByRole('link', { name: 'Trợ lý AI', exact: true }).click()
  await title.waitFor()
  await snapshot(page, 'bl111-ai-desktop', title)
  console.log('PASS BL-111 route navigation, mobile keyboard focus, wallet reflow, minimized shopping AI and no financial/navigation overlay')
}


async function lostResponses(customer,checkout,key,variant,initialStock) {
  const before=walletBalance(12)
  assert.match(key,/^[a-f0-9-]{36}$/)
  const recorded=()=>sql("SELECT coalesce((SELECT order_id FROM public.checkout_requests WHERE idempotency_key='"+key+"'),0)")
  for (const fault of ['before','rollback']) {
    await assert.rejects(call(customer,'/orders/checkout',{method:'POST',body:checkout,key,fault}),/socket|ECONN|closed/i)
    assert.equal(recorded(),'0')
    assert.equal(stock(variant),initialStock)
    assert.equal(walletBalance(12),before)
  }
  await assert.rejects(call(customer,'/orders/checkout',{method:'POST',body:checkout,key,fault:'after'}),/socket|ECONN|closed/i)
  const id=safeId(Number(recorded()))
  assert.equal(stock(variant),initialStock-1)
  assert.equal(sql("SELECT count(*) FROM public.w03_journal WHERE event='ORDER_SPEND' AND order_id="+id),'1')
  assert.equal(sql('SELECT count(*) FROM public.payments WHERE order_id='+id),'1')
  await customer.reload()
  await customer.getByRole('region',{name:'Chi tiết ví'}).waitFor()
  const repeat=()=>post(customer,'/orders/checkout',checkout,key,200)
  const copies=await Promise.all([repeat(),repeat()])
  assert(copies.every(order=>order.id===id))
  assert.equal(stock(variant),initialStock-1)
  console.log('PASS W05 socket loss before request, rollback before commit, response lost after commit and safe retry')
  return copies[0]
}

async function threeRefunds(maker,clerk,seller,driver,origin,browser) {
  const {id,parcel_id}=JSON.parse(sql('SELECT row_to_json(f) FROM public.w05_driver_fee_debit f ORDER BY id DESC LIMIT 1'))
  const parcel=safeId(parcel_id), fee=safeId(id)
  const order=safeId(Number(sql('SELECT order_id FROM public.seller_orders WHERE id='+parcel)))
  const customer=await signIn(browser,origin,1,'/wallet')
  const balance=walletBalance(1)
  const sellerBefore=(await call(seller,'/finance/w04/wallet')).balances
  const driverBefore=(await call(driver,'/finance/w04/wallet')).balances
  const make=async (source_kind,source_id,amount_vnd)=>post(maker,'/admin/finance/w04/refunds',{
    source_kind,source_id:String(source_id),amount_vnd,reason:'fixture-w05-claim',evidence:'fixture-origin-ledger',
  },randomUUID(),201)
  const s=await make('SELLER_COMMISSION_REVENUE',parcel,2000)
  const f=await make('DRIVER_FEE',fee,2000)
  const c=await post(maker,'/admin/finance/w03/parcels/'+parcel+'/refund-cases',{
    kind:'REFUND',goods:10000,freight:0,seller_share:0,channel:'WALLET',funded_by:'PLATFORM',
    reason:'OTHER_VERIFIED',evidence_ref:'fixture-three-party',
  },randomUUID(),201)
  const action={decision:'APPROVE',amount_vnd:2000,evidence:'fixture-checked-three',reason:'fixture-matched-debit'}
  const review='/admin/finance/w04/refunds/'
  const driverDecision=review+f.id+'/decision',key=randomUUID()
  await post(maker,driverDecision,action,null,403)
  const decideDriver=fault=>call(clerk,driverDecision,{method:'POST',body:action,key,fault})
  for (const fault of ['before','rollback']) {
    await assert.rejects(decideDriver(fault),/socket|ECONN|closed/i)
    assert.equal(sql("SELECT count(*) FROM public.w03_journal WHERE order_id="+order+" AND event='DRIVER_FEE_REFUND'"),'0')
    assert.equal((await call(driver,'/finance/w04/wallet')).balances.available,driverBefore.available)
  }
  await Promise.all([
    post(clerk,review+s.id+'/decision',action),
    assert.rejects(decideDriver('after'),/socket|ECONN|closed/i),
    post(clerk,'/admin/finance/w03/order-refunds/'+c.case_id+'/decision',{
      status:'APPLIED',reason:'EVIDENCE_VERIFIED',evidence_ref:'fixture-three-checked',verified_amount:10000,
    }),
  ])
  await clerk.reload()
  const sameDecision=await Promise.all([decideDriver(),decideDriver()])
  assert(sameDecision.every(result=>result.id===f.id && result.status==='APPLIED'))
  assert.equal(walletBalance(1),balance+10000)
  const sellerAfter=(await call(seller,'/finance/w04/wallet')).balances
  const driverAfter=(await call(driver,'/finance/w04/wallet')).balances
  assert.equal(Number(sellerAfter.available)-Number(sellerBefore.available),2000)
  assert.equal(sellerAfter.restricted_funding,sellerBefore.restricted_funding)
  assert.equal(Number(driverAfter.available)-Number(driverBefore.available),2000)
  assert.equal(driverAfter.driver_reimbursement,driverBefore.driver_reimbursement)
  assert.equal(sql("SELECT count(*) FROM public.w03_journal WHERE order_id="+order+" AND event IN ('ORDER_REFUND','SELLER_WALLET_REFUND','DRIVER_FEE_REFUND')"),'3')
  await customer.goto('/orders/'+order)
  const refund=customer.getByRole('region',{name:'Hoàn tiền đơn hàng'})
  await refund.getByText('Tiền đã ghi nhận hoàn',{exact:true}).waitFor()
  await snapshot(customer,'w05-three-party-customer-1440',refund)
  console.log('PASS W05 Browser three roles on the same parcel, dual approval, concurrent replay and ledger caps')
}

test('W04.1 browser to FastAPI to PostgreSQL using signed mock payOS', {timeout:170000},async()=>{
  const server=await preview({build:{outDir:'dist/w041-test'},preview:{host:'127.0.0.1',port:0,proxy:{}},
    plugins:[{name:'w041-fixture-http-relay',configurePreviewServer(server){server.middlewares.use(relay)}}]})
  const origin='http://127.0.0.1:'+server.httpServer.address().port
  const browser=await chromium.launch({args:['--disable-background-networking']})
  if (artifacts) await mkdir(artifacts,{recursive:true})
  try {
    const customer=await signIn(browser,origin,12,'/wallet',360)
    const customerPage=customer.getByRole('region',{name:'Chi tiết ví'})
    await customerPage.getByText('Số dư khả dụng',{exact:true}).waitFor()
    assert.equal(walletBalance(12),0)
    await customer.getByRole('button',{name:'Nạp tiền',exact:true}).click()
    await customer.locator('#wallet-topup-amount').fill('1500000')
    const fundingReply=customer.waitForResponse(reply=>reply.url().endsWith('/wallet/fundings') && reply.request().method()==='POST')
    await customer.getByRole('button',{name:'Tạo mã VietQR'}).click()
    const funding=await (await fundingReply).json()
    assert.equal(funding.status,'PENDING')
    const event=providerEvent(new URL(funding.checkout_url).pathname.split('/').at(-1))
    for (let i=0;i<2;i++) await call(customer,'/payments/payos/webhook',{auth:false,method:'POST',body:event,status:204})
    assert.equal(walletBalance(12),1500000)
    assert.equal(sql("SELECT count(*) FROM public.external_payment_receipts WHERE transaction_id='W041-BROWSER-TOPUP'"),'1')
    await customer.reload()
    await customerPage.getByText(/1\.500\.000/).first().waitFor()
    await snapshot(customer,'customer-360',customerPage)

    const variant=safeId(Number(sql("SELECT v.id FROM public.product_variants v JOIN public.products p ON p.id=v.product_id WHERE p.name='Fixture checkout'")))
    const product=safeId(Number(sql('SELECT product_id FROM public.product_variants WHERE id='+variant)))
    const startStock=stock(variant)
    await post(customer,'/cart/items',{product_id:product,variant_id:variant,quantity:1})
    const checkout={recipient_name:'Khách Kiểm Thử',recipient_phone:'0900000012',shipping_address:'Địa chỉ fixture',
      shipping_city:'Ho Chi Minh City',shipping_district:'District 1',latitude:10.776,longitude:106.7,
      requested_delivery_date:sql("SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date"),
      requested_time_slot:'10:00-11:00',payment_method:'WALLET',delivery_type:'EXPRESS'}
    const idem=randomUUID()
    const order = w05 ? await lostResponses(customer,checkout,idem,variant,startStock) :
      await post(customer,'/orders/checkout',checkout,idem,201)
    assert.equal((await post(customer,'/orders/checkout',checkout,idem,200)).id,order.id)
    const orderId=safeId(order.id)
    assert.equal(stock(variant),startStock-1)
    const gross=Number(sql('SELECT amount FROM public.payments WHERE order_id='+orderId))
    const parcel=safeId(Number(sql('SELECT id FROM public.seller_orders WHERE order_id='+orderId)))
    assert.equal(walletBalance(12),1500000-gross)
    const maker=await signIn(browser,origin,15,'/admin?tab=sellerFinance')
    const admin=maker.getByRole('region',{name:'Đối soát ví'})
    await admin.getByText('Nghĩa vụ đã xác định',{exact:true}).waitFor()
    const clerk=await signIn(browser,origin,16,'/admin?tab=sellerFinance')
    const created=await post(maker,'/admin/finance/w03/parcels/'+parcel+'/refund-cases',{
      kind:'REFUND',goods:order.seller_orders[0].subtotal,freight:order.seller_orders[0].delivery.delivery_fee,
      seller_share:0,channel:'WALLET',funded_by:'PLATFORM',cancel_unfulfilled:true,
      reason:'OTHER_VERIFIED',evidence_ref:'fixture-checkout-cancel',
    },randomUUID(),201)
    const decision='/admin/finance/w03/order-refunds/'+created.case_id+'/decision'
    const body={status:'APPLIED',reason:'EVIDENCE_VERIFIED',evidence_ref:'fixture-checked-cancel',verified_amount:gross}
    await post(maker,decision,body,null,409)
    await post(clerk,decision,body)
    await post(clerk,decision,body)
    assert.equal(walletBalance(12),1500000)
    assert.equal(stock(variant),startStock)
    assert.equal(sql('SELECT status FROM public.orders WHERE id='+orderId),'CANCELLED')
    assert.equal(sql('SELECT status FROM public.payments WHERE order_id='+orderId),'REFUNDED')
    assert.equal(sql("SELECT count(*) FROM public.w03_journal WHERE event='ORDER_REFUND' AND order_id="+orderId),'1')
    await customer.goto('/orders/'+orderId)
    await customer.getByRole('region',{name:'Hoàn tiền đơn hàng'}).getByText('Tiền đã ghi nhận hoàn',{exact:true}).waitFor()
    console.log('PASS W04.1 browser real funding, checkout and refund with wallet/payment/inventory/journal comparison')

    const beneficiary=await signIn(browser,origin,2,'/wallet')
    const payerStart=walletBalance(2), buyerStart=walletBalance(1)
    const right=await post(maker,'/admin/finance/w041/order-overpayments',{
      transaction_id:'W041-BROWSER-PAYER',beneficiary_id:2,action:'RELEASE',
      payer_proof:'fixture-browser-bank-payer',entitlement_proof:'fixture-browser-right',
    },randomUUID(),201)
    const scope='/finance/w041/order-overpayments'
    const decisionPath='/admin/finance/w03/funding-reviews/'+right.id+'/decision'
    const approve={decision:'APPROVE',amount_vnd:55000,reason:'fixture-reviewed',evidence:'fixture-independent-check',evidence_version:right.evidence_version}
    await post(clerk,decisionPath,approve,null,409)
    assert.equal((await call(beneficiary,scope)).items.filter(item=>item.id===right.id).length,1)
    await beneficiary.reload()
    const excess=beneficiary.getByRole('region',{name:'Chi tiết ví'}).locator('details').filter({hasText:'Khoản thanh toán thừa đã đối chiếu quyền nhận'})
    await excess.locator('summary').click()
    const consent=excess.locator('li').filter({has:beneficiary.getByRole('button',{name:'Đồng ý nhận khoản thừa'})})
    await consent.getByRole('checkbox').check()
    await consent.getByRole('button',{name:'Đồng ý nhận khoản thừa'}).click()
    await consent.waitFor({state:'hidden'})
    await clerk.reload()
    const checkerPanel=clerk.getByRole('region',{name:'Đối soát ví'})
    const checkerRow=checkerPanel.locator('.w04Records > li').filter({hasText:'Hồ sơ W041-BROWSER-PAYER'})
    await checkerRow.locator(':scope > details > summary').click()
    const checkerForm=checkerRow.locator('form').filter({has:clerk.getByRole('button',{name:'Xác nhận kết quả'})})
    await checkerForm.getByLabel('Số tiền đã kiểm chứng (VND)').fill('55000')
    await checkerForm.getByLabel('Mã lý do').fill('fixture-browser-checked')
    await checkerForm.getByLabel('Mã chứng từ').fill('fixture-browser-independent')
    reviewFixtureChange('close')
    await checkerForm.getByRole('button',{name:'Xác nhận kết quả'}).click()
    await checkerPanel.getByRole('alert').filter({hasText:'Quyết định tài chính đang khóa.'}).waitFor()
    await checkerRow.getByText('Phê duyệt giao dịch tài chính đang khóa.',{exact:true}).waitFor()
    assert.equal(await checkerForm.getByLabel('Kết quả kiểm chứng').inputValue(),'')
    assert(await checkerForm.getByRole('button',{name:'Xác nhận kết quả'}).isDisabled())
    assert.equal(await clerk.evaluate(id=>localStorage.getItem('flowerai.finance.v1.16.w04-decision-'+id),right.id),null)
    assert.equal(walletBalance(2),payerStart)
    await snapshot(clerk,'review-decision-locked',checkerRow)
    reviewFixtureChange('open')
    reviewFixtureChange('expire')
    await checkerPanel.getByRole('button',{name:'Cập nhật đối soát'}).click()
    await checkerRow.getByText('Cần xác minh lại trước khi duyệt.',{exact:true}).waitFor()
    assert.equal(await checkerForm.getByLabel('Kết quả kiểm chứng').inputValue(),'')
    const expired=await post(clerk,decisionPath,approve,null,409)
    assert.equal(expired.detail,'W084_REVIEW_VERIFICATION_EXPIRED')
    await snapshot(clerk,'review-evidence-expired',checkerRow)
    console.log('PASS W08.4.2 browser stale lock, actionable error, no stale intent, explicit choice, and expired evidence')
    await maker.reload()
    const reviewItem=admin.locator('.w04Records > li').filter({hasText:'Hồ sơ W041-BROWSER-PAYER'})
    await reviewItem.locator(':scope > details > summary').click()
    await reviewItem.getByText('Tái xác minh khoản thu',{exact:true}).click()
    const renewal=reviewItem.locator('form').filter({has:maker.getByRole('button',{name:'Lưu xác minh và chờ duyệt'})})
    await renewal.getByLabel('Mã chủ ví đã kiểm tra').fill('2')
    await renewal.getByLabel('Số tiền đã đối chiếu (VND)').fill('55000')
    await renewal.getByLabel('Mã lý do').fill('fixture-browser-recheck')
    await renewal.getByLabel('Mã chứng từ').fill('fixture-browser-renewed-proof')
    const renewed=maker.waitForResponse(reply=>reply.url().endsWith('/verifications'))
    await renewal.getByRole('button',{name:'Lưu xác minh và chờ duyệt'}).click()
    const renewedResponse=await renewed
    assert.equal(renewedResponse.status(),201)
    const currentVersion=(await renewedResponse.json()).evidence_version
    assert.equal(currentVersion,right.evidence_version+1)
    assert.equal((await post(clerk,decisionPath,approve,null,409)).detail,'W084_REVIEW_EVIDENCE_VERSION_CHANGED')
    await post(clerk,decisionPath,{...approve,evidence_version:currentVersion})
    console.log('PASS W08.4 browser renewal form, stale decision refused and independent new version recorded')
    assert.equal(walletBalance(2),payerStart+55000)
    assert.equal(walletBalance(1),buyerStart)
    await beneficiary.reload()
    await excess.locator('summary').click()
    await excess.getByText(/55\.000.*Đã giải phóng/).first().waitFor()
    await snapshot(beneficiary,'verified-payer-1440',excess)
    console.log('PASS W04.1 browser verified third-party payer consent and credit; order owner unchanged')

    async function orderConsent(page,parcelId,channel) {
      const parent=safeId(Number(sql('SELECT order_id FROM public.seller_orders WHERE id='+parcelId)))
      const actor=(await call(page,'/auth/me')).id
      const initial=walletBalance(actor)
      const made=await post(maker,'/admin/finance/w03/parcels/'+parcelId+'/refund-cases',{
        kind:'REFUND',goods:15000,freight:0,seller_share:0,channel,funded_by:'PLATFORM',
        reason:'OTHER_VERIFIED',evidence_ref:'fixture-browser-consented-'+channel,
      },randomUUID(),201)
      await page.goto('/orders/'+parent)
      const section=page.getByRole('region',{name:'Hoàn tiền đơn hàng'})
      const consentForm=section.locator('form').filter({hasText:/Tôi đồng ý/})
      await consentForm.getByRole('checkbox').check()
      await consentForm.getByRole('button',{name:'Đồng ý nhận về ví'}).click()
      await consentForm.waitFor({state:'hidden'})
      await post(clerk,'/admin/finance/w03/order-refunds/'+made.case_id+'/decision',{
        status:'APPLIED',reason:'EVIDENCE_VERIFIED',evidence_ref:'fixture-checked-'+channel,verified_amount:15000,
      })
      assert.equal(walletBalance(actor),initial+15000)
      assert.match(made.case_id,/^[a-f0-9]{32}$/)
      assert.equal(sql("SELECT count(*) FROM public.w03_journal WHERE event='ORDER_REFUND' AND refund_case_id='"+made.case_id+"'"),'1')
      assert.equal(sql('SELECT status FROM public.payments WHERE order_id='+parent),'PARTIALLY_REFUNDED')
    }
    const payosParcel=safeId(Number(sql("SELECT s.id FROM public.seller_orders s JOIN orders o ON o.id=s.order_id JOIN payments p ON p.order_id=o.id WHERE o.customer_id=12 AND p.method='PAYOS'")))
    const codParcel=safeId(Number(sql("SELECT s.id FROM public.seller_orders s JOIN orders o ON o.id=s.order_id JOIN payments p ON p.order_id=o.id JOIN seller_settlements t ON t.seller_order_id=s.id WHERE o.customer_id=2 AND p.method='COD' AND t.custody='PLATFORM'")))
    await orderConsent(customer,payosParcel,'PAYOS')
    await orderConsent(beneficiary,codParcel,'COD')
    const unpaid=safeId(Number(sql("SELECT s.id FROM public.seller_orders s JOIN orders o ON o.id=s.order_id JOIN payments p ON p.order_id=o.id WHERE o.customer_id=12 AND p.method='COD'")))
    await post(maker,'/admin/finance/w03/parcels/'+unpaid+'/refund-cases',{
      kind:'REFUND',goods:15000,freight:0,seller_share:0,channel:'COD',funded_by:'PLATFORM',
      reason:'OTHER_VERIFIED',evidence_ref:'fixture-cod-unpaid',
    },randomUUID(),409)
    assert.equal(sql("SELECT count(*) FROM public.financial_cases WHERE kind='REFUND' AND parcel_id="+unpaid),'0')
    console.log('PASS W04.1 browser PAYOS and collected COD consent, rejected unpaid COD')

    const seller=await signIn(browser,origin,10,'/seller?tab=finance')
    const sellerBefore=(await call(seller,'/finance/w04/wallet')).balances
    const commissionParcel=safeId(Number(sql("SELECT max(seller_order_id) FROM public.seller_settlements WHERE commission=5000")))
    const reimburse=async (source_kind,source_id,amount_vnd)=>{
      const endpoint='/admin/finance/w04/refunds'
      const item=await post(maker,endpoint,{source_kind,source_id:String(source_id),amount_vnd,
        reason:'fixture-w041-source',evidence:'fixture-w041-original'},randomUUID(),201)
      const confirmation={decision:'APPROVE',amount_vnd,reason:'fixture-w041-review',evidence:'fixture-w041-checked'}
      await post(maker,endpoint+'/'+item.id+'/decision',confirmation,null,403)
      await post(clerk,endpoint+'/'+item.id+'/decision',confirmation)
      return item.id
    }
    await reimburse('SELLER_COMMISSION_REVENUE',commissionParcel,5000)
    const sellerAfter=(await call(seller,'/finance/w04/wallet')).balances
    assert.equal(Number(sellerAfter.available)-Number(sellerBefore.available),5000)
    assert.equal(sellerAfter.restricted_funding,sellerBefore.restricted_funding)
    assert.equal(sql("SELECT sum(amount_vnd) FROM public.w03_journal WHERE event='SELLER_WALLET_REFUND' AND credit_account='SELLER_REVENUE' AND parcel_id="+commissionParcel),'5000')
    await seller.reload()
    const sellerPage=seller.getByRole('region',{name:'Chi tiết ví'})
    await sellerPage.getByText('Vốn tự nạp khả dụng',{exact:true}).waitFor()
    await snapshot(seller,'seller-1440',sellerPage)
    const driver=await signIn(browser,origin,11,'/driver',360)
    const driverBefore=(await call(driver,'/finance/w04/wallet')).balances
    const fixtureJob=safeId(Number(sql("SELECT max(job_id) FROM public.cod_failed_advance_events WHERE action='APPROVE'")))
    await reimburse('DRIVER_COD_ADVANCE',fixtureJob,20000)
    const driverAfter=(await call(driver,'/finance/w04/wallet')).balances
    assert.equal(driverAfter.available,driverBefore.available)
    assert.equal(Number(driverAfter.driver_reimbursement)-Number(driverBefore.driver_reimbursement),20000)
    await driver.locator('.driverTabs').getByRole('button',{name:'Thu nhập',exact:true}).click()
    console.log('PASS W04.1 browser Seller fee and Driver COD advance into distinct sources')
    const driverPage=driver.getByRole('region',{name:'Chi tiết ví'})
    await driverPage.getByText('Hoàn ứng ghi vào ví riêng',{exact:true}).waitFor()
    await snapshot(driver,'driver-360',driverPage)
    for (const page of [customer,seller,driver]) await call(page,'/admin/finance/w04/overview',{status:403})
    if (w05) {
      await threeRefunds(maker,clerk,seller,driver,origin,browser)
      await customer.goto('/wallet')
      for (const [role,page,region] of [['customer',customer,customerPage],['seller',seller,sellerPage],
        ['driver',driver,driverPage],['admin',maker,admin]]) {
        for (const width of [360,390,768,1024,1440]) {
          await page.setViewportSize({width,height:900})
          if (role==='admin') {
            assert(await page.locator('.admin-tab-count').evaluateAll(badges=>badges.every(badge=>{
              const text=document.createRange()
              text.selectNodeContents(badge)
              return text.getClientRects().length<=1
            })),`Admin counters wrap at ${width}px`)
          }
          await snapshot(page,'w05-'+role+'-'+width,region)
        }
      }
      await verifyAiNavigation(customer)
      await verifySellerTabs(seller, origin)
      console.log('PASS BL-118 Seller keyboard tabs, one Tab stop and labelled panel')
    }
    const final=await call(clerk,'/admin/finance/w04/overview')
    assert.deepEqual(final.problems,[])
    assert.equal(final.journal_debit_vnd,final.journal_credit_vnd)
    await snapshot(maker,'admin-1440',admin)
    await admin.getByRole('button',{name:'Thiếu chứng từ gốc'}).click()
    const missing=admin.getByText('Phí tài xế · Cần đối soát',{exact:true})
    await missing.waitFor()
    await snapshot(maker,'provenance-review-1440',missing)
    console.log('PASS W04.1 browser four real roles, Financial Admin RBAC and net liability projection')
  } finally {
    await browser.close()
    await server.close()
  }
})
