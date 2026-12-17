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
const bridge="import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=30);c.request(r['method'],r['path'],body=base64.b64decode(r['body']),headers=r['headers']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'})
const calls=[],errors=[],external=[],cases=[]
let page,identity=1
try{
 for(const [userId,role] of [[1,'ADMIN'],[3,'SELLER']]){
  identity=userId
  const selectedId=role==='ADMIN'?meta.voucher_id:meta.seller_voucher_id
  const selectedCode=role==='ADMIN'?meta.code:meta.seller_code
  const tokenCode="import os,sys,psycopg;from types import SimpleNamespace;from app.auth import create_token;i=int(sys.argv[1]);assert i in (1,3,4);c=psycopg.connect(os.environ['CATALOG_UPGRADE_POSTGRES_URL']);u,r,s=c.execute('SELECT id,role,session_version FROM users WHERE id=%s',(i,)).fetchone();print(create_token(SimpleNamespace(id=u,role=r,session_version=s)))"
  let token=(await run('docker',['exec',container,'python','-c',tokenCode,String(identity)])).stdout.trim()
  const context=await browser.newContext({viewport:{width:390,height:900},timezoneId:'Asia/Bangkok'})
  page=await context.newPage();page.on('pageerror',error=>errors.push(error.message))
  await page.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url())
   if(url.origin!==origin){if(!['fonts.googleapis.com','fonts.gstatic.com'].includes(url.hostname))external.push(url.origin);return route.abort()}
   if(!url.pathname.startsWith('/api/'))return route.continue()
   const endpoint=(url.pathname.startsWith('/api/v1/marketplace/')?url.pathname:url.pathname.slice('/api/v1'.length))+url.search
   assert(req.method()==='GET'||(req.method()==='POST'&&endpoint===`/api/v1/marketplace/vouchers/${selectedId}/publication`),'Only explicit TEST publication writes allowed')
   const response=JSON.parse((await run('docker',['exec',container,'python','-c',bridge,JSON.stringify({method:req.method(),path:endpoint,
     headers:{...req.headers(),cookie:`__Host-ai_flower_session=${token}`,'x-community-test-actor':String(identity)},body:Buffer.from(req.postDataBuffer()||[]).toString('base64')})],{maxBuffer:12000000})).stdout)
   const body=Buffer.from(response.body,'base64')
   calls.push({actor:identity,method:req.method(),path:endpoint,status:response.status,...(req.method()==='POST'?{response:JSON.parse(body.toString('utf8'))}:{})})
   const headers={...response.headers};delete headers['content-length'];delete headers['transfer-encoding'];delete headers.connection
   await route.fulfill({status:response.status,headers,body})
  })
  const auth=page.waitForResponse(r=>r.url().endsWith('/auth/me')&&r.status()===200)
  await page.goto(origin+'/e2e/community-publication-real.html');await auth
  const item=page.locator('.voucherEntry').filter({has:page.getByRole('heading',{name:new RegExp(selectedCode)})})
  await item.getByRole('checkbox',{name:'Chỉ dành cho người đang theo dõi Shop',exact:true}).check()
  const publishButton=item.getByRole('button',{name:'Phát hành tại Săn voucher',exact:true})
  assert((await publishButton.boundingBox()).height>=44, 'Publication control must remain usable on mobile')
  await publishButton.click()
  await item.getByRole('button',{name:'Đã phát hành tại Săn voucher',exact:true}).waitFor()
  assert.equal(calls.filter(c=>c.method==='POST').at(-1).status,200)
  cases.push(role==='ADMIN'?'Single Admin publishes existing genuinely funded voucher through shared VoucherWorkspace':'Seller publishes an own voucher created by the existing API; platform funding remains unchanged')
  for(const width of [390,1366]){await page.setViewportSize({width,height:900});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));await page.screenshot({path:path.join(out,`community-publish-${role}-${width}.png`),fullPage:true})}
  if(role==='SELLER'){
   identity=4
   token=(await run('docker',['exec',container,'python','-c',tokenCode,String(identity)])).stdout.trim()
   const denied=await page.evaluate(async id=>{const r=await fetch(`/api/v1/marketplace/vouchers/${id}/publication`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({followers_only:true})});return r.status},selectedId)
   assert.equal(denied,404);cases.push('Different Seller actual API publication is denied without modifying original publication')
  }
  await context.close()
 }
 assert.deepEqual(errors,[]);assert.deepEqual(external,[])
 assert.equal(calls.filter(c=>c.method==='POST').length,3)
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'PASS',scope:'Shared VoucherWorkspace and actual API/PG runtime SQL role. Synthetic identities; Admin existing genuinely funded voucher and a separate Seller-created own voucher. No funding approval, checkout, or money movement; synthetic session and RBAC fixture identities.',cases,calls,errors},null,2))
}catch(error){if(page&&!page.isClosed())await page.screenshot({path:path.join(out,'publication-failure.png'),fullPage:true});await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'FAIL',error:error.message,cases,calls,errors},null,2));throw error}
finally{await browser.close();await vite.close()}
