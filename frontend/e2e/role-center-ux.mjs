import assert from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'

const oldTime = new Date(Date.now() - 2 * 86400000 - 3600000).toISOString()
const mode = { demo_read_only:false, operations:{ operational_guard:true, cod_checkout:true, financial_decisions:false, wallet_spending:false } }
const locked = { business_write_allowed:false,can_dispatch:false,can_prepare:false,can_report_cod:false,can_finance_review:false,can_reconcile_payos:false,locked_reason:'Hồ sơ lịch sử ngoài phạm vi COD mới; giữ nguyên để đối soát.' }
const allowed = { business_write_allowed:true,can_dispatch:true,can_prepare:true,can_report_cod:true,can_finance_review:false,can_reconcile_payos:false,locked_reason:null }
const product = {id:101,shop_id:51,name:'Bó hồng TEST',status:'ACTIVE',base_price:200000,image_urls:[],video_urls:[],options:[],
  variants:[{id:201,name:'Mẫu TEST',sku:'TEST-201',price:200000,stock_quantity:5,sellable_stock_quantity:5,is_active:true,availability_type:'IN_STOCK',image_urls:[]}]}
const sellerOrder = (id, operations, status='PREPARING') => ({id,order_id:id,order_code:'TEST-'+id,shop_name:'Vườn TEST',customer_name:id===4?'Đặng Lịch sử':'Khách mới TEST',
  customer_phone:'0900000000',shipping_address:'Địa chỉ TEST',status,payment_method:id===4?'PAYOS':'COD',payment_status:'UNPAID',seller_payout:200000,subtotal:200000,commission_amount:0,
  created_at:oldTime,requested_delivery_date:oldTime.slice(0,10),requested_time_slot:'09:00-10:00',sla:{sla_end_at:oldTime},operations,
  items:[{product_name:product.name,variant_name:'Mẫu TEST',quantity:1,line_total:200000}],
  delivery:{status:'SEARCHING_DRIVER',job:{id, status:'SEARCHING_DRIVER',assigned_at:null,picked_up_at:null,delivered_at:null}}})
const orders = [sellerOrder(4,locked),sellerOrder(7,allowed),{...sellerOrder(8,allowed,'DELIVERED'),settled_revenue:150000,payment_status:'PAID'}]
const report = {data_mode:'TEST',from:'2026-12-01',to_exclusive:'2026-12-09',summary:{sla_counts:{},orders:0,parcels:0},trends:[],rows:[],alerts:[],shops:[],cod_evidence:[],obligations:null,top_shops:[],top_products:[],previous_summary:{},payment_methods:[],balances:{}}

export async function verifyRoleCenters(browser, origin, directory, widths=[390,768,1440], roles=['SELLER','ADMIN']) {
  await mkdir(directory,{recursive:true})
  const results = []
  for (const width of widths) for (const role of roles) {
    const context = await browser.newContext({viewport:{width,height:({360:800,390:844,768:1024,1024:768,1280:720,1366:768,1920:1080}[width]||950)}}), navigations=[]
    try {
      const page = await context.newPage(), errors=[], writes=[]
      page.on('framenavigated',frame=>{if(frame===page.mainFrame())navigations.push(new URL(frame.url()).search)})
      page.setDefaultTimeout(12000)
      let misCalls=0, summaryFailure=false, queueRevision=0
      page.on('pageerror',error=>errors.push(error.message))
      await page.route('**/api/v1/**',async route=>{
        const request=route.request(),url=new URL(request.url()),path=url.pathname.slice(7)
        if(request.method()!=='GET'){writes.push(path);return route.fulfill({status:500,json:{detail:'TEST readonly proof forbids writes'}})}
        const ok=json=>route.fulfill({json}), fail=()=>route.fulfill({status:503,json:{detail:'Nguồn TEST tạm thời chưa sẵn sàng'}})
        if(path==='/auth/me')return ok({id:role==='SELLER'?3:1,role,full_name:role+' TEST',email:role.toLowerCase()+'@example.invalid'})
        if(path==='/storefront-mode')return ok(mode)
        if(path==='/products')return ok([])
        if(path==='/seller/shop')return ok({id:51,name:'Vườn TEST',city:'Hồ Chí Minh',district:'Quận 1',status:'ACTIVE',featured_product_ids:[],promo_banners:[],image_urls:[]})
        if(path==='/seller/products')return ok([product])
        if(path==='/seller/orders')return ok(orders)
        if(path==='/seller/categories')return ok([{id:1,name:'Hoa TEST'}])
        if(path==='/seller/ai/insights')return ok({generated_at:new Date().toISOString(),metrics:{out_of_stock_count:0},recommendations:[],revenue_7d:[]})
        if(path==='/admin/summary')return summaryFailure?fail():ok({total_orders:3,pending_orders:2,gmv:600000,total_sellers:1,active_sellers:1,delivered_orders:1,cancelled_orders:0,top_products:[],average_order_value:200000})
        if(path==='/admin/finance/approval-policy')return ok({single_admin:true,limit_vnd:5000000})
        if(path==='/admin/finance/work-queue')return ok({cases:1,withdrawals:0,cod:1})
        if(path==='/admin/orders')return ok(orders.map(order=>({...order,total_amount:230000,delivery_fee:30000,paid_at:null,delivered_at:null})))
        if(path==='/admin/delivery-jobs')return ok([4,7].map(id=>({id,status:'SEARCHING_DRIVER',seller_order_id:id,order_code:'TEST-'+id,operations:id===4?locked:allowed,delivery:{type:'STANDARD',status:'SEARCHING_DRIVER',address:'Địa chỉ TEST',date:oldTime.slice(0,10),slot:'09:00-10:00',fee:30000,sla_deadline_at:oldTime,sla_breached:true}})))
        if(path==='/admin/drivers')return ok([{id:1,full_name:'Tài xế TEST',status:'AVAILABLE',phone:'0900000000'}])
        if(['/admin/wallets','/admin/wallet-transactions','/admin/users','/admin/shops'].includes(path))return ok([])
        if(path==='/admin/mis/finance'){misCalls++;return ok(report)}
        if(path==='/delivery-incidents')return ok([{parcel_id:4,order_code:'TEST-4',shop:queueRevision?'Cửa hàng cập nhật TEST':'Vườn TEST',pending:true,flags:['PENDING','OVERDUE'],job_status:'SEARCHING_DRIVER',amount_vnd:200000,operations:locked,created_at:oldTime,due_at:oldTime,request_types:['REPORT'],next_step:'Nhà bán bổ sung chứng từ.'}])
        if(path==='/delivery-incidents/4')return ok({operations:locked,parcel_id:4,order_code:'TEST-4',job_id:4,job_status:'SEARCHING_DRIVER',parcel_status:'PREPARING',attempt_count:1,shop:'Vườn TEST',customer:'Khách TEST',sla_end_at:oldTime,sla_status:'OVERDUE',sla_minutes:3001,reason_code:'NO_DRIVER_AVAILABLE',failed_attempts:0,assignment_timeouts:1,goods_vnd:200000,fee_vnd:30000,payment_method:'COD',payment_status:'UNPAID',requests:[{id:1,kind:'REPORT',status:'NEEDS_EVIDENCE',created_at:oldTime,actor_user_id:3,next_step:'Nhà bán bổ sung chứng từ.'}],prepaid_cases:[],history:[]})
        if(path.includes('/notifications')||path.includes('/conversations'))return ok([])
        return fail() // Exercise explicit unavailable states for unchanged deep feature panels.
      })
      const snap=async name=>{
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`${role} ${name} overflow ${width}`)
        await page.screenshot({path:join(directory,`${role}-${name}-${width}.png`),animations:'disabled'})
      }
      await page.goto(origin+(role==='SELLER'?'/seller':'/admin'))
      const tablist=page.getByRole('tablist',{name:role==='SELLER'?'Quản lý shop':'Điều hướng quản trị'})
      const mobileAdmin=role==='ADMIN'&&width<=900
      const nav=async(name)=>{if(mobileAdmin){const option=page.getByRole('combobox',{name:'Chọn mục quản trị'}).getByRole('option',{name,exact:true});await page.getByRole('combobox',{name:'Chọn mục quản trị'}).selectOption(await option.getAttribute('value'))}else await tablist.getByRole('tab').filter({has:page.getByText(name,{exact:true})}).click()}
      if(mobileAdmin)await page.getByRole('combobox',{name:'Chọn mục quản trị'}).waitFor();else await tablist.getByRole('tab',{name:'Tổng quan',exact:true}).waitFor()
      await page.locator('.roleMetric').filter({hasText:role==='SELLER'?'Đã quyết toán':'Tổng giá trị tiền hàng'}).getByText(role==='SELLER'?'150.000đ':'600.000 ₫',{exact:true}).waitFor()
      assert.equal(misCalls,0,'MIS must not load into the daily overview')
      await snap('overview')
      await page.addScriptTag({content:await readFile(new URL('../node_modules/axe-core/axe.min.js',import.meta.url),'utf8')})
      const axe=await page.evaluate(async()=>(await window.axe.run(['.roleSidebar','.roleMetrics','.rolePriority'])).violations.map(v=>({id:v.id,impact:v.impact})))
      assert.deepEqual(axe,[],'new workspace navigation and overview accessibility')
      if(!mobileAdmin){
        const first=tablist.getByRole('tab',{selected:true});await first.focus();await first.press('ArrowDown')
        const second=role==='SELLER'?'orders':'mis'
        await page.locator('#'+role.toLowerCase()+'-tab-'+second+'[aria-selected="true"]').waitFor()
        assert.equal(await tablist.getByRole('tab').evaluateAll(tabs=>tabs.filter(tab=>tab.tabIndex===0).length),1)
      }else{
        await page.getByRole('combobox',{name:'Chọn mục quản trị'}).focus()
        await page.keyboard.press('Home')
        assert.equal(await page.getByRole('combobox',{name:'Chọn mục quản trị'}).inputValue(),'overview')
      }
      await nav(role==='SELLER'?'Đơn hàng':'Toàn bộ Đơn hàng')
      await page.getByRole('searchbox',{name:'Tìm đơn hàng',exact:true}).fill('dang')
      await page.getByText('Đặng Lịch sử',{exact:true}).waitFor()
      await page.getByText('Khách mới TEST',{exact:true}).first().waitFor({state:'hidden'})
      assert.equal(await page.getByText('Khách mới TEST',{exact:true}).count(),0)
      await page.getByRole('combobox',{name:'Trạng thái đơn',exact:true}).selectOption('DELIVERED')
      await page.getByText('Đặng Lịch sử',{exact:true}).waitFor({state:'hidden'})
      assert.equal(await page.getByText('Đặng Lịch sử',{exact:true}).count(),0)
      await page.getByRole('searchbox',{name:'Tìm đơn hàng',exact:true}).fill('')
      await page.getByRole('combobox',{name:'Trạng thái đơn',exact:true}).selectOption('ALL')
      await page.waitForURL(url=>!url.searchParams.has('orders_status')&&!url.searchParams.has('orders_q'))
      if(role==='SELLER'){
        assert(await page.locator('.sellerOrderManager .sellerStat b').evaluateAll(values=>values.every(value=>{
          const amount=value.getBoundingClientRect(),card=value.closest('.sellerStat').getBoundingClientRect()
          return amount.left>=card.left&&amount.right<=card.right&&value.scrollWidth<=value.clientWidth+1
        })),'Full VND amounts must remain visible inside each KPI card')
        const legacy=page.locator('.premiumOrderCard').filter({hasText:'TEST-4'})
        assert.equal(await legacy.getByRole('button',{name:/Đã chuẩn bị xong|Gửi biên nhận/}).count(),0)
        await legacy.getByText(/Hồ sơ lịch sử ngoài phạm vi COD mới/).waitFor()
        const current=page.locator('.premiumOrderCard').filter({hasText:'TEST-7'})
        await current.getByRole('button',{name:/Đã chuẩn bị xong/}).waitFor()
        assert.equal(await current.getByRole('button',{name:/Đã chuẩn bị xong/}).count(),1)
        await current.getByRole('list',{name:'Tiến trình đơn hàng'}).waitFor()
        await current.getByText(/Quá hạn .*ngày/).waitFor()
        await page.getByRole('searchbox',{name:'Tìm đơn hàng',exact:true}).fill('dang')
        await legacy.getByRole('button',{name:'TEST-4',exact:true}).click()
        const detail=page.getByRole('dialog',{name:'Xử lý sự cố giao hàng'})
        await detail.waitFor();await detail.getByRole('button',{name:'Đóng',exact:true}).click();await detail.waitFor({state:'hidden'})
        await page.waitForURL(url=>!url.searchParams.has('incident'))
        assert.equal(new URL(page.url()).searchParams.get('orders_q'),'dang','opening and closing a parcel must retain order filters')
        await page.getByRole('searchbox',{name:'Tìm đơn hàng',exact:true}).fill('')
        await page.waitForURL(url=>!url.searchParams.has('orders_q'))
      }else{
        assert.equal(await page.getByRole('button',{name:'Đối soát payOS',exact:true}).count(),0)
        await page.getByRole('button',{name:'#4 · Tiến trình',exact:true}).click()
        await page.getByRole('region',{name:'Tiến trình đơn 4'}).waitFor()
      }
      await snap('orders')
      await nav(role==='SELLER'?'Sản phẩm':'Vận đơn & Tuyến giao')
      await page.goBack()
      assert.equal(new URL(page.url()).searchParams.get('tab'),'orders','browser back restores workspace')
      await page.goForward()
      assert.equal(new URL(page.url()).searchParams.get('tab'),role==='SELLER'?'products':'deliveries')
      if(role==='ADMIN'){
        const legacy=page.getByRole('group',{name:'Cuốc giao 4',exact:true})
        assert.equal(await legacy.getByRole('button',{name:'Phân công tài xế',exact:true}).count(),0)
        const current=page.getByRole('group',{name:'Cuốc giao 7',exact:true})
        await current.getByRole('button',{name:'Phân công tài xế',exact:true}).click()
        await current.getByRole('combobox',{name:'Tài xế cho cuốc 7'}).selectOption('1')
        assert(!(await current.getByRole('button',{name:'Xác nhận phân công',exact:true}).isDisabled()))
        await current.getByRole('button',{name:'Hủy',exact:true}).click()
        await snap('dispatch-guards')
        await nav('Báo cáo & Phân tích')
        const mis=page.getByRole('region',{name:'MIS tài chính Admin'})
        await mis.waitFor();await mis.getByLabel('Từ ngày').fill('2026-12-01')
        await snap('mis')
        await nav('Tổng quan')
        await mis.waitFor({state:'hidden'})
        assert(!(await mis.isVisible()))
        await nav('Báo cáo & Phân tích')
        assert.equal(await mis.getByLabel('Từ ngày').inputValue(),'2026-12-01','MIS filter context survives workspace navigation')
      }
      await nav(role==='SELLER'?'Sự cố đơn hàng':'Yêu cầu đơn hàng')
      const incident=page.getByRole('article',{name:'Xử lý sự cố giao hàng'})
      await incident.getByText('2 ngày 2 giờ 1 phút',{exact:false}).waitFor()
      await incident.getByText('Nhà bán bổ sung chứng từ',{exact:true}).waitFor()
      assert.equal(await incident.getByRole('button',{name:/Gửi yêu cầu|Gửi thông tin bổ sung|Mở phân công/}).count(),0)
      await snap('incident-locked')
      await nav('Tổng quan')
      await page.getByRole('tabpanel').getByRole('heading',{name:'Tổng quan',exact:true}).waitFor()
      queueRevision++
      await nav(role==='SELLER'?'Sự cố đơn hàng':'Yêu cầu đơn hàng')
      await page.locator('.incidentQueueList').getByText('Kiện #4 · Cửa hàng cập nhật TEST',{exact:true}).waitFor()
      // Every original workspace remains reachable, including safe error states of deep unchanged panels.
      const all=mobileAdmin?await page.getByRole('combobox',{name:'Chọn mục quản trị'}).getByRole('option').evaluateAll(options=>options.map(option=>option.value)):await tablist.getByRole('tab').evaluateAll(tabs=>tabs.map(tab=>tab.id))
      for(const id of all){if(mobileAdmin)await page.getByRole('combobox',{name:'Chọn mục quản trị'}).selectOption(id);else await page.locator('[id="'+id+'"]').click();await page.getByRole('tabpanel').waitFor()}
      if(width<801){await page.getByRole('combobox',{name:role==='ADMIN'?'Chọn mục quản trị':'Chuyển workspace',exact:true}).selectOption('overview');await page.getByRole('tabpanel').getByRole('heading',{name:'Tổng quan',exact:true}).waitFor()}
      if(role==='ADMIN'){
        summaryFailure=true;await page.goto(origin+'/admin')
        await page.getByRole('alert').filter({hasText:'Một số dữ liệu quản trị chưa tải được'}).waitFor()
        await page.locator('.roleMetric').filter({hasText:'Tổng giá trị tiền hàng'}).getByText('Chưa xác định',{exact:true}).waitFor()
        await snap('overview-source-error')
      }
      assert.deepEqual(errors,[],'no rendered workspace errors')
      assert.deepEqual(writes,[],'read-only browser fixtures must never write')
      results.push({role,width,allWorkspaceTabs:all.length,keyboard:true,history:true,lockedRows:true,queueRefresh:true,axe,runtimeErrors:errors,writes})
    }catch(error){
      const page=context.pages()[0]
      if(page){await page.screenshot({path:join(directory,`${role}-failure-${width}.png`),fullPage:true});await writeFile(join(directory,`${role}-failure-${width}.txt`),(await page.locator('body').innerText())+'\n'+error.message+'\n'+JSON.stringify(navigations))}
      throw error
    }finally{await context.close()}
  }
  await writeFile(join(directory,'results.json'),JSON.stringify({scope:'SYNTHETIC_READONLY_TEST_BROWSER',results},null,2))
  return results
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
  const {chromium}=await import('playwright')
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'})
  try{console.log(JSON.stringify(await verifyRoleCenters(browser,process.env.ROLE_TEST_ORIGIN||'http://127.0.0.1:18678',process.env.ROLE_SCREENSHOTS||'C:/AI-FLOWER.tmp/role-center-browser'),null,2))}
  finally{await browser.close()}
}
