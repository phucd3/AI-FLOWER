import assert from 'node:assert/strict'
import {chromium} from 'playwright'
import fs from 'node:fs/promises'
const [executablePath,origin,out,phase='green']=process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));await fs.mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath})
try{
 const page=await browser.newPage({viewport:{width:390,height:844}}),errors=[],writes=[]
 page.on('pageerror',e=>errors.push(e.message))
 await page.route('**/*',route=>{
  const r=route.request(),u=new URL(r.url())
  if(u.origin!==origin)return route.abort()
  if(r.method()!=='GET'){writes.push(u.pathname);return route.abort()}
  if(!u.pathname.startsWith('/api/'))return route.continue()
  let json=[]
  if(u.pathname.endsWith('/auth/me'))json={id:1,role:'ADMIN',full_name:'Admin TEST'}
  if(u.pathname.endsWith('/storefront-mode'))json={demo_read_only:false,operations:{operational_guard:true}}
  if(u.pathname.endsWith('/admin/accounts')||u.pathname.endsWith('/admin/operations/inbox')||u.pathname.includes('/notifications/inbox'))json={items:[],total:0,page:1,page_size:25}
  return route.fulfill({json})
 })
 await page.goto(origin+'/e2e/admin-accounts-harness.html')
 await page.getByRole('heading',{name:'Quản trị TEST',exact:true}).waitFor()
 await page.evaluate(()=>window.dispatchEvent(new CustomEvent('flowerai-finance-confirmation',{detail:{
  context:{kind:'NOTIFICATION',title:'Thông báo TEST',recipient:'Nhóm CUSTOMER'},body:{title:'constructor',body:'__proto__',reason:'toString'},limit:100000000,
  confirm:async()=>{throw Error('No password/provider request allowed in this render test')},resolve:()=>{},reject:()=>{}
 }})))
 await page.waitForTimeout(250)
 const dialog=page.getByRole('dialog',{name:'Xác nhận thao tác quản trị'})
 const visible=await dialog.count()?await dialog.isVisible():false
 const stringsVisible=visible&&await dialog.getByText('__proto__',{exact:true}).isVisible()&&await dialog.getByText('constructor',{exact:true}).isVisible()&&await dialog.getByText('toString',{exact:true}).isVisible()
 const result={phase,scope:'Actual confirmation component with synthetic event, no auth/business/provider write',errors,writes,visible,stringsVisible}
 await page.screenshot({path:out+'/confirmation-'+phase+'.png',fullPage:true})
 await fs.writeFile(out+'/results.json',JSON.stringify(result,null,2))
 if(phase==='red')assert(errors.length>0||!stringsVisible,'RED must reproduce the inherited-property render defect')
 else{assert.deepEqual(errors,[]);assert.equal(stringsVisible,true);assert.deepEqual(writes,[])}
 if(phase==='green'){
  await dialog.getByRole('button',{name:'Hủy',exact:true}).click()
  const collisions=[]
  for(const sample of [
   {kind:'NOTIFICATION',body:{title:'LOCK',body:'CUSTOMER',role:'CUSTOMER',reason:'BANK_REJECTED'},free:['LOCK','CUSTOMER','BANK_REJECTED']},
   {kind:'ACCOUNT',body:{action:'UPDATE_PROFILE',full_name:'SELLER',reason:'DUPLICATE_REQUEST'},free:['SELLER','DUPLICATE_REQUEST']},
   {kind:'FINANCIAL',body:{evidence_ref:'INELIGIBLE',reason:'BANK_REJECTED'},free:['INELIGIBLE','BANK_REJECTED']}
  ]){
   await page.evaluate(sample=>window.dispatchEvent(new CustomEvent('flowerai-finance-confirmation',{detail:{context:{kind:sample.kind,title:'Nội dung cần xác nhận TEST'},body:sample.body,limit:100000000,confirm:async()=>{throw Error('No write')},resolve:()=>{},reject:()=>{}}})),sample)
   const current=page.getByRole('dialog');await current.waitFor()
   const text=await current.locator('dl').textContent()
   const checks=sample.free.map(value=>({value,visible:text.includes(value)}))
   collisions.push({kind:sample.kind,rendered:text,checks})
   await fs.writeFile(out+'/collisions.json',JSON.stringify({collisions,errors,writes},null,2))
   assert(checks.every(row=>row.visible),'Approval must show exact free text: '+JSON.stringify(checks))
   await current.getByRole('button',{name:'Hủy',exact:true}).click()
  }
  assert.deepEqual(errors,[]);assert.deepEqual(writes,[])
 }
 console.log(phase.toUpperCase()+' recorded confirmation render contract')
}finally{await browser.close()}
