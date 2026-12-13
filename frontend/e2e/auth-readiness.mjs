import assert from 'node:assert/strict'
import {mkdir,writeFile} from 'node:fs/promises'
import {join} from 'node:path'
import {chromium} from 'playwright'
const [port,executablePath,out]=process.argv.slice(2);assert(/^\d+$/.test(port));await mkdir(out,{recursive:true})
const passwords=JSON.parse(await new Promise(resolve=>{let s='';process.stdin.setEncoding('utf8').on('data',c=>s+=c).on('end',()=>resolve(s))}))
const origin='https://pilot.flower.test', results=[]
const browser=await chromium.launch({executablePath,args:['--no-proxy-server',`--host-resolver-rules=MAP pilot.flower.test 127.0.0.1:${port}`]})
const safe=text=>{let s=String(text);for(const secret of Object.values(passwords))s=s.split(secret).join('[REDACTED]');return s.replace(/https?:\/\/[^\s"'<>]+/g,value=>{try{const u=new URL(value);return u.origin+u.pathname}catch{return '[URL]'}}).slice(0,4000)}
async function scenario(name,run,{width=1440,height=900,storageState}={}){
 const row={name,at:new Date().toISOString(),viewport:{width,height},console:[],pageErrors:[],network:[]}
 const context=await browser.newContext({ignoreHTTPSErrors:true,viewport:{width,height},storageState})
 await context.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort())
 const page=await context.newPage();page.on('pageerror',e=>row.pageErrors.push(safe(e.stack||e)))
 page.on('console',m=>{if(['error','warning'].includes(m.type()))row.console.push({type:m.type(),message:safe(m.text())})})
 page.on('requestfinished',request=>{const response=request.response();response.then(r=>row.network.push({path:new URL(request.url()).pathname,method:request.method(),resource:request.resourceType(),status:r?.status(),mime:r?.headers()['content-type'],encoding:r?.headers()['content-encoding'],cacheControl:r?.headers()['cache-control'],etag:r?.headers()['etag'],timing:request.timing()}))})
 page.on('requestfailed',r=>row.network.push({path:new URL(r.url()).pathname,method:r.method(),resource:r.resourceType(),failure:safe(r.failure()?.errorText)}))
 try{await run(page,context,row);assert.equal(row.pageErrors.length,0,'Unhandled page error; see redacted stack trace');row.pass=true}
 catch(e){row.pass=false;row.error=safe(e.stack||e)}
 await page.screenshot({path:join(out,name+'.png'),fullPage:true}).catch(()=>{})
 row.url=await page.url();results.push(row);await writeFile(join(out,'browser.json'),JSON.stringify({origin,browserVersion:browser.version(),results},null,2));await context.close()
 console.log(name,row.pass?'PASS':'FAIL',row.error||'')
}
async function form(page){await page.locator('input[type=email]').waitFor({timeout:8000});assert(await page.locator('input[type=password]').isVisible());assert(await page.locator('form button.authSubmit').isEnabled())}
async function login(page,role){await page.goto(origin+'/login');await form(page);await page.locator('input[type=email]').fill(role.toLowerCase()+'@example.org');await page.locator('input[type=password]').fill(passwords[role]);const[r]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/v1/auth/login')),page.locator('form button.authSubmit').click()]);assert.equal(r.status(),204);await page.waitForURL(u=>u.pathname===({CUSTOMER:'/',SELLER:'/seller',DRIVER:'/driver',ADMIN:'/admin'}[role]));const me=await page.evaluate(async()=>{const r=await fetch('/api/v1/auth/me');return {status:r.status,body:await r.json()}});assert.equal(me.status,200);assert.equal(me.body.role,role)}
async function brokenBootstrap(page,context,row,mode){
 let documents=0,posts=0,blocked=0
 context.on('request',request=>{
  if(request.isNavigationRequest()&&request.method()==='GET')documents++
  if(request.method()==='POST')posts++
 })
 const pattern=mode==='dependency'?'**/assets/StoreContext-*.js':'**/assets/storefront-*.js'
 const fail=route=>{
  blocked++
  if(mode==='dependency')return route.abort('connectionaborted')
  return route.fulfill({status:mode==='mime'?200:404,contentType:mode==='mime'?'text/html':'text/javascript',body:mode==='mime'?'<html>TEST wrong MIME</html>':''})
 }
 await context.route(pattern,fail)
 await page.goto(origin+'/login')
 await page.locator('#aiflower-bootstrap[role=alert]').waitFor({timeout:8000})
 assert.match(await page.locator('#aiflower-bootstrap-title').innerText(),/Chưa tải được giao diện/)
 assert(blocked>0,'Fault must affect a real built entry or eager dependency')
 assert.equal(await page.locator('input[type=email]').count(),0)
 await page.waitForTimeout(250)
 assert.equal(documents,1,'No automatic document reload')
 assert.equal(posts,0,'No automatic login or transaction replay')
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Fallback must fit the viewport')
 row.bootstrap={mode,blocked,documentsBeforeManualRetry:documents,posts}
 await page.screenshot({path:join(out,'bootstrap-'+mode+'-blocked.png'),fullPage:true})
 await context.unroute(pattern,fail)
 const nextDocument=page.waitForEvent('request',request=>request.isNavigationRequest()&&request.method()==='GET')
 await page.locator('#aiflower-bootstrap a').click()
 await nextDocument
 await form(page)
 assert.equal(await page.locator('#aiflower-bootstrap').count(),0)
 assert.equal(documents,2,'Only the explicit link may reload the document')
 assert.equal(posts,0)
}
try{
 await scenario('bootstrap-entry-404',async(p,c,row)=>brokenBootstrap(p,c,row,'entry'))
 await scenario('bootstrap-eager-dependency-abort',async(p,c,row)=>brokenBootstrap(p,c,row,'dependency'))
 await scenario('bootstrap-entry-wrong-mime',async(p,c,row)=>brokenBootstrap(p,c,row,'mime'),{width:390,height:844})
 await scenario('cold-desktop',async p=>{await p.goto(origin+'/login');await form(p)})
 await scenario('cold-mobile',async p=>{await p.goto(origin+'/login');await form(p);assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))},{width:390,height:844})
 await scenario('reload-old-storage',async(p,c)=>{await c.addInitScript(()=>{localStorage.setItem('flowerai_token','TEST-EXPIRED');localStorage.setItem('flowerai_browser_session','TEST-OLD')});await p.goto(origin+'/login');await form(p);await p.reload();await form(p)})
 await scenario('cache-reload',async(p,c,row)=>{await c.unroute('**/*');await p.goto(origin+'/login');await form(p);await p.reload();await form(p);row.cacheEvidence=await p.evaluate(()=>performance.getEntriesByType('resource').filter(e=>new URL(e.name).pathname.startsWith('/assets/')).map(e=>({path:new URL(e.name).pathname,transferSize:e.transferSize,encodedBodySize:e.encodedBodySize})))})
 await scenario('session-api-500',async p=>{await p.route('**/api/v1/auth/me',r=>r.fulfill({status:500,json:null}));await p.goto(origin+'/login');await form(p)})
 await scenario('slow-script-and-api',async p=>{await p.route('**/assets/*.js',async r=>{await new Promise(s=>setTimeout(s,900));await r.continue()});await p.route('**/api/v1/auth/social/providers',async r=>{await new Promise(s=>setTimeout(s,1800));await r.fulfill({status:500,json:{detail:'TEST provider unavailable'}})});await p.goto(origin+'/login');await form(p)})
 for(const[name,status,payload]of[['null',200,null],['missing',200,{}],['wrong-type',200,{providers:42}],['mixed',200,{providers:[null,{},'google']}],['429',429,null],['500',500,{detail:[null]}]]){
  await scenario('provider-'+name,async p=>{await p.route('**/api/v1/auth/social/providers',r=>r.fulfill({status,json:payload}));await p.goto(origin+'/login');await form(p);await p.locator('input[type=email]').fill('customer@example.org');await p.locator('input[type=password]').fill('TEST-ONLY');assert(await p.locator('form button.authSubmit').isEnabled())})
 }
 for(const status of [401,429,500])await scenario('login-error-'+status,async p=>{let posts=0;await p.route('**/api/v1/auth/login',r=>{posts++;return r.fulfill({status,headers:{'Retry-After':'7'},json:null})});await p.goto(origin+'/login');await form(p);await p.locator('input[type=email]').fill('customer@example.org');await p.locator('input[type=password]').fill('TEST-ONLY');await p.locator('form button.authSubmit').click();await p.locator('form.authForm .authNotice[role=alert]').waitFor();const text=await p.locator('form.authForm .authNotice[role=alert]').innerText();assert.doesNotMatch(text,/Cannot read|TypeError/);assert.match(text,/Vui lòng|Có lỗi/);assert.equal(posts,1);await form(p)})
 for(const role of ['CUSTOMER','SELLER','DRIVER','ADMIN'])await scenario('role-login-logout-'+role,async p=>{if(role==='CUSTOMER')await p.route('**/api/v1/auth/social/providers',r=>r.fulfill({status:500,json:null}));await login(p,role);await p.route('**/api/v1/auth/logout',async r=>{await new Promise(s=>setTimeout(s,450));await r.continue()});let logout=p.getByRole('button',{name:'Đăng xuất',exact:true});if(!await logout.first().isVisible())await p.getByRole('button',{name:'Mở menu tài khoản',exact:true}).click();const[r]=await Promise.all([p.waitForResponse(r=>r.url().endsWith('/api/v1/auth/logout')),logout.filter({visible:true}).first().click()]);assert.equal(r.status(),204);await p.waitForURL('**/login');await form(p);await p.reload();await form(p);const status=await p.evaluate(async()=>(await fetch('/api/v1/auth/me')).status);assert.equal(status,401)})
 let customerState
 await scenario('social-links-session',async(p,c)=>{await login(p,'CUSTOMER');customerState=await c.storageState()})
 for(const[name,payload]of[['missing',{}],['wrong-type',{providers:'google',linked:{}}],['nulls',{providers:[null,{},'google'],linked:[null,'google']} ]])await scenario('social-links-'+name,async p=>{assert(customerState);await p.route('**/api/v1/auth/social/links',r=>r.fulfill({status:200,json:payload}));await p.goto(origin+'/settings');await p.getByRole('heading',{name:'Mật khẩu & bảo mật',exact:true}).waitFor();assert.equal(await p.getByText('AI FLOWER chưa thể hiển thị',{exact:true}).count(),0)},{storageState:customerState})
 await scenario('logout-503-keeps-current-session',async p=>{assert(customerState);await p.route('**/api/v1/auth/logout',r=>r.fulfill({status:503,json:null}));await p.goto(origin+'/settings');await p.getByRole('heading',{name:'Mật khẩu & bảo mật',exact:true}).waitFor();await p.getByRole('button',{name:'Đăng xuất',exact:true}).filter({visible:true}).first().click();await p.getByText('Chưa kết thúc được phiên đăng nhập. Vui lòng thử lại.',{exact:true}).waitFor();assert.equal(new URL(p.url()).pathname,'/settings');assert.equal(await p.evaluate(async()=>(await fetch('/api/v1/auth/me')).status),200)},{storageState:customerState})
 await scenario('logout-ordinary-401-clears-local-session',async p=>{assert(customerState);await p.route('**/api/v1/auth/logout',r=>r.fulfill({status:401,json:{detail:'Phiên đã hết hiệu lực.'}}));await p.goto(origin+'/');await p.getByRole('button',{name:'Mở menu tài khoản',exact:true}).click();await p.getByRole('button',{name:'Đăng xuất',exact:true}).filter({visible:true}).first().click();await p.waitForURL('**/login');await form(p);await p.waitForTimeout(200);assert.equal(new URL(p.url()).pathname,'/login');assert.equal(await p.evaluate(()=>localStorage.getItem('flowerai_browser_session')),null)},{storageState:customerState})
 await scenario('settings-delayed-real-logout',async p=>{assert(customerState);await p.route('**/api/v1/auth/logout',async r=>{await new Promise(s=>setTimeout(s,450));await r.continue()});await p.goto(origin+'/settings');await p.getByRole('heading',{name:'Mật khẩu & bảo mật',exact:true}).waitFor();const[r]=await Promise.all([p.waitForResponse(r=>r.url().endsWith('/api/v1/auth/logout')),p.getByRole('button',{name:'Đăng xuất',exact:true}).filter({visible:true}).first().click()]);assert.equal(r.status(),204);await p.waitForURL('**/login');await form(p);await p.reload();await form(p);assert.equal(await p.evaluate(async()=>(await fetch('/api/v1/auth/me')).status),401)},{storageState:customerState})
}finally{await browser.close()}
await writeFile(join(out,'browser.json'),JSON.stringify({origin,browserVersion:browser.version(),results,summary:{passed:results.filter(r=>r.pass).length,failed:results.filter(r=>!r.pass).length}},null,2))
assert(results.every(r=>r.pass),'See scoped browser.json; failures preserved')
