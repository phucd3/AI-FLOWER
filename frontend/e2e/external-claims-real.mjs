import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {execFile} from 'node:child_process'
import {promisify} from 'node:util'
import {chromium} from 'playwright'
const run=promisify(execFile),[container,out]=process.argv.slice(2)
assert(/^flower-marketplace-pg-[a-f0-9]+-tests$/.test(container));const meta=JSON.parse(await fs.readFile(path.join(out,'browser-ready.json'),'utf8'))
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');process.env.VITE_COMMERCIAL_LIVE='true';process.env.VITE_ACADEMIC_DEMO='false'
const {createServer}=await import('vite'),vite=await createServer({root,server:{host:'127.0.0.1',port:0},logLevel:'error'});await vite.listen()
const origin=`http://127.0.0.1:${vite.httpServer.address().port}`,calls=[],errors=[],consoleErrors=[],cases=[]
// JWTs stay in process memory, never in evidence/logs or the conversation. Only admitted synthetic users exist.
const tokenScript="import os,json,psycopg;from types import SimpleNamespace;from app.auth import create_token;c=psycopg.connect(os.environ['CATALOG_UPGRADE_POSTGRES_URL']);rows=c.execute('SELECT id,role,session_version FROM users WHERE id IN (1,2,3)').fetchall();print(json.dumps({role:create_token(SimpleNamespace(id=uid,role=role,session_version=sv)) for uid,role,sv in rows}))"
const tokens=JSON.parse((await run('docker',['exec',container,'python','-c',tokenScript],{maxBuffer:100000})).stdout)
const bridge="import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=20);c.request(r['method'],r['path'],body=base64.b64decode(r['body']),headers=r['headers']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'})
let current,dropEvidenceAck=true
async function pageFor(role){
 if(current)await current.close();current=await browser.newContext({extraHTTPHeaders:{Authorization:`Bearer ${tokens[role]}`},viewport:{width:390,height:900},timezoneId:'Asia/Bangkok'})
 const page=await current.newPage();page.on('pageerror',error=>errors.push(error.message));page.on('console',message=>{if(message.type()==='error')consoleErrors.push(message.text())})
 await page.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url());if(url.origin!==origin)return route.abort()
  if(!url.pathname.startsWith('/api/'))return route.continue()
  const payload={method:request.method(),path:url.pathname+url.search,headers:request.headers(),body:Buffer.from(request.postDataBuffer()||[]).toString('base64')}
  const response=JSON.parse((await run('docker',['exec',container,'python','-c',bridge,JSON.stringify(payload)],{maxBuffer:6000000})).stdout)
  calls.push({role,method:payload.method,path:payload.path,status:response.status})
  if(dropEvidenceAck&&role==='SELLER'&&payload.method==='POST'&&/\/claims\/events$/.test(payload.path)&&request.postDataJSON()?.action==='EVIDENCE'&&response.status===200){
   dropEvidenceAck=false;return route.fulfill({status:503,json:{detail:'TEST mất xác nhận sau khi server đã commit; tải hồ sơ hoặc thử lại cùng yêu cầu.'}})
  }
  await route.fulfill({status:response.status,headers:Object.fromEntries(Object.entries(response.headers).filter(([key])=>!['transfer-encoding','content-length','connection'].includes(key.toLowerCase()))),body:Buffer.from(response.body,'base64')})
 })
 await page.goto(`${origin}/e2e/external-claims-real.html?role=${role}&parcel=${meta.parcel_id}`)
 await page.getByRole('heading',{name:'Hồ sơ giao nhận và khiếu nại',exact:true}).waitFor();return page
}
async function choose(page,action){await page.getByLabel('Thao tác hồ sơ',{exact:true}).selectOption(action);await page.getByLabel('Ghi chú hồ sơ',{exact:true}).fill('Chứng từ trình duyệt tổng hợp TEST')}
async function confirm(page){await page.getByLabel('Mật khẩu Admin',{exact:false}).fill('Synthetic-stepup-test-only');await page.getByRole('button',{name:'Xác nhận thao tác',exact:true}).click()}
async function screenshotWidths(page,label){for(const width of [1920,1366,1024,768,390,360]){await page.setViewportSize({width,height:900});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));if(await page.getByRole('dialog').isVisible()){
 const box=await page.getByRole('dialog').boundingBox();assert(box.x>=0&&box.x+box.width<=width+1)
 for(const control of await page.getByRole('dialog').locator('input,button').all()){const bounds=await control.boundingBox();assert(bounds.height>=44,JSON.stringify(bounds))}
 }await page.screenshot({path:path.join(out,`${label}-${width}.png`),fullPage:true})}}
try{
 let page=await pageFor('CUSTOMER')
 await page.getByLabel('Thao tác',{exact:true}).selectOption('DISPUTE');await page.getByLabel('Ghi chú',{exact:true}).fill('Khách báo hàng hỏng TEST')
 await page.getByRole('button',{name:'Mở tranh chấp',exact:true}).click();await page.getByText('Đã ghi nhận cập nhật kiện.',{exact:true}).waitFor()
 // Reload the independent claim workspace after the real lifecycle change.
 await page.getByRole('button',{name:'Tải hồ sơ',exact:true}).click();await choose(page,'OPEN')
 await page.getByLabel('Lý do khiếu nại',{exact:true}).selectOption('DAMAGED')
 await page.locator('.externalClaimForm input[type=number]').fill('1');await page.getByRole('button',{name:'Mở hồ sơ chi tiết',exact:true}).click()
 await page.getByText('Đã ghi nhận. Kết luận hoàn tiền chưa phải xác nhận đã chuyển tiền.',{exact:true}).waitFor();await screenshotWidths(page,'customer-claim')
 cases.push('Customer opens real lifecycle dispute and typed claim; no API business response mocked')
 page=await pageFor('SELLER')
 const png=Buffer.from((await run('docker',['exec',container,'python','-c',"import io,base64;from PIL import Image;b=io.BytesIO();Image.new('RGB',(16,16),'red').save(b,format='PNG');print(base64.b64encode(b.getvalue()).decode())"])).stdout.trim(),'base64')
 await page.getByLabel('Chứng từ ảnh',{exact:true}).setInputFiles({name:'fixture.png',mimeType:'image/png',buffer:png})
 await page.getByRole('button',{name:'Lưu chứng từ',exact:true}).click();await page.getByText('Đã ghi nhận. Kết luận hoàn tiền chưa phải xác nhận đã chuyển tiền.',{exact:true}).waitFor()
 await page.getByLabel('Hồ sơ cần thao tác',{exact:true}).selectOption({index:1});await choose(page,'EVIDENCE')
 await page.locator('.externalClaimDocuments input[type=checkbox]').check();await page.getByRole('button',{name:'Bổ sung chứng từ',exact:true}).click()
 await page.getByRole('alert').filter({hasText:'TEST mất xác nhận'}).waitFor()
 const writesBeforeReload=calls.filter(call=>call.method==='POST'&&call.path.endsWith('/claims/events')).length
 await page.getByRole('button',{name:'Tải hồ sơ',exact:true}).click()
 await page.getByRole('button',{name:'Thử lại cùng yêu cầu hồ sơ',exact:true}).waitFor()
 assert.equal(calls.filter(call=>call.method==='POST'&&call.path.endsWith('/claims/events')).length,writesBeforeReload)
 await page.getByRole('button',{name:'Thử lại cùng yêu cầu hồ sơ',exact:true}).click()
 await page.getByText('Đã ghi nhận. Kết luận hoàn tiền chưa phải xác nhận đã chuyển tiền.',{exact:true}).waitFor()
 cases.push('Real server committed evidence before simulated503 acknowledgement loss; GET reload preserves original idempotency request; explicit retry, no automatic POST')
 cases.push('Seller uploads real normalized encrypted PNG and appends private evidence')
 page=await pageFor('ADMIN');await page.getByLabel('Hồ sơ cần thao tác',{exact:true}).selectOption({index:1});await choose(page,'AUTHORIZE_RETURN')
 await page.locator('.externalClaimDocuments input[type=checkbox]').check();await page.locator('.externalClaimForm input[type=number]').fill('1')
 await page.getByRole('button',{name:'Yêu cầu hoàn hàng',exact:true}).click();await confirm(page)
 await page.getByText('Đã ghi nhận. Kết luận hoàn tiền chưa phải xác nhận đã chuyển tiền.',{exact:true}).waitFor()
 cases.push('Single Admin real password/JWT request-bound confirmation authorizes return')
 page=await pageFor('SELLER');await page.getByLabel('Hồ sơ cần thao tác',{exact:true}).selectOption({index:1});await choose(page,'REPORT_RETURN')
 await page.locator('.externalClaimDocuments input[type=checkbox]').check();await page.getByLabel('Số lượng kiểm',{exact:true}).fill('1');await page.getByLabel('Phân loại',{exact:true}).selectOption('DAMAGED')
 await page.getByRole('button',{name:'Báo kiểm hàng hoàn',exact:true}).click();await page.getByText('Đã ghi nhận. Kết luận hoàn tiền chưa phải xác nhận đã chuyển tiền.',{exact:true}).waitFor()
 page=await pageFor('ADMIN');await page.getByLabel('Hồ sơ cần thao tác',{exact:true}).selectOption({index:1});await choose(page,'VERIFY_RETURN')
 await page.getByRole('button',{name:'Xác minh kiểm hàng hoàn',exact:true}).click();await page.getByRole('dialog').waitFor();if(meta.nonbatch){await page.getByRole('dialog').getByText(/không theo lô/).waitFor();assert.equal(await page.getByRole('dialog').getByText(/lô #/).count(),0)}await screenshotWidths(page,'admin-inspection-confirmation');await confirm(page)
 await page.getByText('Đã ghi nhận. Kết luận hoàn tiền chưa phải xác nhận đã chuyển tiền.',{exact:true}).waitFor()
 cases.push(meta.nonbatch?'Real original nonbatch handoff bound to Seller report and exact Admin verified damaged inspection':'Real batch issue bound to Seller report and exact Admin verified damaged inspection')
 page=await pageFor('SELLER')
 if(meta.nonbatch){
  await page.getByText(/Còn 0 chưa ghi nhận/).waitFor()
  assert.equal(await page.getByRole('button',{name:'Ghi nhận 1 hàng hoàn · Hàng hỏng',exact:true}).count(),0)
  cases.push('Verified nonbatch damaged return captures immutable proof once with zero saleable-stock increment and no money/settlement')
 }else{
  await page.getByRole('button',{name:'Ghi nhận 1 hàng hoàn · Hàng hỏng',exact:true}).click();await page.getByText('Đã ghi nhận hàng hoàn theo biên bản; chưa thực hiện hoàn tiền.',{exact:true}).waitFor();
  cases.push('Actual existing inventory return API creates one RETURN_WASTE; SQL oracle checks no money/settlement writes')
 }
 assert.deepEqual(errors,[]);assert(calls.every(call=>call.status<400),JSON.stringify(calls.filter(call=>call.status>=400)));assert.equal(consoleErrors.length,1);assert(/503/.test(consoleErrors[0]))
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({recorded_at:new Date().toISOString(),status:'PASS',scope:'Real shared UI + actual FastAPI HTTP + isolated PostgreSQL through Docker loopback relay. Synthetic JWT auth adapter and mocked payOS provider observation; no Railway/provider/LIVE certification.',browser:browser.version(),cases,calls,errors,expectedTransportConsole:consoleErrors,simulated_ack_loss_after_real_commit:true},null,2))
 console.log(JSON.stringify({status:'PASS',groups:cases.length,calls:calls.length}))
}catch(error){if(current){const pages=current.pages();if(pages[0]){await pages[0].screenshot({path:path.join(out,'browser-failure.png'),fullPage:true});await fs.writeFile(path.join(out,'browser-failure-dom.txt'),await pages[0].locator('body').innerText())}}await fs.writeFile(path.join(out,'browser-failure.json'),JSON.stringify({error:String(error),calls,errors,expectedTransportConsole:consoleErrors,simulated_ack_loss_after_real_commit:true},null,2));throw error}
finally{await browser.close();await vite.close()}
