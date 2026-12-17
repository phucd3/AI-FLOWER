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
const tokenCode="import os,psycopg;from types import SimpleNamespace;from app.auth import create_token;c=psycopg.connect(os.environ['CATALOG_UPGRADE_POSTGRES_URL']);u,r,s=c.execute('SELECT id,role,session_version FROM users WHERE id=2').fetchone();print(create_token(SimpleNamespace(id=u,role=r,session_version=s)))"
const token=(await run('docker',['exec',container,'python','-c',tokenCode])).stdout.trim()
const bridge="import json,sys,http.client,base64;r=json.loads(sys.argv[1]);c=http.client.HTTPConnection('127.0.0.1',8188,timeout=30);c.request(r['method'],r['path'],body=base64.b64decode(r['body']),headers=r['headers']);s=c.getresponse();print(json.dumps({'status':s.status,'headers':dict(s.getheaders()),'body':base64.b64encode(s.read()).decode()}))"
const browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'})
const page=await browser.newPage({viewport:{width:390,height:900},timezoneId:'Asia/Bangkok'})
const calls=[],errors=[],external=[],cases=[]
let holdFollow=false,followHeld=false,releaseFollow=null
page.on('pageerror',error=>errors.push(error.message))
try{
 await page.route('**/*',async route=>{
  const req=route.request(),url=new URL(req.url())
  if(url.origin!==origin){if(!['fonts.googleapis.com','fonts.gstatic.com'].includes(url.hostname))external.push(url.origin);return route.abort()}
  if(!url.pathname.startsWith('/api/'))return route.continue()
  const endpoint=(url.pathname.startsWith('/api/v1/marketplace/')?url.pathname:url.pathname.slice('/api/v1'.length))+url.search
  assert(req.method()==='GET'||/^\/api\/v1\/marketplace\/(?:shops\/1\/follow|vouchers\/\d+\/save)$/u.test(endpoint),'Only explicit TEST follow/save writes allowed')
  const response=JSON.parse((await run('docker',['exec',container,'python','-c',bridge,JSON.stringify({method:req.method(),path:endpoint,
    headers:{...req.headers(),cookie:`__Host-ai_flower_session=${token}`},body:Buffer.from(req.postDataBuffer()||[]).toString('base64')})],{maxBuffer:12000000})).stdout)
  const body=Buffer.from(response.body,'base64'),data=JSON.parse(body.toString('utf8'))
  calls.push({method:req.method(),path:endpoint,status:response.status,...(req.method()==='POST'?{request:req.postDataJSON(),response:data}:{})})
  const headers={...response.headers};delete headers['content-length'];delete headers['transfer-encoding'];delete headers.connection
  if(holdFollow&&req.method()==='PUT'&&endpoint==='/api/v1/marketplace/shops/1/follow'){holdFollow=false;followHeld=true;await new Promise(resolve=>{releaseFollow=resolve})}
  await route.fulfill({status:response.status,headers,body})
 })
 const auth=page.waitForResponse(r=>r.url().endsWith('/auth/me')&&r.status()===200)
 await page.goto(origin+'/e2e/community-real.html');await auth
 await page.getByRole('heading',{name:'Ưu đãi của bạn'}).waitFor()
 holdFollow=true
 await page.getByRole('button',{name:'Theo dõi Shop',exact:true}).click()
 const heldDeadline=Date.now()+10000
 while(!followHeld){assert(Date.now()<heldDeadline);await new Promise(r=>setTimeout(r,25))}
 await page.getByRole('button',{name:'Đổi Shop TEST',exact:true}).click()
 await page.getByRole('button',{name:'Theo dõi Shop',exact:true}).waitFor()
 releaseFollow();await page.waitForTimeout(200)
 assert.equal(await page.getByRole('button',{name:'Theo dõi Shop',exact:true}).getAttribute('aria-pressed'),'false','Old Shop A response must not overwrite current Shop B state')
 await page.getByRole('button',{name:'Đổi Shop TEST',exact:true}).click()
 await page.getByRole('button',{name:'Đang theo dõi',exact:true}).click()
 await page.getByRole('button',{name:'Theo dõi Shop',exact:true}).waitFor()
 cases.push('Deferred actual follow response for Shop A cannot overwrite Shop B after navigation')
 const save=page.getByRole('button',{name:'Lưu voucher',exact:true})
 await save.waitFor();assert(await save.isDisabled())
 await page.getByRole('button',{name:'Theo dõi Shop',exact:true}).click()
 await page.getByRole('button',{name:'Đang theo dõi',exact:true}).waitFor()
 await page.getByRole('button',{name:'Làm mới ưu đãi',exact:true}).click()
 await page.waitForFunction(()=>[...document.querySelectorAll('button')].some(b=>b.textContent==='Lưu voucher'&&!b.disabled))
 await save.click();await page.getByRole('button',{name:'Đã lưu',exact:true}).waitFor()
 await page.getByRole('button',{name:'Kho voucher',exact:true}).click()
 await page.getByRole('heading',{name:new RegExp(meta.voucher)}).waitFor()
 cases.push('Current follow eligibility permits saving one genuine funded voucher; customer inventory shows it')
 await page.getByRole('button',{name:'Shop đang theo dõi',exact:true}).click()
 await page.getByRole('link',{name:meta.shop}).waitFor()
 await page.getByRole('button',{name:'Đang theo dõi',exact:true}).click()
 await page.getByRole('button',{name:'Theo dõi Shop',exact:true}).waitFor()
 await page.getByRole('button',{name:'Làm mới ưu đãi',exact:true}).click()
 await page.getByText('Bạn chưa theo dõi Shop nào đang hoạt động.',{exact:true}).waitFor()
 await page.getByRole('button',{name:'Kho voucher',exact:true}).click()
 await page.getByText('Cần theo dõi Shop để sử dụng',{exact:true}).waitFor()
 await page.getByRole('button',{name:'Đã lưu',exact:true}).waitFor()
 cases.push('Unfollow removes only own relationship; saved voucher persists with ineligible current follower status')
 for(const width of [390,1366]){
  await page.setViewportSize({width,height:900})
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'No viewport overflow')
  await page.screenshot({path:path.join(out,`community-${width}.png`),fullPage:true})
 }
 assert.deepEqual(errors,[]);assert.deepEqual(external,[])
 assert.equal(calls.filter(c=>c.method==='PUT'&&c.path.endsWith('/save')).length,1)
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'PASS',scope:'Shared components, actual HTTP and PG; synthetic TEST auth and funded voucher; no business/finance/provider writes',cases,calls,errors},null,2))
}catch(error){
 await page.screenshot({path:path.join(out,'community-failure.png'),fullPage:true})
 await fs.writeFile(path.join(out,'browser-real-results.json'),JSON.stringify({status:'FAIL',error:error.message,cases,calls,errors},null,2));throw error
}finally{await browser.close();await vite.close()}
