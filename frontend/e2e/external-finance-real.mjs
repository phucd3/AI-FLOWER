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
const origin=`http://127.0.0.1:${vite.httpServer.address().port}`,calls=[],errors=[],consoleErrors=[],cases=[]
const tokenScript="import os,psycopg;from types import SimpleNamespace;from app.auth import create_token;c=psycopg.connect(os.environ['CATALOG_UPGRADE_POSTGRES_URL']);uid,role,sv=c.execute('SELECT id,role,session_version FROM users WHERE id=1').fetchone();print(create_token(SimpleNamespace(id=uid,role=role,session_version=sv)))"
const token=(await run('docker',['exec',container,'python','-c',tokenScript])).stdout.trim()
const bridge="import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=20);c.request(r['method'],r['path'],body=base64.b64decode(r['body']),headers=r['headers']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'})
const context=await browser.newContext({extraHTTPHeaders:{Authorization:`Bearer ${token}`},viewport:{width:390,height:900},timezoneId:'Asia/Bangkok'})
const page=await context.newPage();page.on('pageerror',error=>errors.push(error.message));page.on('console',msg=>{if(msg.type()==='error')consoleErrors.push(msg.text())})
let dropped=false
await page.route('**/*',async route=>{
 const req=route.request(),url=new URL(req.url());if(url.origin!==origin)return route.abort()
 if(!url.pathname.startsWith('/api/'))return route.continue()
 const payload={method:req.method(),path:url.pathname+url.search,headers:req.headers(),body:Buffer.from(req.postDataBuffer()||[]).toString('base64')}
 const response=JSON.parse((await run('docker',['exec',container,'python','-c',bridge,JSON.stringify(payload)],{maxBuffer:3000000})).stdout)
 calls.push({method:payload.method,path:payload.path,status:response.status})
 if(!dropped&&payload.method==='POST'&&payload.path===`/api/v1/admin/finance/settlements/${meta.settle_parcel}`&&response.status===200){dropped=true;return route.fulfill({status:503,json:{detail:'TEST mất xác nhận sau commit; hãy tải lại đối soát.'}})}
 await route.fulfill({status:response.status,headers:Object.fromEntries(Object.entries(response.headers).filter(([k])=>!['transfer-encoding','content-length','connection'].includes(k.toLowerCase()))),body:Buffer.from(response.body,'base64')})
})
async function confirm(){await page.getByLabel('Mật khẩu Admin',{exact:false}).fill('Synthetic-stepup-test-only');await page.getByRole('button',{name:'Xác nhận thao tác',exact:true}).click()}
async function widths(label){for(const width of [1920,1366,1024,768,390,360]){await page.setViewportSize({width,height:900});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`overflow${width}`);if(await page.getByRole('dialog').isVisible()){
 const box=await page.getByRole('dialog').boundingBox();assert(box.x>=0&&box.x+box.width<=width+1)
 for(const input of await page.getByRole('dialog').locator('input,button').all())assert((await input.boundingBox()).height>=44)
 }await page.screenshot({path:path.join(out,`${label}-${width}.png`),fullPage:true})}}
try{
 await page.goto(origin+'/e2e/external-finance-real.html')
 const candidate=page.locator('details').filter({has:page.locator('summary').filter({hasText:`Kiện #${meta.settle_parcel} ·`})}).first()
 await candidate.locator('summary').click()
 await candidate.getByLabel('Chi phí giao đã xác minh (VND)',{exact:true}).fill('55000')
 await candidate.getByLabel('Ảnh chứng từ chi phí hãng',{exact:true}).selectOption('external-doc:'+meta.invoice_document)
 await candidate.getByRole('button',{name:'Ghi nhận quyết toán',exact:true}).click();await page.getByRole('dialog').waitFor();await widths('settlement-confirmation');await confirm()
 await page.getByText('TEST mất xác nhận sau commit; hãy tải lại đối soát.',{exact:false}).waitFor()
 assert.equal(calls.filter(c=>c.method==='POST'&&c.path===`/api/v1/admin/finance/settlements/${meta.settle_parcel}`).length,1)
 await page.getByRole('button',{name:'Tải lại',exact:true}).click()
 await page.getByText('Kiện đã quyết toán',{exact:true}).waitFor()
 cases.push('Actual Admin settlement + exact password confirmation; lost acknowledgement after DB commit; explicit GET reload shows one settlement without automatic POST retry')
 const intake=page.locator('form').filter({has:page.getByLabel('Mã kiện',{exact:true})})
 await intake.getByLabel('Mã kiện',{exact:true}).fill(String(meta.cancel_parcel));await intake.getByLabel('Loại hồ sơ',{exact:true}).selectOption('REFUND')
 await intake.getByLabel('Mã chứng từ nội bộ',{exact:true}).fill('test-browser-cancel')
 await intake.getByLabel('Hủy trả trước khi chưa bàn giao hãng',{exact:true}).check()
 assert.equal(await intake.getByLabel('Hoàn tiền hàng (VND)',{exact:true}).inputValue(),'400000');assert.equal(await intake.getByLabel('Hoàn phí giao (VND)',{exact:true}).inputValue(),'60000')
 await intake.getByLabel('Kênh hoàn',{exact:true}).selectOption('PAYOS');await widths('carrier-refund-intake')
 const pending=page.waitForResponse(res=>res.request().method()==='POST'&&new URL(res.url()).pathname===`/api/v1/admin/finance/parcels/${meta.cancel_parcel}/reconciliation`)
 await intake.getByRole('button',{name:'Lập hồ sơ đối soát',exact:true}).click()
 const submitted=await pending;assert.equal(submitted.status(),201)
 // The shared queue must expose the accepted record without a page refresh.
 const caseRow=page.locator('article[id^="finance-case-"]').filter({hasText:`Kiện #${meta.cancel_parcel}`})
 await caseRow.waitFor()
 await caseRow.getByLabel('Thao tác',{exact:true}).selectOption('APPROVED');await caseRow.getByRole('button',{name:'Lưu thao tác',exact:true}).click();await confirm()
 await caseRow.getByLabel('Thao tác',{exact:true}).selectOption('APPLIED')
 await caseRow.getByLabel('Mã chứng từ',{exact:true}).fill('test-browser-refund-proof')
 await caseRow.getByLabel('Mã giao dịch ngân hàng',{exact:true}).fill('test-browser-refund-movement')
 await caseRow.getByLabel('Số tiền trên chứng từ (VND)',{exact:true}).fill('460000')
 await caseRow.getByLabel('Ảnh chứng từ (tối đa 2 MB)',{exact:true}).setInputFiles({name:'synthetic-proof.png',mimeType:'image/png',buffer:Buffer.from(meta.synthetic_png,'base64')})
 await caseRow.getByRole('button',{name:'Lưu thao tác',exact:true}).click();await confirm()
 await caseRow.waitFor({state:'hidden'})
 cases.push('Actual shared Admin refund form → PG PENDING → request-bound APPROVED → synthetic original-channel movement proof → APPLIED, full goods/freight cancellation')
 await widths('carrier-finance-final')
 assert.deepEqual(errors,[]);assert(!consoleErrors.some(error=>!/^Failed to load resource:.*503/.test(error)),JSON.stringify(consoleErrors))
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({recorded_at:new Date().toISOString(),status:'PASS',scope:'Real shared Admin UI + actual FastAPI HTTP + isolated PostgreSQL; synthetic authenticated JWT/provider observations and synthetic transfer proof; no provider, cookie-session, Railway or LIVE certification.',browser:browser.version(),cases,calls,errors,consoleErrors,simulated_ack_loss_after_real_commit:dropped},null,2))
 console.log(JSON.stringify({status:'PASS',groups:cases.length,calls:calls.length}))
}catch(error){await page.screenshot({path:path.join(out,'browser-failure.png'),fullPage:true});await fs.writeFile(path.join(out,'browser-failure-dom.txt'),await page.locator('body').innerText());await fs.writeFile(path.join(out,'browser-failure.json'),JSON.stringify({error:String(error),calls,errors,consoleErrors},null,2));throw error}
finally{await browser.close();await vite.close()}
