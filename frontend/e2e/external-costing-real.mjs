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
const tokenScript="import os,psycopg;from types import SimpleNamespace;from app.auth import create_token;c=psycopg.connect(os.environ['CATALOG_UPGRADE_POSTGRES_URL']);uid,role,sv=c.execute('SELECT id,role,session_version FROM users WHERE id=3').fetchone();print(create_token(SimpleNamespace(id=uid,role=role,session_version=sv)))"
const token=(await run('docker',['exec',container,'python','-c',tokenScript])).stdout.trim()
const bridge="import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=20);c.request(r['method'],r['path'],body=base64.b64decode(r['body']),headers=r['headers']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'})
const context=await browser.newContext({acceptDownloads:true,extraHTTPHeaders:{Authorization:`Bearer ${token}`},viewport:{width:390,height:900},timezoneId:'Asia/Bangkok'})
const page=await context.newPage();page.on('pageerror',error=>errors.push(error.message));page.on('console',msg=>{if(msg.type()==='error')consoleErrors.push(msg.text())})
await page.route('**/*',async route=>{
 const req=route.request(),url=new URL(req.url());if(url.origin!==origin)return route.abort()
 if(!url.pathname.startsWith('/api/'))return route.continue()
 const payload={method:req.method(),path:url.pathname+url.search,headers:req.headers(),body:Buffer.from(req.postDataBuffer()||[]).toString('base64')}
 const response=JSON.parse((await run('docker',['exec',container,'python','-c',bridge,JSON.stringify(payload)],{maxBuffer:3000000})).stdout)
 calls.push({method:payload.method,path:payload.path,status:response.status})
 await route.fulfill({status:response.status,headers:Object.fromEntries(Object.entries(response.headers).filter(([k])=>!['transfer-encoding','content-length','connection'].includes(k.toLowerCase()))),body:Buffer.from(response.body,'base64')})
})
const card=label=>page.locator('.sellerFinanceMISGrid article').filter({hasText:label})
const normalized=async locator=>(await locator.innerText()).replace(/[\s\u00a0\u202f]/g,'')
async function widths(label){for(const width of [1920,1366,1024,768,390,360]){await page.setViewportSize({width,height:900});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`overflow${width}`);await page.screenshot({path:path.join(out,`${label}-${width}.png`),fullPage:true})}}
try{
 await page.goto(origin+'/e2e/external-costing-real.html')
 await page.getByRole('button',{name:'Xem giá vốn và lãi gộp',exact:true}).waitFor()
 await page.getByLabel('Từ ngày',{exact:true}).fill(meta.start);await page.getByLabel('Đến trước',{exact:true}).fill(meta.end)
 await page.getByRole('button',{name:'Xem giá vốn và lãi gộp',exact:true}).click()
 await card('Doanh thu đã quyết toán sau hoàn').getByText('440.000',{exact:false}).waitFor()
 assert((await normalized(card('Giá vốn hàng bán').locator('strong'))).startsWith('25.000'))
 assert((await normalized(card('Cước giao qua hãng thuộc Nhà bán').locator('strong'))).startsWith('60.000'))
 assert((await normalized(card('Chi phí hãng có chứng từ').locator('strong'))).startsWith('55.000'))
 assert((await normalized(card('Lãi gộp đã xác minh').locator('strong'))).startsWith('415.000'))
 assert.equal(await card('Lợi nhuận sau chi phí').locator('strong').innerText(),'Chưa có số liệu')
 await widths('costing-expenses-unknown')
 cases.push('Real Seller report: income440000, freight60000, carrier invoice55000, COGS25000, gross415000; missing declarations keep operating profit unknown')
 await page.getByText('Khai chi phí cho kỳ đã chọn',{exact:true}).click()
 await page.getByLabel('Đóng gói (VND)',{exact:true}).fill('0')
 await page.getByLabel('Tổng phí giao nhà bán chịu, gồm phân bổ đã duyệt (VND)',{exact:true}).fill('55000')
 await page.getByLabel('Vận hành (VND)',{exact:true}).fill('0')
 await page.getByLabel('Chứng từ tổng hợp',{exact:true}).fill('SYNTHETIC-BROWSER-COSTS')
 const posted=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/expense-declarations'))
 await page.getByRole('button',{name:'Xác nhận chi phí kỳ',exact:true}).click();assert.equal((await posted).status(),200)
 await page.getByRole('button',{name:'Xem giá vốn và lãi gộp',exact:true}).click()
 await card('Lợi nhuận sau chi phí').getByText('360.000',{exact:false}).waitFor()
 const csvResponse=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/report.csv'))
 await page.getByRole('button',{name:'Xuất CSV',exact:true}).click()
 const exported=await csvResponse;assert.equal(exported.status(),200);const csv=await exported.text()
 assert(csv.includes('Doanh thu Seller sau hoàn,440000'))
 assert(csv.includes('Cước giao qua hãng thuộc Seller,60000'))
 assert(csv.includes('Chi phí hãng có chứng từ,55000'))
 assert(csv.includes('Giá vốn hàng bán,25000'))
 assert(csv.includes('Lợi nhuận sau chi phí,360000'))
 await fs.writeFile(path.join(out,'costing-export.csv'),csv)
 const bars=await page.locator('.inventoryCostBars i').evaluateAll(items=>items.map(item=>({width:parseFloat(item.style.width),height:parseFloat(getComputedStyle(item).height)})))
 // The CSSOM serializes percentage floats; normalize the independent
 // 415000/440000 oracle through that same browser serializer, without
 // changing financial expectations or accepting a looser money tolerance.
 const expectedGrossWidth=await page.evaluate(()=>{const element=document.createElement('i');element.style.width='94.31818181818181%';return parseFloat(element.style.width)})
 assert.equal(bars.length,2);assert.equal(bars[0].width,100);assert.equal(bars[1].width,expectedGrossWidth);assert(bars.every(bar=>bar.height>0))
 await widths('costing-declared-once')
 cases.push('Actual Seller expense form writes one TEST declaration; carrier expense deducted once; operating360000 and real CSV matches JSON/card values')
 assert.deepEqual(errors,[]);assert.deepEqual(consoleErrors,[])
 assert.equal(calls.filter(c=>c.method==='POST').length,1)
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({recorded_at:new Date().toISOString(),status:'PASS',scope:'Shared Seller costing report/expense form + real FastAPI HTTP + isolated PostgreSQL; synthetic authenticated JWT/payment receipt; no LIVE/provider/session/Railway qualification.',browser:browser.version(),cases,calls,errors,consoleErrors},null,2))
 console.log(JSON.stringify({status:'PASS',groups:cases.length,calls:calls.length}))
}catch(error){await page.screenshot({path:path.join(out,'browser-failure.png'),fullPage:true});await fs.writeFile(path.join(out,'browser-failure-dom.txt'),await page.locator('body').innerText());await fs.writeFile(path.join(out,'browser-failure.json'),JSON.stringify({error:String(error),calls,errors,consoleErrors},null,2));throw error}
finally{await browser.close();await vite.close()}
