import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const executablePath = process.env.BROWSER_EXECUTABLE || process.argv[2]
if (!executablePath) throw new Error('Pass Chromium executable path')
const origin = process.env.CRM_E2E_ORIGIN || 'http://127.0.0.1:5175'
const browser = await chromium.launch({ executablePath, args:['--no-proxy-server'] })
const customers = [
  { customer_id:21, customer_name:'Khách TEST 21', transaction_count:2, last_purchase_at:'2026-11-30T08:00:00+07:00', recency_days:0, gross_purchase_vnd:'120000', customer_refunded_vnd:'10000', seller_refund_share_vnd:'7000', net_purchase_vnd:'110000', rfm_status:'MEASURED' },
  { customer_id:22, customer_name:'Khách TEST 22', transaction_count:0, last_purchase_at:null, recency_days:null, gross_purchase_vnd:'0', customer_refunded_vnd:'0', seller_refund_share_vnd:'0', net_purchase_vnd:'0', rfm_status:'NO_QUALIFYING_TRANSACTIONS' },
]
let role = 'ADMIN'
let policies=[]
let campaigns=[]
try {
  const page = await browser.newPage({ viewport:{ width:1440, height:1000 } })
  page.on('pageerror', error => { console.error('CRM-PAGE-ERROR', error.message) })
  page.on('console', message => { if(message.type()==='error') console.error('CRM-CONSOLE-ERROR',message.text()) })
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url()); const path = url.pathname.slice('/api/v1'.length)
    const reply = data => route.fulfill({ status:200, contentType:'application/json', body:JSON.stringify(data) })
    if (path === '/auth/me') return reply({ id:role==='ADMIN'?99:20, role, full_name:'Tài khoản CRM TEST', email:'crm@example.test' })
    if (path === '/products') return reply([])
    if (path === '/vouchers') return reply([])
    if (path === '/admin/mis/finance') return reply({data_mode:'TEST',timezone:'Asia/Ho_Chi_Minh',from:'2026-11-01',to_exclusive:'2026-12-01',bucket:'day',date_basis:'created',updated_at:'2026-11-30T10:00:00+07:00',filters:{},summary:{sla_counts:{}},rows:[],alerts:[],shops:[],trends:[],previous_summary:{},top_shops:[],top_products:[],cod_evidence:[],obligations:null,payment_methods:[],balances:{seller_wallet_current_vnd:'0',seller_withdrawal_reserved_vnd:'0',seller_paid_vnd:'0',pending_settlement_estimate_vnd:'0',cod_reported_waiting_reconciliation_vnd:'0',driver_wallet_credited_vnd:'0',driver_withdrawal_reserved_vnd:'0',driver_paid_vnd:'0',driver_wallet_available_vnd:'0'}})
    if (path === '/seller/shop') return reply({ id:1, name:'Shop CRM TEST', status:'ACTIVE' })
    if (path === '/seller/products' || path === '/seller/orders') return reply([])
    if (path === '/customer/crm/profile') return reply({ preferred_flowers:[],preferred_colors:[],budget_min_vnd:null,budget_max_vnd:null,special_occasions:[] })
    if (path === '/customer/crm/consents') return reply({ current:[],history:[] })
    if (path === '/customer/crm/tickets') return reply({ tickets:[] })
    if (path === '/customer/crm/loyalty') return reply({ balance_points:3,held_points:2,debt_points:0,policy_status:'NOT_ACTIVATED',
      entries:[{id:1,type:'EARN',points_delta:5,expires_at:'2027-11-30T08:00:00+07:00'}] })
    if (path.startsWith('/customer/crm/')) return reply({})
    if (path.startsWith('/admin/') || path.startsWith('/seller/')) {
      if (path === '/admin/crm/policies') return reply({policies})
      if (path === '/admin/crm/policies/drafts') { const policy={id:1,version:1,policy_type:'RFM',status:'DRAFT',policy_json:JSON.parse(route.request().postData()).policy_json}; policies=[policy,...policies]; return reply(policy) }
      if (path === '/admin/crm/policies/1/preview') return reply({status:'DRAFT_PREVIEW',policy_id:1,version:1,counts:{NEW:4,RETURNING:3,LOYAL:2,VIP:1,AT_RISK:1,INACTIVE:0,POTENTIAL:5},sample:[]})
      if (path === '/admin/crm/policies/1/confirm') { policies=policies.map(row=>({...row,status:'APPROVED'})); return reply({id:1,status:'APPROVED'}) }
      if (path === '/admin/crm/campaigns') return reply({campaigns})
      if (path === '/admin/crm/campaigns/drafts') {
        const draft = { ...JSON.parse(route.request().postData()), id:1, status:'DRAFT' }
        campaigns = [draft]
        return reply(draft)
      }
      if (path === '/admin/crm/campaigns/1/preview') return reply({audience_count:2, consented_by_channel:{EMAIL:1,SMS:0,PUSH:0}})
      if (path === '/admin/crm/campaigns/1/approve' || path === '/admin/crm/campaigns/1/pause') {
        assert.equal(route.request().method(), 'POST')
        campaigns = [{...campaigns[0], status:path.endsWith('approve')?'APPROVED':'PAUSED'}]
        return reply(campaigns[0])
      }
      if (path === '/admin/crm/campaigns/1/report') return reply({status:'INSUFFICIENT_DATA', note:'Cần chiến dịch đã duyệt và có voucher liên kết.'})
      if (path === '/admin/crm/tickets') return reply({tickets:[{id:7,customer_id:21,order_id:200,category:'REFUND',priority:'HIGH',status:'OPEN',subject:'Đề nghị hỗ trợ hoàn tiền',description:'Khách cần kiểm tra yêu cầu hoàn tiền.',created_at:'2026-11-30T08:00:00+07:00'}]})
      if (path === '/admin/crm/tickets/7/actions') {
        const body = JSON.parse(route.request().postData())
        assert.equal(body.priority, 'URGENT')
        return reply({status:'IN_PROGRESS', priority:body.priority})
      }
      if (path.endsWith('/crm/customers')) return reply({ updated_at:'2026-11-30T10:00:00+07:00', total:2, offset:0, limit:25,
        summary:{ customers:2, qualifying_transactions:2, repeat_customers:1, new_customers:0, gross_purchase_vnd:'120000', customer_refunded_vnd:'10000', net_purchase_vnd:'110000', measured_net_customers:1, unknown_refund_allocations:0 }, customers })
      if (path.includes('/crm/customers/21')) return reply({ customer_id:21, customer_name:role==='ADMIN'?'Khách TEST 21':'Khách hàng #21',
        order_history:[{order_id:200,order_code:'ORD-CRM-200',order_status:'DELIVERED',payment_status:'PARTIALLY_REFUNDED',gross_vnd:'120000',customer_refunded_vnd:'10000',seller_refund_share_vnd:'7000',net_purchase_vnd:'110000',shops:['Shop CRM TEST'],paid_at:'2026-11-30T08:00:00+07:00'}],
        reviews:[{id:4,rating:5,product_name:'Hoa TEST',shop_name:'Shop CRM TEST',comment:'Đẹp',created_at:'2026-11-30T08:00:00+07:00'}],
        conversations:[{id:5,shop_name:'Shop CRM TEST',message_count:2,last_message_at:'2026-11-30T08:00:00+07:00'}],tickets:[],tickets_status:'NOT_CONFIGURED',
        loyalty:role==='ADMIN'?{balance_points:3,held_points:2,debt_points:0}:null })
      if (path.includes('/crm/')) return route.fulfill({ status:403, contentType:'application/json', body:JSON.stringify({detail:'forbidden'}) })
      if (path === '/admin/summary') return reply({ total_orders:0,total_users:0,gmv:0,top_products:[] })
      return reply([])
    }
    return reply([])
  })

  for (const [as, path] of [['ADMIN','/admin?tab=crm'],['SELLER','/seller?tab=crm']]) {
    role = as
    await page.setViewportSize({ width:1440,height:960 })
    await page.goto(origin + path)
    await page.getByRole('heading',{name:as==='ADMIN'?'Trung tâm khách hàng':'Khách hàng của shop'}).waitFor()
    if(as==='ADMIN') {
      await page.getByText('Đề nghị hỗ trợ hoàn tiền').waitFor()
      await page.getByLabel('Mức ưu tiên yêu cầu 7').selectOption('URGENT')
      await page.getByLabel('Ghi chú yêu cầu 7').fill('Cần xử lý yêu cầu khẩn cấp.')
      const [update] = await Promise.all([
        page.waitForResponse(response => response.url().endsWith('/admin/crm/tickets/7/actions')),
        page.getByRole('button', {name:'Cập nhật', exact:true}).click(),
      ])
      assert.equal((await update.json()).priority, 'URGENT')
      await page.getByRole('heading',{name:'Chính sách và phiên bản'}).waitFor()
      await page.getByLabel('Khách mới').waitFor().catch(async()=>page.getByLabel('Đơn để xếp khách mới').waitFor())
      await page.getByRole('button',{name:'Lưu phiên bản DRAFT'}).first().click()
      await page.getByRole('button',{name:'Xem trước nhóm'}).waitFor()
      await page.getByRole('button',{name:'Xem trước nhóm'}).click()
      await page.getByText('Xem trước v1 · chưa kích hoạt').waitFor()
      page.once('dialog', dialog=>dialog.accept())
      await page.getByRole('button',{name:'Xác nhận kích hoạt'}).click()
      await page.getByText('Đã xác nhận Phân nhóm khách hàng (RFM) v1.').waitFor()
      await page.getByText('Chiến dịch chăm sóc khách hàng', {exact:true}).click()
      await page.getByLabel('Tên chiến dịch').fill('Chăm sóc tháng 12')
      await page.getByRole('button',{name:'Lưu nháp chiến dịch'}).click()
      await page.getByRole('button',{name:'Xem trước đối tượng'}).click()
      await page.getByText('2 khách trong nhóm').waitFor()
      page.once('dialog', dialog => dialog.accept())
      await page.getByRole('button',{name:'Duyệt cấu hình'}).click()
      await page.getByRole('button',{name:'Tạm dừng'}).click()
      await page.getByText('Chăm sóc tháng 12 · Đã tạm dừng').waitFor()
      await page.getByRole('button',{name:'Xem báo cáo'}).click()
      await page.getByText('Cần chiến dịch đã duyệt và có voucher liên kết.').waitFor()
    }
    await page.getByText('Khách TEST 21').waitFor()
    await page.getByText('110.000 ₫').waitFor().catch(async()=>page.getByText(/110.000/).first().waitFor())
    await page.getByRole('button',{name:'Khách TEST 21'}).click()
    await page.getByRole('dialog',{name:'Hồ sơ khách hàng'}).getByText('ORD-CRM-200').waitFor()
    await page.getByRole('dialog').getByText('Đánh giá đã gửi').waitFor()
    if (as==='ADMIN') await page.getByRole('dialog').getByText('Khả dụng 3 · Đang giữ 2 · Cần bù 0').waitFor()
    if (as==='SELLER') await page.getByRole('dialog').getByText('Khách hàng #21').waitFor()
    await page.getByRole('button',{name:'Đóng hồ sơ'}).click()
    for (const width of [360,390,768,1024,1366,1440,1920]) {
      await page.setViewportSize({ width,height:960 })
      const dimensions = await page.evaluate(() => ({ scroll:document.documentElement.scrollWidth, width:innerWidth,
        overflow:[...document.querySelectorAll('body *')].map(node=>({tag:node.tagName,cls:typeof node.className==='string'?node.className:'',text:(node.innerText||'').slice(0,50),right:Math.round(node.getBoundingClientRect().right)})).filter(row=>row.right>innerWidth+2).slice(0,10) }))
      assert.ok(dimensions.scroll <= dimensions.width + 1, `${as} CRM overflow at ${width}px: ${JSON.stringify(dimensions)}`)
    }
  }
  role='CUSTOMER'; await page.setViewportSize({width:390,height:844}); await page.goto(origin+'/profile')
  await page.getByRole('heading',{name:'Sở thích, quyền riêng tư & hỗ trợ'}).waitFor()
  await page.getByText('Lịch sử điểm',{exact:true}).click()
  await page.getByText(/Tích điểm · 5 điểm/).waitFor()
  await page.getByLabel('Loại hoa yêu thích').fill('Hoa hồng')
  await page.getByRole('button',{name:'Lưu sở thích'}).click()
  await page.getByLabel('Email',{exact:true}).check()
  await page.getByLabel('Tiêu đề').fill('Cần hỗ trợ đơn hàng')
  await page.getByLabel('Nội dung').fill('Tôi muốn hỏi về trạng thái đơn hàng của mình.')
  await page.getByRole('button',{name:'Gửi yêu cầu'}).click()
  await page.getByRole('status').getByText('Đã gửi yêu cầu hỗ trợ.').waitFor()
  console.log('PASS CRM Admin/Seller, RFM refunds, 360 profile, customer consent/ticket, responsive 360/390/768/1024/1366/1440/1920')
} finally { await Promise.all(browser.contexts().map(context=>context.close())); await browser.close() }
