import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtemp,readFile,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join,resolve,sep} from 'node:path'
import {runInNewContext} from 'node:vm'
import {loginResource,observeBrowserStartup,observeLoginStartup} from '../e2e/browser-diagnostics.mjs'

const fakePage=()=>{
 const events=new Map()
 return {on:(name,handler)=>events.set(name,handler),emit:(name,value)=>events.get(name)?.(value),
  url:()=> 'https://fixture.test/login?token=QUERY-SECRET',
  evaluate:async()=>({readyState:'complete',rootChildren:0,emailInputs:0,scripts:[]})}
}
test('startup diagnostics redact credentials and URL queries and never collect headers or bodies',()=>{
 const page=fakePage(),observer=observeBrowserStartup(page,['FIXTURE-SECRET'])
 page.emit('pageerror',{name:'TypeError',message:'FIXTURE-SECRET at https://fixture.test/main.js?key=QUERY-SECRET'})
 page.emit('pageerror',{name:'SyntaxError',message:'data:text/javascript,DATA-SECRET blob:https://fixture.test/BLOB-SECRET DATA:text/javascript,UPPER-DATA-SECRET BLOB:https://fixture.test/UPPER-BLOB-SECRET'})
 page.emit('pageerror',{name:'TypeError',message:'https://[::1]/main.js?token=IPV6-QUERY-SECRET HTTPS://fixture.test/main.js?token=UPPER-QUERY-SECRET'})
 page.emit('response',{url:()=> 'https://fixture.test/FIXTURE-SECRET?token=QUERY-SECRET',status:()=>503,
  request:()=>({resourceType:()=> 'script'}),headers:()=>({'content-type':'text/javascript','content-encoding':'gzip','set-cookie':'COOKIE-SECRET','authorization':'HEADER-SECRET'})})
 page.emit('requestfailed',{url:()=> 'data:text/javascript,RESPONSE-BODY-SECRET',resourceType:()=> 'script',method:()=> 'GET',failure:()=>({errorText:'net::ERR_NETWORK_CHANGED'})})
 const report=JSON.stringify(observer.events)
 for(const forbidden of ['FIXTURE-SECRET','QUERY-SECRET','COOKIE-SECRET','HEADER-SECRET','RESPONSE-BODY-SECRET','DATA-SECRET','BLOB-SECRET','IPV6-QUERY-SECRET','UPPER-DATA-SECRET','UPPER-BLOB-SECRET','UPPER-QUERY-SECRET'])assert(!report.includes(forbidden))
 assert(report.includes('ERR_NETWORK_CHANGED'))
 assert.equal(observer.events[3].status,503)
 assert.equal(observer.events[3].contentEncoding,'gzip')
})
test('DOM script metadata rejects data and blob payloads and removes HTTP URL queries',async()=>{
 const page=fakePage(),directory=await mkdtemp(join(tmpdir(),'flower-browser-diagnostics-'))
 const document={readyState:'complete',getElementById:()=>({childElementCount:0}),querySelectorAll:()=>[],scripts:[
  {type:'module',src:'data:text/javascript,DOM-DATA-SECRET'},
  {type:'module',src:'blob:https://fixture.test/DOM-BLOB-SECRET'},
  {type:'module',src:'https://[::1]/main.js?token=DOM-QUERY-SECRET'},
 ]}
 page.evaluate=async fn=>runInNewContext('('+fn.toString()+')()',{document,URL})
 try{
  await observeBrowserStartup(page).save(directory,'scripts.json')
  const raw=await readFile(join(directory,'scripts.json'),'utf8'),data=JSON.parse(raw)
  assert(!raw.includes('SECRET'))
  assert.deepEqual(data.dom.scripts.map(s=>s.path),['[non-HTTP URL]','[non-HTTP URL]','/main.js'])
 }finally{
  assert(resolve(directory).startsWith(resolve(tmpdir())+sep+'flower-browser-diagnostics-'))
  await rm(directory,{recursive:true,force:true})
 }
})
test('startup diagnostics are bounded and preserve crash and original request failure classification',()=>{
 const page=fakePage(),observer=observeBrowserStartup(page)
 page.emit('crash')
 for(let i=0;i<230;i++)page.emit('pageerror',{name:'ReferenceError',message:'entry failed'})
 assert.equal(observer.events.length,200)
 assert.equal(observer.events[0].type,'crash')
 assert.equal(observer.events[1].name,'ReferenceError')
})
test('failure receipt records empty root and entry metadata without exposing DOM text or input values',async()=>{
 const page=fakePage(),observer=observeBrowserStartup(page),directory=await mkdtemp(join(tmpdir(),'flower-browser-diagnostics-'))
 try{
  await observer.save(directory,'failure.json')
  const data=JSON.parse(await readFile(join(directory,'failure.json'),'utf8'))
  assert.equal(data.path,'/login')
  assert.equal(data.dom.rootChildren,0)
  assert.equal(data.dom.emailInputs,0)
  assert(!JSON.stringify(data).includes('QUERY-SECRET'))
 }finally{
  assert(resolve(directory).startsWith(resolve(tmpdir())+sep+'flower-browser-diagnostics-'))
  await rm(directory,{recursive:true,force:true})
 }
})
test('a hung renderer cannot prevent the original harness failure from being rethrown',async()=>{
 const page=fakePage(),directory=await mkdtemp(join(tmpdir(),'flower-browser-diagnostics-'))
 page.evaluate=()=>new Promise(()=>{})
 const observer=observeBrowserStartup(page),original=new Error('Original login assertion'),start=Date.now()
 try{
  await assert.rejects(async()=>{
   try{throw original}catch(error){await observer.save(directory,'hung.json').catch(()=>{});throw error}
  },error=>error===original)
  assert(Date.now()-start<3000)
  const data=JSON.parse(await readFile(join(directory,'hung.json'),'utf8'))
  assert.equal(data.dom.unavailable,'Error')
 }finally{
  assert(resolve(directory).startsWith(resolve(tmpdir())+sep+'flower-browser-diagnostics-'))
  await rm(directory,{recursive:true,force:true})
 }
})

test('login trace retains timing and status but ignores raw console and private request fields', async () => {
  const page = fakePage(), origin = 'http://127.0.0.1:4188'
  const trace = observeLoginStartup(page, origin)
  const request = { url: () => origin + '/assets/ASSET-SECRET.js?key=QUERY-SECRET', resourceType: () => 'script' }
  page.emit('request', request)
  page.emit('response', { request: () => request, status: () => 404,
    headers: () => ({ 'content-type': 'text/javascript; note=HEADER-SECRET', 'set-cookie': 'COOKIE-SECRET' }) })
  page.emit('requestfinished', request)
  page.emit('console', { type: () => 'error', text: () => 'Failed to load resource CONSOLE-SECRET' })
  page.emit('pageerror', new TypeError('PAGE-ERROR-SECRET'))
  trace.denied(origin + '/api/v1/ID-SECRET', 'OTHER', 'outside_read_only_trace')
  assert.deepEqual(loginResource(origin + '/api/v1/auth/me?token=PRIVATE', origin), { kind: 'known', path: '/api/v1/auth/me' })
  const report = await trace.read()
  assert.doesNotMatch(JSON.stringify(report), /SECRET/)
  const response = report.events.find(event => event.type === 'response')
  assert.equal(response.status, 404)
  assert.equal(response.mediaType, 'text/javascript')
  assert.equal(typeof response.timeToHeadersMs, 'number')
  assert.match(response.pathFingerprint, /^[a-f\d]{16}$/)
  assert.equal(report.events.find(event => event.type === 'console').signal, 'resource_load')
  assert.equal(report.events.find(event => event.type === 'pageerror').signal, 'type')
  assert.equal(report.events.find(event => event.type === 'request_denied').kind, 'api')
})
