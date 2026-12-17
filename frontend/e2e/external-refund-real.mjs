import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {execFile} from 'node:child_process'
import {promisify} from 'node:util'
import {chromium} from 'playwright'
const run=promisify(execFile),[container,out]=process.argv.slice(2)
assert(/^flower-marketplace-pg-[a-f0-9]+-tests$/.test(container))
const meta=JSON.parse(await fs.readFile(path.join(out,'browser-ready.json'),'utf8'))
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..')
process.env.VITE_COMMERCIAL_LIVE='true';process.env.VITE_ACADEMIC_DEMO='false'
const {createServer}=await import('vite'),vite=await createServer({root,server:{host:'127.0.0.1',port:0},logLevel:'error'});await vite.listen()
const origin=`http://127.0.0.1:${vite.httpServer.address().port}`,calls=[],errors=[],consoleErrors=[],cases=[],submitDiagnostics=[]
const tokenScript="import os,psycopg;from types import SimpleNamespace;from app.auth import create_token;c=psycopg.connect(os.environ['CATALOG_UPGRADE_POSTGRES_URL']);uid,role,sv=c.execute('SELECT id,role,session_version FROM users WHERE id=1').fetchone();print(create_token(SimpleNamespace(id=uid,role=role,session_version=sv)))"
const token=(await run('docker',['exec',container,'python','-c',tokenScript])).stdout.trim()
const bridge="import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=20);c.request(r['method'],r['path'],body=base64.b64decode(r['body']),headers=r['headers']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const executablePath=meta.browser==='edge'?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
 :'C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({executablePath})
const context=await browser.newContext({extraHTTPHeaders:{Authorization:`Bearer ${token}`},viewport:{width:390,height:900},timezoneId:'Asia/Bangkok'})
const page=await context.newPage();page.on('pageerror',error=>errors.push(error.message));page.on('console',msg=>{if(msg.type()==='error')consoleErrors.push(msg.text());if(msg.type()==='debug'&&/^finance-submit-(blocked|entered)/.test(msg.text()))submitDiagnostics.push({at:new Date().toISOString(),message:msg.text()})})
let dropped=false
await page.route('**/*',async route=>{
 const req=route.request(),url=new URL(req.url());if(url.origin!==origin)return route.abort()
 if(!url.pathname.startsWith('/api/'))return route.continue()
 if(meta.shipping_reversal&&req.method()!=='GET'){
  assert(req.method()==='POST'&&(
    url.pathname==='/api/v1/admin/finance/confirmation'||
    url.pathname===`/api/v1/admin/external-parcels/${meta.parcel}/claims/events`||
    url.pathname===`/api/v1/admin/finance/parcels/${meta.parcel}/reconciliation`||
    /^\/api\/v1\/admin\/finance\/reconciliation\/[a-f0-9]{32}\/decision$/u.test(url.pathname)
  ),`Unexpected TEST write ${url.pathname}`)
 }
 const payload={method:req.method(),path:url.pathname+url.search,headers:req.headers(),body:Buffer.from(req.postDataBuffer()||[]).toString('base64')}
 const response=JSON.parse((await run('docker',['exec',container,'python','-c',bridge,JSON.stringify(payload)],{maxBuffer:3000000})).stdout)
 let operation
 if(payload.method==='POST'&&payload.path.endsWith('/decision')){const body=JSON.parse(req.postData()||'{}');if(['APPROVED','PROCESSING','APPLIED'].includes(body.status))operation=body.status}
 calls.push({method:payload.method,path:payload.path,status:response.status,...(operation?{operation}:{})})
 if(!dropped&&payload.method==='POST'&&payload.path.endsWith('/decision')&&operation==='APPLIED'&&response.status===200){dropped=true;return route.fulfill({status:503,json:{detail:'TEST mất xác nhận sau commit; hãy tải lại đối soát.'}})}
 await route.fulfill({status:response.status,headers:Object.fromEntries(Object.entries(response.headers).filter(([k])=>!['transfer-encoding','content-length','connection'].includes(k.toLowerCase()))),body:Buffer.from(response.body,'base64')})
})
async function confirm(){await page.getByLabel('Mật khẩu Admin',{exact:false}).fill('Synthetic-stepup-test-only');await page.getByRole('button',{name:'Xác nhận thao tác',exact:true}).click()}
async function widths(label){for(const width of [1920,1366,1024,768,390,360]){await page.setViewportSize({width,height:900});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`overflow${width}`);if(await page.getByRole('dialog').isVisible()){
 const box=await page.getByRole('dialog').boundingBox();assert(box.x>=0&&box.x+box.width<=width+1)
 for(const input of await page.getByRole('dialog').locator('input,button').all())assert((await input.boundingBox()).height>=44)
 }await page.screenshot({path:path.join(out,`${label}-${width}.png`),fullPage:true})}}
async function safeFormTrace(form,label){
 const trace=await form.evaluate(element=>({valid:element.checkValidity(),elements:[...element.elements].map(input=>({
  name:input.name||'',type:input.type||input.tagName.toLowerCase(),disabled:Boolean(input.disabled||input.matches(':disabled')),required:Boolean(input.required),readOnly:Boolean(input.readOnly),willValidate:Boolean(input.willValidate),
  validity:input.validity?Object.fromEntries(['valid','valueMissing','typeMismatch','patternMismatch','tooLong','tooShort','rangeUnderflow','rangeOverflow','stepMismatch','badInput','customError'].map(key=>[key,input.validity[key]])):null,
  validationMessage:input.type==='password'?'[REDACTED]':input.validationMessage||''
 }))}))
 await fs.writeFile(path.join(out,label+'-form-validity.json'),JSON.stringify(trace,null,2));return trace
}

async function checkFreightReversal(){
 await page.goto(origin+'/e2e/external-refund-real.html?parcel='+meta.parcel)
 const claim=page.getByRole('region',{name:`Hồ sơ giao nhận kiện ${meta.parcel}`,exact:true})
 await claim.getByLabel('Hồ sơ cần thao tác',{exact:true}).selectOption(String(meta.claim_root))
 await claim.getByLabel('Thao tác hồ sơ',{exact:true}).selectOption('RESOLVE')
 await claim.getByLabel('Kết luận',{exact:true}).selectOption('REFUND_AUTHORIZED')
 await claim.getByLabel('Trách nhiệm',{exact:true}).selectOption('CARRIER')
 await claim.getByRole('checkbox',{name:/^Chứng từ 1 ·/u}).check()
 await claim.getByLabel('Tiền hàng đề nghị hoàn (VND)',{exact:true}).fill('0')
 await claim.getByLabel('Cước đề nghị hoàn (VND)',{exact:true}).fill('0')
 await claim.getByLabel('Đảo tài trợ cước của sàn (VND)',{exact:false}).fill('12000')
 await claim.getByLabel('Ghi chú hồ sơ',{exact:true}).fill('Đối chiếu chứng từ sự cố hãng. Xác nhận đảo 12.000 đồng hỗ trợ vận chuyển trên TEST.')
 const response=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/claims/events'))
 await claim.getByRole('button',{name:'Kết luận hồ sơ',exact:true}).click()
 await page.getByRole('dialog').getByText(/Đảo tài trợ cước sàn/u).waitFor()
 await confirm()
 const resolved=await response
 assert.equal(resolved.status(),200)
 const {event_id}=await resolved.json()
 const intake=page.locator('form').filter({has:page.getByLabel('Mã kiện',{exact:true})})
 await intake.getByLabel('Mã kiện',{exact:true}).fill(String(meta.parcel))
 await intake.getByLabel('Loại hồ sơ',{exact:true}).selectOption('REFUND')
 await intake.getByLabel('Mã chứng từ nội bộ',{exact:true}).fill('test-reversal-evidence')
 await intake.getByLabel('Kết luận hoàn có chứng từ',{exact:true}).selectOption(String(event_id))
 await intake.getByLabel('Đảo tài trợ cước của sàn (VND)',{exact:false}).fill('12000')
 await intake.getByLabel('Hoàn phí giao (VND)',{exact:true}).fill('0')
 await intake.getByLabel('Kênh hoàn',{exact:true}).selectOption('PAYOS')
 const accepted=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/reconciliation'))
 await intake.getByRole('button',{name:'Lập hồ sơ đối soát',exact:true}).click()
 assert.equal((await accepted).status(),201)
 const row=page.locator('article[id^="finance-case-"]').filter({hasText:`Kiện #${meta.parcel}`})
 await row.getByRole('option',{name:'Duyệt điều chỉnh tài trợ',exact:true}).waitFor({state:'attached'})
 await row.getByLabel('Thao tác',{exact:true}).selectOption('APPROVED')
 await row.getByRole('button',{name:'Lưu thao tác',exact:true}).click()
 await page.getByRole('dialog').getByText(/Đảo tài trợ cước sàn/u).waitFor()
 await confirm()
 await row.getByText('Đã duyệt · Chờ ghi điều chỉnh',{exact:true}).waitFor()
 assert.equal(await row.getByRole('option',{name:'Ghi nhận đang xử lý',exact:true}).count(),0)
 await row.getByLabel('Thao tác',{exact:true}).selectOption('APPLIED')
 assert.equal(await row.getByLabel('Mã giao dịch ngân hàng',{exact:true}).count(),0)
 const confirmButton=row.getByRole('button',{name:'Lưu thao tác',exact:true})
 await confirmButton.click()
 await confirm()
 await page.getByText('TEST mất xác nhận sau commit; hãy tải lại đối soát.',{exact:false}).waitFor()
 await page.getByRole('button',{name:'Tải lại',exact:true}).click()
 const status=page.getByLabel('Lọc theo trạng thái',{exact:true})
 await status.selectOption('APPLIED')
 await page.getByRole('button',{name:'Lọc hồ sơ',exact:true}).click()
 await row.getByText('Đã đảo tài trợ cước',{exact:true}).waitFor()
 await row.getByText('Không có giao dịch hoàn',{exact:true}).waitFor()
 assert.equal(await row.getByText('Kênh hoàn',{exact:true}).count(),0)
 for(const width of [320,360,390,768,1024,1440]){
   await page.setViewportSize({width,height:900})
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`overflow at ${width}px`)
   await row.screenshot({path:path.join(out,`freight-reversal-${meta.browser}-${width}.png`)})
 }
 assert.deepEqual(errors,[])
 assert.deepEqual(calls.filter(c=>c.operation).map(c=>c.operation),['APPROVED','APPLIED'])
 assert(dropped)
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({
  status:'PASS',browser:meta.browser,version:browser.version(),views:[320,360,390,768,1024,1440],
  cases:['Admin bound step-up authorizes and applies 12000 VND funding reversal with zero customer cash',
   'One commit before dropped acknowledgement; explicit read through the Admin reconciliation list',
   'No bank movement form or provider transfer for the zero-cash operation'],calls,errors},null,2))
}
try{
 if(meta.shipping_reversal)await checkFreightReversal()
 else{
 await page.goto(origin+'/e2e/external-refund-real.html?parcel='+meta.parcel)
 const claim=page.getByRole('region',{name:`Hồ sơ giao nhận kiện ${meta.parcel}`,exact:true})
 await claim.getByLabel('Hồ sơ cần thao tác',{exact:true}).selectOption(String(meta.claim_root))
 await claim.getByLabel('Thao tác hồ sơ',{exact:true}).selectOption('RESOLVE')
 await claim.getByLabel('Kết luận',{exact:true}).selectOption('REFUND_AUTHORIZED')
 await claim.getByLabel('Trách nhiệm',{exact:true}).selectOption('CARRIER')
 // Locate the real private document by its position in actual protected API
 // metadata; only the shared UI checkbox is used to cite the evidence.
 const actualClaim=JSON.parse((await run('docker',['exec',container,'python','-c',bridge,JSON.stringify({method:'GET',path:`/api/v1/admin/external-parcels/${meta.parcel}/claims`,headers:{Authorization:`Bearer ${token}`},body:''})],{maxBuffer:3000000})).stdout)
 assert.equal(actualClaim.status,200)
 const documents=JSON.parse(Buffer.from(actualClaim.body,'base64').toString()).documents
 const documentIndex=documents.findIndex(document=>document.id===meta.invoice_document)
 assert(documentIndex>=0,'Genuine private invoice must be visible to this Admin')
 await claim.getByRole('checkbox',{name:new RegExp('^Chứng từ '+(documentIndex+1)+' ·')}).check()
 await claim.getByRole('spinbutton',{name:/^Số lượng /}).fill('1')
 await claim.getByLabel('Tiền hàng đề nghị hoàn (VND)',{exact:true}).waitFor()
 await page.waitForFunction(()=>[...document.querySelectorAll('.externalClaimForm input')].some(input=>input.readOnly&&input.value==='400000'))
 assert.equal(await claim.getByLabel('Tiền hàng đề nghị hoàn (VND)',{exact:true}).inputValue(),'400000')
 await claim.getByLabel('Cước đề nghị hoàn (VND)',{exact:true}).fill('0')
 await claim.getByLabel('Ghi chú hồ sơ',{exact:true}).fill('Xác minh hàng hỏng một đơn vị và chứng từ TEST, tiếp tục giữ nghĩa vụ hoàn.')
 // No viewport change/full-page screenshot before either first claim write or
 // first intake write: native focus-scroll interaction was isolated separately.
 await page.screenshot({path:path.join(out,'refund-claim-before-resolve-390.png'),fullPage:false})
 const resolved=page.waitForResponse(response=>response.request().method()==='POST'&&new URL(response.url()).pathname===`/api/v1/admin/external-parcels/${meta.parcel}/claims/events`,{timeout:20000})
 resolved.catch(()=>{})
 await claim.getByRole('button',{name:'Kết luận hồ sơ',exact:true}).click({timeout:5000})
 await page.getByRole('dialog').waitFor();await confirm()
 const resolutionResponse=await resolved;assert.equal(resolutionResponse.status(),200)
 const resolution=await resolutionResponse.json();assert(Number.isSafeInteger(resolution.event_id));meta.resolution_id=resolution.event_id
 await claim.getByText('Đã ghi nhận. Kết luận hoàn tiền chưa phải xác nhận đã chuyển tiền.',{exact:true}).waitFor()
 cases.push('Actual shared Admin claim workspace selects claimed quantity1 and protected evidence; Backend original-checkout preview400000; request-bound step-up authorizes exact refund units, without recording a payment')
 const intake=page.locator('form').filter({has:page.getByLabel('Mã kiện',{exact:true})})
 await intake.getByLabel('Mã kiện',{exact:true}).fill(String(meta.parcel))
 await intake.getByLabel('Loại hồ sơ',{exact:true}).selectOption('REFUND')
 await intake.getByLabel('Mã chứng từ nội bộ',{exact:true}).fill('test-browser-unit-refund')
 await intake.getByRole('spinbutton',{name:/^Số lượng hoàn /}).fill('1')
 await page.waitForFunction(()=>document.querySelector('input[name="goods"]')?.value==='400000'&&document.querySelector('input[name="seller_share"]')?.value==='380000')
 assert.equal(await intake.getByLabel('Hoàn tiền hàng (VND)',{exact:true}).inputValue(),'400000')
 assert.equal(await intake.getByLabel('Phần Seller chịu (VND)',{exact:true}).inputValue(),'380000')
 await intake.getByLabel('Kết luận hoàn có chứng từ',{exact:true}).selectOption(String(meta.resolution_id))
 await intake.getByLabel('Hoàn phí giao (VND)',{exact:true}).fill('0')
 await intake.getByLabel('Kênh hoàn',{exact:true}).selectOption('PAYOS')
 // Controlled comparison: keep the initial viewport/focus geometry before
 // the first write; six-width/full-page qualification follows at approval/final.
 await page.screenshot({path:path.join(out,'refund-unit-intake-390.png'),fullPage:false})
 await intake.evaluate(form=>{
  window.__refundSubmitEvents=[]
  const intakeButton=[...form.querySelectorAll('button')].find(button=>button.textContent.trim()==='Lập hồ sơ đối soát')
  for(const type of ['pointerdown','pointerup','mousedown','mouseup','click','submit'])document.addEventListener(type,event=>{
   const target=event.target,button=target.closest?.('button'),rect=intakeButton?.getBoundingClientRect()
   window.__refundSubmitEvents.push({type,targetTag:target.tagName||'',buttonText:button===intakeButton?'Lập hồ sơ đối soát':button?'[other button]':null,targetIsIntakeButton:target===intakeButton,insideIntakeButton:!!intakeButton?.contains(target),formIsIntake:target===form||target.form===form||button?.form===form,clientY:event.clientY??null,scrollY,buttonRectY:rect?.y??null,buttonHeight:rect?.height??null,defaultPrevented:event.defaultPrevented})
  },{capture:true})
 })
 const validity=await safeFormTrace(intake,'refund-intake-before-submit')
 assert.equal(validity.valid,true,JSON.stringify(validity.elements.filter(input=>input.willValidate&&!input.validity?.valid)))
 const intakeButton=intake.getByRole('button',{name:'Lập hồ sơ đối soát',exact:true})
 await intakeButton.scrollIntoViewIfNeeded()
 // Screenshots and six viewport changes can leave native smooth scrolling in
 // progress. Observe completion without altering CSS, controls or click input.
 await intakeButton.evaluate(button=>new Promise((resolve,reject)=>{
  const started=performance.now();let previous=null,stableSince=started
  function frame(now){
   const box=button.getBoundingClientRect(),current=[scrollX,scrollY,box.x,box.y,box.width,box.height]
   const visible=box.width>0&&box.height>0&&box.x+box.width/2>0&&box.x+box.width/2<innerWidth&&box.y+box.height/2>0&&box.y+box.height/2<innerHeight
   const stable=previous&&current.every((value,index)=>Math.abs(value-previous[index])<.1)
   if(!stable||!visible)stableSince=now
   previous=current
   if(visible&&now-stableSince>=500)return resolve()
   if(now-started>=3000)return reject(new Error('Intake button scroll did not stabilize inside viewport'))
   requestAnimationFrame(frame)
  }
  requestAnimationFrame(frame)
 }))
 const accepted=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===`/api/v1/admin/finance/parcels/${meta.parcel}/reconciliation`,{timeout:10000})
 accepted.catch(()=>{}) // Keep response rejection from masking an earlier click/actionability failure.
 await intakeButton.click({timeout:5000})
 assert.equal((await accepted).status(),201)
 const caseRow=page.locator('article[id^="finance-case-"]').filter({hasText:`Kiện #${meta.parcel}`})
 await caseRow.waitFor()
 await caseRow.getByText('Yêu cầu hoàn · Đang giữ chỗ',{exact:true}).waitFor()
 cases.push('Actual Admin quantity1 selection → Backend checkout preview400000 cash/380000 Seller share → pending reservation for one of two purchased units; original-channel freight0')
 await caseRow.getByLabel('Thao tác',{exact:true}).selectOption('APPROVED')
 await caseRow.getByRole('button',{name:'Lưu thao tác',exact:true}).click();await page.getByRole('dialog').waitFor();await widths('refund-approval-confirmation');await confirm()
 await caseRow.getByText('Đã duyệt · Chưa xác nhận hoàn',{exact:true}).waitFor()
 await caseRow.getByLabel('Thao tác',{exact:true}).selectOption('PROCESSING')
 await caseRow.getByLabel('Mã chứng từ',{exact:true}).fill('test-browser-refund-processing')
 await caseRow.getByRole('button',{name:'Lưu thao tác',exact:true}).click();await confirm()
 await caseRow.getByText('Đang xử lý · Tiếp tục giữ chỗ',{exact:true}).waitFor()
 const optionTrace=await caseRow.getByLabel('Thao tác',{exact:true}).evaluate(select=>[...select.options].map(option=>({text:option.textContent.trim(),disabled:option.disabled,hasDisabledAttr:option.hasAttribute('disabled'),ariaDisabled:option.getAttribute('aria-disabled'),selectAria:select.getAttribute('aria-label')})))
 await fs.writeFile(path.join(out,'refund-processing-options.json'),JSON.stringify(optionTrace,null,2))
 const rejectionOption=caseRow.getByRole('option',{name:'Từ chối',exact:true})
 const playwrightDisabled=await rejectionOption.isDisabled()
 const nativeDisabled=await rejectionOption.evaluate(option=>option.disabled)
 await fs.writeFile(path.join(out,'refund-processing-reject-disability.json'),JSON.stringify({playwrightDisabled,nativeDisabled,processingTextVisible:await caseRow.getByText('Đang xử lý · Tiếp tục giữ chỗ',{exact:true}).isVisible()},null,2))
 // Preserve the actual native HTML safety contract. Record a Playwright
 // discrepancy only when the native option and attribute independently agree.
 if(!playwrightDisabled&&nativeDisabled&&optionTrace.find(option=>option.text==='Từ chối')?.hasDisabledAttr)assert.equal(nativeDisabled,true)
 else assert.equal(playwrightDisabled,true)
 cases.push('Exact Admin step-up approval remains unexecuted, then PROCESSING retains reservation and disables rejection; no automatic second attempt')
 await caseRow.getByLabel('Thao tác',{exact:true}).selectOption('APPLIED')
 await caseRow.getByLabel('Mã chứng từ',{exact:true}).fill('test-browser-refund-unit-proof')
 await caseRow.getByLabel('Mã giao dịch ngân hàng',{exact:true}).fill('test-browser-unit-'+crypto.randomUUID())
 await caseRow.getByLabel('Số tiền trên chứng từ (VND)',{exact:true}).fill('400000')
 await caseRow.getByLabel('Ảnh chứng từ (tối đa 2 MB)',{exact:true}).setInputFiles({name:'synthetic-proof.png',mimeType:'image/png',buffer:Buffer.from(meta.synthetic_png,'base64')})
 await caseRow.getByRole('button',{name:'Lưu thao tác',exact:true}).click();await confirm()
 await page.getByText('TEST mất xác nhận sau commit; hãy tải lại đối soát.',{exact:false}).waitFor()
 assert.equal(calls.filter(c=>c.operation==='APPLIED').length,1)
 // Explicit read refreshes reconcile the acknowledged state. Never retry POST.
 await page.getByRole('button',{name:'Tải lại',exact:true}).click()
 await page.getByRole('button',{name:'Lọc hồ sơ',exact:true}).click()
 await caseRow.waitFor({state:'hidden'})
 await intake.getByText(/Số lượng hoàn .*đang giữ 0, đã hoàn 1, còn 1/).waitFor()
 assert.equal(await intake.getByRole('spinbutton',{name:/^Số lượng hoàn /}).inputValue(),'')
 assert.equal(await intake.getByLabel('Hoàn tiền hàng (VND)',{exact:true}).inputValue(),'0')
 assert.equal(await intake.getByLabel('Phần Seller chịu (VND)',{exact:true}).inputValue(),'0')
 assert.equal(calls.filter(c=>c.operation==='APPLIED').length,1)
 cases.push('Actual manually verified TEST original-channel refund400000 commits once; simulated503 acknowledgement loss; explicit GET reload/filter removes pending case without POST retry')
 const candidate=page.locator('details').filter({has:page.locator('summary').filter({hasText:`Kiện #${meta.parcel} ·`})}).first()
 await candidate.locator('summary').click()
 await candidate.getByLabel('Chi phí giao đã xác minh (VND)',{exact:true}).fill('55000')
 await candidate.getByLabel('Ảnh chứng từ chi phí hãng',{exact:true}).selectOption('external-doc:'+meta.invoice_document)
 assert.equal(await candidate.getByLabel('Số tiền xác minh (VND)',{exact:true}).inputValue(),'900000')
 await candidate.getByRole('button',{name:'Ghi nhận quyết toán',exact:true}).click();await confirm()
 await page.getByText('Kiện đã quyết toán',{exact:true}).waitFor()
 const history=page.locator('details').filter({has:page.locator('summary').getByText('Kiện đã quyết toán',{exact:true})})
 await history.locator('summary').click()
 const settled=history.locator('li').filter({hasText:`#${meta.parcel} · Ghi có`})
 assert((await settled.innerText()).replace(/[\s\u00a0\u202f]/g,'').includes('480.000'))
 assert.equal(calls.filter(c=>c.method==='POST'&&c.path===`/api/v1/admin/finance/settlements/${meta.parcel}`).length,1)
 cases.push('After verified partial refund and closed claim, actual Admin invoice settlement records remaining Seller credit480000; original goods800000/commission40000/freight100000, no duplicate freight deduction')
 await widths('refund-verified-settlement-final')
 assert.deepEqual(errors,[])
 assert(!consoleErrors.some(error=>!/^Failed to load resource:.*503/.test(error)),JSON.stringify(consoleErrors))
 const unavailable=calls.filter(c=>c.status>=400)
 assert(unavailable.every(c=>c.method==='GET'&&c.status===503&&/driver|topup|funding/.test(c.path)),JSON.stringify(unavailable))
 assert.deepEqual(calls.filter(c=>c.operation).map(c=>c.operation),['APPROVED','PROCESSING','APPLIED'])
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({recorded_at:new Date().toISOString(),status:'PASS',browser_user_preference:{reducedMotion:'default'},scope:'Actual shared Admin UI → real FastAPI HTTP → isolated PostgreSQL, synthetic authenticated JWT/payment observation/manual TEST transfer evidence. No provider, cookie-session, Railway or LIVE certification.',browser:browser.version(),cases,calls,errors,consoleErrors,submitDiagnostics,known_unavailable_read_panels:unavailable,simulated_ack_loss_after_real_commit:dropped,expected:{cash_refund_vnd:400000,seller_goods_recovery_vnd:380000,retained_freight_vnd:100000,seller_settlement_credit_vnd:480000}},null,2))
 console.log(JSON.stringify({status:'PASS',groups:cases.length,calls:calls.length}))
 }
}catch(error){
 const failedIntake=page.locator('form').filter({has:page.getByLabel('Mã kiện',{exact:true})})
 if(await failedIntake.count()===1){
  await safeFormTrace(failedIntake,'refund-intake-at-failure').catch(()=>{})
  const buttonTrace=await failedIntake.getByRole('button',{name:'Lập hồ sơ đối soát',exact:true}).evaluate(button=>{
   const box=button.getBoundingClientRect(),style=getComputedStyle(button),active=document.activeElement
   const visibleBox={x:box.x,y:box.y,width:box.width,height:box.height}
   const point=document.elementFromPoint(Math.min(innerWidth-1,Math.max(0,box.x+box.width/2)),Math.min(innerHeight-1,Math.max(0,box.y+box.height/2)))
   return {disabled:button.disabled,matchesDisabled:button.matches(':disabled'),connected:button.isConnected,type:button.type,formPresent:!!button.form,box:visibleBox,viewport:{width:innerWidth,height:innerHeight},style:{pointerEvents:style.pointerEvents,display:style.display,visibility:style.visibility,position:style.position},activeElement:active?{tag:active.tagName,type:active.type||'',name:active.name||''}:null,pointElement:point?{tag:point.tagName,role:point.getAttribute('role'),isButton:point===button,insideButton:button.contains(point)}:null}
  }).catch(error=>({inspectionError:String(error)}))
  await fs.writeFile(path.join(out,'refund-intake-button-actionability.json'),JSON.stringify(buttonTrace,null,2))
 }
 await fs.writeFile(path.join(out,'refund-submit-events.json'),JSON.stringify(await page.evaluate(()=>window.__refundSubmitEvents||[]),null,2))
 await page.screenshot({path:path.join(out,'browser-failure.png'),fullPage:true});await fs.writeFile(path.join(out,'browser-failure-dom.txt'),await page.locator('body').innerText());await fs.writeFile(path.join(out,'browser-failure.json'),JSON.stringify({error:String(error),calls,errors,consoleErrors,submitDiagnostics},null,2));throw error}
finally{await browser.close();await vite.close()}
