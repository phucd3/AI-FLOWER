import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright'

const [port, executablePath] = process.argv.slice(2)
if (!/^[0-9]+$/.test(port) || Number(port)<1 || Number(port)>65535) throw new Error('Private TEST port required')
const passwords=JSON.parse(await new Promise(resolve=>{
 let value='';process.stdin.setEncoding('utf8').on('data',chunk=>{value+=chunk}).on('end',()=>resolve(value))
}))
const out=process.env.OPERATIONAL_BROWSER_EVIDENCE || join(process.cwd(),'test-results','operational-launch')
await mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath,args:['--no-proxy-server',`--host-resolver-rules=MAP pilot.flower.test 127.0.0.1:${port}`]})
const checks=[]
let step={phase:'starting'}
try {
 for(const width of [1440,360]) for(const [role,path] of [['CUSTOMER','/wallet'],['SELLER','/seller?tab=finance'],['DRIVER','/driver'],['ADMIN','/admin?tab=sellerFinance']]) {
  step={role,width,phase:'login'}
  // Preserve the existing 30/minute account financial-read budget across
  // viewport runs, rather than treating repeated refreshes as different users.
  if(role==='ADMIN'&&width===360) await delay(Math.min(59000,61000-Date.now()%60000))
  const ctx=await browser.newContext({baseURL:'https://pilot.flower.test',ignoreHTTPSErrors:true,viewport:{width,height:900}})
  try {
   const page=await ctx.newPage(), errors=[], forbidden=[], failedResponses=[]
   step.failed_responses=failedResponses
   page.on('pageerror',error=>errors.push(error.name))
   page.on('response',response=>{
    const url=new URL(response.url())
    if(response.status()>=400 && !(url.pathname==='/api/v1/auth/me'&&response.status()===401)) {
     failedResponses.push({path:url.pathname,status:response.status()})
    }
   })
   page.on('request',r=>{if(/\/fundings\/[^/]+\/reconcile$/.test(new URL(r.url()).pathname))forbidden.push(r.method())})
   await page.goto('/login')
   await page.locator('input[type="email"]').fill(role.toLowerCase()+'@example.org')
   await page.locator('input[type="password"]').fill(passwords[role])
   await page.locator('input[type="password"]').press('Enter')
   await page.waitForURL(url=>url.pathname!=='/login')
   let target=path
   if(role==='CUSTOMER'||role==='SELLER') {
    const funding=await page.evaluate(async()=>{const r=await fetch('/api/v1/wallet/fundings');if(r.status!==200)throw new Error('TEST funding read unavailable');return r.json()})
    const row=funding.fundings.find(x=>x.status==='PENDING');assert(row)
    target+=`${target.includes('?')?'&':'?'}funding=${encodeURIComponent(row.id)}`
   }
   step.phase='provider-return';await page.goto(target)
   // Availability belongs in the wallet/finance workspace after global banners were removed.
   if(role==='DRIVER') await page.getByRole('button',{name:'Thu nhập',exact:true}).click()
   const financePanel=role==='CUSTOMER'?page.locator('.walletPage')
    :role==='SELLER'?page.locator('#seller-revenue-wallet')
    :page.locator('.financePanel').filter({has:page.getByRole('heading',{name:role==='DRIVER'?'Ví thu nhập tài xế':'Đối soát doanh thu và rút tiền',exact:true})})
   step.phase='contextual-operational-notice'
   await financePanel.getByText('Đã mở quản lý tài khoản, danh mục, tồn kho và hỗ trợ.',{exact:false}).waitFor()
   assert.equal(await page.locator('.paymentAvailabilityNotice').count(),1)
   assert.equal(await page.locator('.commercialOperationalNotice,.commercialTermsNotice').count(),0)
   if(role==='CUSTOMER'||role==='SELLER') {
    await page.getByRole('region',{name:'Giao dịch nạp ví qua payOS'}).waitFor()
    assert.equal(await page.locator('a[href*="pay.payos.vn"]').count(),0)
    assert.equal(await page.getByRole('button',{name:'Kiểm tra thanh toán',exact:true}).count(),0)
   }
   if(role==='SELLER'||role==='ADMIN') {
    await page.locator('fieldset[disabled]').first().waitFor()
    if(role==='ADMIN') {
     const ledger=page.locator('form').filter({has:page.locator('input[name="seller_id"]')})
     await ledger.locator('input[name="seller_id"]').fill('1')
     await ledger.getByRole('button',{name:'Kiểm tra',exact:true}).click()
     await page.getByText('Kiểm tra ledger:',{exact:false}).waitFor()
     // The TEST legacy refund deliberately has no amounts. Keep unknown distinct from zero.
     const incomplete=page.locator('#finance-case-'+'f'.repeat(32))
     await incomplete.getByText('Chưa đủ dữ liệu để xác định số tiền.',{exact:false}).waitFor()
     assert.equal(await incomplete.locator('dd').filter({hasText:'Chưa xác định'}).count(),3)
     assert.equal(await incomplete.locator('option[value=APPLIED],option[value=APPROVED]').evaluate(option=>option.disabled),true)
     assert.equal(/NaN|Infinity/.test(await financePanel.innerText()),false)
    }
    // Isolate the network-fault scenario from the preceding financial-read
    // budget; production rate limits remain unchanged.
    if(role==='ADMIN') await delay(Math.min(59000,61000-Date.now()%60000))
    step.phase='mode-network-failure'
    await page.route('**/api/v1/storefront-mode',route=>route.abort('failed'))
    await page.reload()
    await financePanel.getByText('Chưa kiểm tra được trạng thái vận hành.',{exact:false}).waitFor()
    await page.locator('fieldset[disabled]').first().waitFor()
   }
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false)
   assert.equal(errors.length,0);assert.equal(forbidden.length,0);assert.equal(failedResponses.length,0)
   await page.screenshot({path:join(out,`${role}-${width}.png`),fullPage:true})
   checks.push({role,width,pass:true,contextualNotice:true,globalBanners:false,providerReturn:role==='CUSTOMER'||role==='SELLER',modeFailure:role==='ADMIN'||role==='SELLER'})
  } finally {await ctx.close()}
 }
 await writeFile(join(out,'results.json'),JSON.stringify({scope:'REAL_HTTPS_BROWSER_FASTAPI_POSTGRES_SYNTHETIC_TEST',checks},null,2))
 console.log(JSON.stringify({operational_browser:'PASS',cases:checks.length}))
} catch(error) {
 await writeFile(join(out,'failure.json'),JSON.stringify({...step,error_type:error.name,status:'FAIL',completed:checks},null,2))
 // Playwright errors may embed authentication headers. Do not export them.
 throw new Error('Operational Browser gate failed; sanitized evidence recorded')
} finally {await browser.close()}
