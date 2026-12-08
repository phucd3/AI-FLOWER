import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { chromium } from 'playwright'

const origin=process.env.CATALOG_TEST_ORIGIN||'http://127.0.0.1:18680'
assert(['127.0.0.1','localhost'].includes(new URL(origin).hostname),'Isolated local TEST browser only')
const output=process.env.CATALOG_TEST_OUTPUT||'test-results/catalog-search-layer'
await mkdir(output,{recursive:true})
const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})})
const results=[]
try{
 for(const width of [390,768,1440]){
  const context=await browser.newContext({viewport:{width,height:950}}),page=await context.newPage(),errors=[],writes=[]
  page.on('pageerror',error=>errors.push(error.message))
  await page.route('**/api/v1/**',route=>{
   const request=route.request(),path=new URL(request.url()).pathname
   if(request.method()!=='GET'){writes.push(path);return route.abort()}
   if(path.endsWith('/auth/me'))return route.fulfill({status:401,json:{detail:'TEST anonymous'}})
   if(path.endsWith('/storefront-mode'))return route.fulfill({json:{demo_read_only:false,operations:{cod_checkout:true,operational_guard:true}}})
   if(path.endsWith('/catalog/suggestions'))return route.fulfill({json:{query:'hoa hong',items:Array.from({length:8},(_,i)=>({type:'product',label:`Mẫu hoa hồng TEST ${i+1}`,query:`Mẫu hoa hồng TEST ${i+1}`,product_id:i+1,shop_id:1}))}})
   return route.fulfill({json:[]})
  })
  await page.goto(origin,{waitUntil:'networkidle'})
  const input=page.getByRole('combobox').first();await input.fill('hoa hong')
  const options=page.getByRole('option');await options.nth(7).waitFor()
  for(const index of Array.from({length:8},(_,index)=>index)){
   const option=options.nth(index);await option.scrollIntoViewIfNeeded()
   assert(await option.evaluate(element=>{
    const r=element.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)
    return element.contains(hit)
   }),'Suggestion must be visible and pointer-accessible above hero artwork and clipping')
  }
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
  await page.screenshot({path:`${output}/home-${width}.png`})
  await options.nth(7).click();await page.waitForURL(url=>url.pathname==='/product/8')
  assert.deepEqual(errors,[]);assert.deepEqual(writes,[])
  results.push({width,all_suggestions_reachable:true,pointer_hit_test:true,actual_selection:true,errors,writes})
  await context.close()
 }
 await writeFile(`${output}/results.json`,JSON.stringify(results,null,2));console.log(JSON.stringify(results))
}finally{await browser.close()}
