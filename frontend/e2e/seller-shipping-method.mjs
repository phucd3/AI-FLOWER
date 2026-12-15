import assert from 'node:assert/strict'
import {chromium} from 'playwright'
import fs from 'node:fs/promises'
const [executablePath,origin,out]=process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));await fs.mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath}),writes=[],errors=[],cases=[]
const product={id:1,shop_id:1,name:'Hoa sáp TEST',material_type:'WAX',description:'Sản phẩm tổng hợp để kiểm thử, không phải dữ liệu LIVE.',flower_type:'Hoa hồng',color:'Đỏ',occasion:'Quà tặng',status:'ACTIVE',base_price:400000,
 image_url:'/media/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.webp',image_urls:['/media/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.webp'],video_urls:[],options:[],variants:[{id:7,name:'Hộp TEST',sku:'TEST-EXTERNAL-7',price:400000,stock_quantity:2,sellable_stock_quantity:2,is_active:true,availability_type:'IN_STOCK',shipping_method:'INTERNAL',image_urls:[],minimum_preorder_days:0,preparation_time_days:0,daily_capacity:null}]}
try{
 const page=await browser.newPage({viewport:{width:1366,height:900}})
 page.on('pageerror',e=>errors.push(e.message))
 await page.route('**/*',route=>{
  const r=route.request(),u=new URL(r.url())
  if(u.origin!==origin)return route.abort()
  if(!u.pathname.startsWith('/api/'))return route.continue()
  const path=u.pathname.replace('/api/v1','')
  if(path==='/auth/me')return route.fulfill({json:{id:3,role:'SELLER',full_name:'Seller TEST',email:'seller@example.invalid'}})
  if(path==='/storefront-mode')return route.fulfill({json:{demo_read_only:false,operations:{operational_guard:false}}})
  if(path==='/seller/shop')return route.fulfill({json:{id:1,name:'Shop TEST',status:'ACTIVE',city:'Hà Nội',featured_product_ids:[],promo_banners:[],image_urls:[]}})
  if(path==='/seller/external-shipping/regions')return route.fulfill({json:{version:'VN-19-2025'}})
  if(path==='/seller/products')return route.fulfill({json:[product]})
  if(path==='/seller/categories')return route.fulfill({json:[{id:1,name:'Hoa TEST'}]})
  if(path==='/seller/products/1'&&r.method()==='PUT'){
   const body=r.postDataJSON();writes.push(body);assert.equal(body.variants[0].shipping_method,'EXTERNAL');return route.fulfill({json:{...product,...body}})
  }
  assert.equal(r.method(),'GET','No unrelated write permitted');return route.fulfill({json:[]})
 })
 await page.goto(origin+'/seller?tab=products');await page.getByRole('heading',{name:'Sản phẩm của shop',exact:true}).waitFor()
 await page.getByRole('button',{name:'Sửa',exact:true}).first().click()
 const control=page.getByLabel('Phương thức vận chuyển',{exact:true});await control.waitFor();assert.equal(await control.inputValue(),'INTERNAL')
 await control.selectOption('BOTH');assert.equal(await control.inputValue(),'BOTH');await control.selectOption('EXTERNAL')
 for(const [width,height] of [[1920,1080],[1366,768],[1024,768],[768,1024],[390,844],[360,800]]){
  await page.setViewportSize({width,height});const value=await page.evaluate(()=>({viewport:innerWidth,document:document.documentElement.scrollWidth}));assert(value.document<=width+1);cases.push({width,height,...value})
 }
 await page.screenshot({path:out+'/seller-shipping-360.png',fullPage:true})
 await page.getByRole('button',{name:'Lưu thay đổi',exact:true}).click()
 await page.getByRole('heading',{name:'Sản phẩm của shop',exact:true}).waitFor()
 assert.equal(writes.length,1);assert.deepEqual(errors,[])
 await fs.writeFile(out+'/results.json',JSON.stringify({scope:'Actual Seller editor and serialization with synthetic loopback API; real Backend contract tested separately',browser_executable:executablePath,cases,writes,errors},null,2))
 console.log('PASS Seller independent shipping dimension, three modes, six widths and actual save payload')
}finally{await browser.close()}
