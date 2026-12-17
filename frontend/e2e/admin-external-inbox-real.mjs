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
const bridge="import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=30);c.request('GET',r['path']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'})
const page=await browser.newPage({viewport:{width:390,height:900},timezoneId:'Asia/Bangkok'})
const calls=[],errors=[],consoleErrors=[]
page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')consoleErrors.push(m.text())})
try{
 await page.route('**/*',async route=>{
  const req=route.request(),url=new URL(req.url())
  assert.equal(url.origin,origin,'No remote resource')
  if(!url.pathname.startsWith('/api/'))return route.continue()
  assert.equal(req.method(),'GET','Read-only Admin browser; no business writes')
  const actual=JSON.parse((await run('docker',['exec',container,'python','-c',bridge,JSON.stringify({path:url.pathname+url.search})],{maxBuffer:12000000})).stdout)
  const headers={...actual.headers};delete headers['content-length'];delete headers['transfer-encoding'];delete headers.connection
  calls.push({method:'GET',path:url.pathname,status:actual.status})
  await route.fulfill({status:actual.status,headers,body:Buffer.from(actual.body,'base64')})
 })
 await page.goto(origin+'/e2e/admin-external-inbox-real.html')
 await page.getByText('Tranh chấp giao qua hãng',{exact:true}).waitFor()
 assert.equal(await page.getByRole('button',{name:'Hồ sơ sự cố',exact:true}).count(),0)
 await page.getByRole('button',{name:'Hồ sơ giao qua hãng',exact:true}).click()
 await page.getByLabel('Hồ sơ cần thao tác',{exact:true}).waitFor()
 assert(calls.some(c=>c.path===`/api/v1/admin/external-parcels/${meta.parcel_id}/claims`&&c.status===200))
 for(const width of [390,768,1366]){
  await page.setViewportSize({width,height:900})
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
  await page.screenshot({path:path.join(out,`external-inbox-${width}.png`),fullPage:true})
 }
 assert.deepEqual(errors,[]);assert.deepEqual(consoleErrors,[])
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'PASS',scope:'Shared Admin inbox opens actual external claim workspace through real HTTP/PG; synthetic Admin auth fixture; GET-only browser; no provider/LIVE',calls,errors,consoleErrors},null,2))
}catch(error){
 await page.screenshot({path:path.join(out,'external-inbox-failure.png'),fullPage:true})
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'FAIL',error:error.message,calls,errors,consoleErrors},null,2));throw error
}finally{await browser.close();await vite.close()}
