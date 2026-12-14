import assert from 'node:assert/strict'
import {chromium} from 'playwright'
import fs from 'node:fs/promises'
const [executablePath,origin,out]=process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));await fs.mkdir(out,{recursive:true})
const browser=await chromium.launch({executablePath}),results=[]
try{
 for(const width of [1366,390,360]){
  const page=await browser.newPage({viewport:{width,height:844}}),writes=[],errors=[]
  let units=0
  const v={id:7,name:'Bó 10 bông TEST',price:400000,stock_quantity:2,is_active:true,availability_type:'SAME_DAY',minimum_preorder_days:0,preparation_time_days:0,daily_capacity:null,image_urls:[]}
  const p={id:1,shop_id:1,shop_name:'Shop TEST',name:'Hoa trong ngày TEST',description:'Mẫu tổng hợp kiểm thử',flower_type:'Hoa hồng',color:'Đỏ',occasion:'Sinh nhật',material_type:'FRESH',base_price:400000,status:'ACTIVE',image_urls:[],video_urls:[],options:[],variants:[v],review_count:0,rating:null,sold_quantity:null,sold_quantity_status:'UNAVAILABLE'}
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',route=>{
   const r=route.request(),u=new URL(r.url())
   if(u.origin!==origin)return route.abort()
   if(!u.pathname.startsWith('/api/'))return route.continue()
   const path=u.pathname.replace('/api/v1','')
   if(path==='/auth/me')return route.fulfill({json:{id:2,role:'CUSTOMER',full_name:'Khách TEST'}})
   if(path==='/storefront-mode')return route.fulfill({json:{demo_read_only:false,operations:{operational_guard:true,cod_checkout:true}}})
   if(path==='/cart/items'&&r.method()==='POST'){
    const body=r.postDataJSON();writes.push(body);assert(body.quantity<=2);units=body.quantity
    return route.fulfill({json:{cart_item_id:31}})
   }
   assert.equal(r.method(),'GET','No order or unrelated mutation allowed')
   if(path==='/cart')return route.fulfill({json:{items:units?[{id:31,product_id:1,variant_id:7,quantity:units,name:p.name,variant_name:v.name,unit_price:v.price,line_total:units*v.price,stock_quantity:2,availability_type:'SAME_DAY',shop_id:1,shop_name:'Shop TEST',option_ids:[],options:[]}]:[]}})
   if(path==='/products/1')return route.fulfill({json:p})
   if(path==='/products'||path.startsWith('/catalog/products'))return route.fulfill({json:[p]})
   if(path.endsWith('/reviews/summary'))return route.fulfill({json:{review_count:0,rating:null,stars:{}}})
   return route.fulfill({json:[]})
  })
  await page.goto(origin+'/product/1')
  await page.getByText('Hoa trong ngày · Tồn có thể bán: 2',{exact:true}).waitFor()
  await page.getByText('Chất liệu',{exact:true}).locator('..').getByText('Hoa tươi',{exact:true}).waitFor()
  await page.getByRole('button',{name:'Tăng số lượng',exact:true}).click()
  assert(await page.getByRole('button',{name:'Tăng số lượng',exact:true}).isDisabled())
  await page.getByRole('button',{name:'Thêm vào giỏ',exact:true}).click()
  await page.waitForFunction(()=>document.body.textContent.includes('Đã thêm vào giỏ'))
  assert.equal(writes.length,1);assert.equal(writes[0].quantity,2)
  await page.goto(origin+'/cart')
  await page.getByText('Hoa trong ngày · Còn 2',{exact:true}).waitFor()
  const geometry=await page.evaluate(()=>({width:innerWidth,document:document.documentElement.scrollWidth}))
  assert(geometry.document<=width+1);assert.deepEqual(errors,[])
  await page.screenshot({path:out+'/cart-'+width+'.png',fullPage:true})
  results.push({width,...geometry,writes,errors});await page.close()
 }
 await fs.writeFile(out+'/results.json',JSON.stringify({scope:'Real product/cart UI with synthetic API; PostgreSQL/API qualification is separate',results},null,2))
 console.log('PASS Material, dated sale quantity cap, add/cart and three responsive widths')
}finally{await browser.close()}
