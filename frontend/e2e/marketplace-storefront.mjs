import assert from 'node:assert/strict'
import {chromium} from 'playwright'
import fs from 'node:fs/promises'
import {verifySellerProductWorkspace} from './commercial-ui-ux.mjs'
const [executablePath,origin,out]=process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin))
await fs.mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath})
try{
 await verifySellerProductWorkspace(browser,origin,out+'/seller')
 const results=[]
 for(const width of [1366,390,360]){
  const page=await browser.newPage({viewport:{width,height:844}}),errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',route=>{
   const r=route.request(),u=new URL(r.url())
   if(u.origin!==origin)return route.abort()
   assert.equal(r.method(),'GET')
   if(u.pathname==='/shop-white.svg')return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="500"><rect fill="white" width="100%" height="100%"/></svg>'})
   if(!u.pathname.startsWith('/api/'))return route.continue()
   let json=[]
   if(u.pathname.endsWith('/auth/me'))json={id:2,role:'CUSTOMER',full_name:'Khách TEST'}
   if(u.pathname.endsWith('/storefront-mode'))json={demo_read_only:false,operations:{operational_guard:true}}
   if(u.pathname.includes('/shops/51'))json={shop:{id:51,name:'Cửa hàng hoa thử nghiệm tên dài',description:'Hoa tươi từ cửa hàng · thông tin tổng hợp TEST',hero_image_url:'/shop-white.svg',status:'ACTIVE'},products:[],featured_products:[]}
   return route.fulfill({json})
  })
  await page.goto(origin+'/shop/51')
  await page.locator('.shopHeroText h1').waitFor()
  const styles=await page.locator('.shopHeroText').evaluate(e=>({background:getComputedStyle(e).backgroundColor,text:getComputedStyle(e.querySelector('h1')).color,width:document.documentElement.scrollWidth,viewport:innerWidth}))
  assert(styles.width<=width+1)
  const rgb=styles.background.match(/[\d.]+/g).map(Number),alpha=rgb[3]
  const linear=v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}
  const l=rgb.slice(0,3).map(c=>linear(c*alpha+255*(1-alpha)))
  const contrast=1.05/(.2126*l[0]+.7152*l[1]+.0722*l[2]+.05)
  assert.equal(styles.text,'rgb(255, 255, 255)');assert(contrast>=4.5)
  assert.deepEqual(errors,[])
  await page.screenshot({path:out+'/shop-'+width+'.png',fullPage:true})
  results.push({width,...styles,contrast,errors});await page.close()
 }
 await fs.writeFile(out+'/shop-results.json',JSON.stringify({scope:'LOCAL browser with synthetic read-only API, white hero worst case',results},null,2))
 console.log('PASS Shop contrast/responsive and blank Seller price preview')
}finally{await browser.close()}
