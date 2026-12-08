import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import test from 'node:test'
import { chromium } from 'playwright'
import { preview } from 'vite'

const prefix='/api/v1'
const timestamp='2026-12-05T04:30:00Z'
const evidence=process.env.W04_EVIDENCE_DIR
const ids={ CUSTOMER:1, SELLER:10, DRIVER:11, ADMIN:15 }
const actorName={ CUSTOMER:'Khách hàng TEST', SELLER:'Nhà bán TEST', DRIVER:'Tài xế TEST', ADMIN:'Admin tài chính TEST' }
const sample={id:'test-source',amount_vnd:'45000',status:'PENDING',parcel_id:28,order_id:32,
  source_kind:'SELLER_CAPITAL_DEBIT',destination:'WALLET',created_at:timestamp,reason:'EVIDENCE_VERIFIED'}
const roleData={
  CUSTOMER:{customer_available:'0',customer_held:'0'},
  SELLER:{restricted_funding:'1035000',available:'90000',pending_estimate:'220000',reserved:'20000',
    commission_debt:'0',refund_debt:'16000',seller_cod_debt:'60000',seller_promotion_reserved:'100000'},
  DRIVER:{available:'9000',driver_earning_pending:'14000',reported_advance_vnd:'60000',
    reported_collection_pending_vnd:'218000',driver_reimbursement:'30000'},
}

test('finance W04 browser integration on four roles at 1440px and 360px', {timeout:120000}, async()=>{
  const server=await preview({build:{outDir:'dist/w04-test'},preview:{host:'127.0.0.1',port:0}})
  const origin='http://127.0.0.1:'+server.httpServer.address().port
  const browser=await chromium.launch({args:['--disable-background-networking']})
  if (evidence) await mkdir(evidence,{recursive:true})
  try {
    for (const width of [1440,360]) {
      for (const role of Object.keys(ids)) {
        let adminId=15, demo=false, consent=false
        let reviewed=false, decisions=0, consents=0, funding=null
        const context=await browser.newContext({viewport:{width,height:900},serviceWorkers:'block'})
        try {
          const page=await context.newPage()
          const errors=[]
          page.on('pageerror',error=>errors.push(error.message))
          const reactErrors=[]
          page.on('console',message=>{ if (message.type()==='error' && /TypeError|ReferenceError/.test(message.text())) reactErrors.push(message.text()) })
          page.setDefaultTimeout(7000)
          await context.route('**/*', async route=>{
            const req=route.request()
            const {origin:requestOrigin,pathname}=new URL(req.url())
            if (requestOrigin!==origin) return route.abort()
            if (!pathname.startsWith(prefix+'/')) return route.continue()
            const path=pathname.slice(prefix.length)
            const headers={'X-AI-Flower-Session':'w04-browser-fixture'}
            const ok=json=>route.fulfill({json,headers})
            const fail=status=>route.fulfill({status,json:{detail:'TEST'},headers})
            const id=role==='ADMIN'?adminId:ids[role]
            if (path==='/auth/login') return ok({access_token:'w04-test-actor-'+id})
            if (path==='/auth/logout') return route.fulfill({status:204})
            if (path==='/auth/me') return req.headers().authorization==='Bearer w04-test-actor-'+id
              ? ok({id,role,full_name:actorName[role]}) : fail(401)
            if (path==='/storefront-mode') return ok({demo_read_only:demo})
            if (path==='/finance/w04/capabilities') return ok({financial_admin:role==='ADMIN',read_only:demo,refund_enabled:!demo,reconciliation_enabled:!demo,capital_enabled:!demo,review_release_enabled:!demo,review_return_enabled:!demo})
            if (path==='/finance/w04/wallet') {
              const source_kind={CUSTOMER:'PAYOS',SELLER:'SELLER_CAPITAL_DEBIT',DRIVER:'DRIVER_COD_ADVANCE'}[role]
              return ok({role,wallet_active:role==='CUSTOMER'?null:true,balances:roleData[role],limits:role==='DRIVER'?{}:{
                FUNDING:{min_vnd:12000,max_vnd:1700000,daily_vnd:2000000,monthly_vnd:3000000}
              },refunds:{items:[{...sample,source_kind,status:role==='CUSTOMER'?'PENDING':'APPLIED',
                destination:role==='CUSTOMER'?'ORIGINAL':'WALLET',decided_at:role==='CUSTOMER'?null:timestamp}],next_offset:null},
              capital_cases:role==='SELLER'?[{id:'x',purpose:'CAPITAL_RETURN',status:'PENDING',amount_vnd:'35000'}]:[]})
            }
            if (path==='/wallet/me') return ok({id:null,balance:'0',is_active:false})
            if (path==='/wallet/fundings' && req.method()==='POST') {
              assert(!funding && !demo)
              assert.equal(req.postDataJSON().amount,1500000)
              funding={id:'w04-fixture-funding',status:'PENDING',amount_vnd:1500000}
              return ok(funding)
            }
            if (path==='/wallet/fundings') return ok({available:!demo && !funding,minimum_vnd:12000,maximum_vnd:1700000,
              fundings:funding?[funding]:[],pending_vnd:funding?funding.amount_vnd:0})
            if (path==='/cart') return ok({items:[]})
            if (path==='/seller/finance') return ok({ recognized_net:'250000',recognized_outside_platform:'140000',available:'90000',pending_estimate:'220000',
              reserved:'20000',withdrawn:'0',reconciliation_difference:'0',legacy_funding_unclassified:'0',restricted_funding:'1035000' })
            if (path==='/seller/finance/history') return ok({ledger:[],refunds:[],settlements:[]})
            if (path==='/seller/shop') return ok({id:11,name:'Cửa hàng TEST',status:'ACTIVE'})
            if (path==='/seller/finance/mis') return ok({rows:[],trends:[],top_products:[],wallet:{},summary:{}})
            if (path==='/drivers/me') return ok({id:11,full_name:actorName.DRIVER,status:'AVAILABLE',total_deliveries:1,total_earnings:9000})
            if (path==='/drivers/earnings') return ok({entries:[],total_earnings:9000})
            if (path==='/drivers/wallet') return ok({available:9000,credited:9000,withdrawn:0,reserved:0,banks:[],withdrawals:[]})
            if (path==='/orders/32') return ok({id:32,status:'DELIVERED',created_at:timestamp,total_amount:70000,payment_status:'PAID',
              seller_orders:[],payment:{method:'PAYOS',status:'PAID'}})
            if (path.endsWith('/refund-cases')) return ok({ items:[{case_id:'refund-customer',parcel_id:28,status:'PENDING',
              amount_vnd:'45000',goods_vnd:'35000',freight_vnd:'10000',received_vnd:null, payment_method:'PAYOS',
              destination:consent?'WALLET':'ORIGINAL',consent_available:!consent}] })
            if (path.endsWith('/wallet-consent')) {
              if (demo) return fail(403)
              assert(req.headers()['idempotency-key'])
              consents++
              consent=true
              return ok({case_id:'refund-customer',destination:'WALLET',accepted_at:timestamp})
            }
            if (path==='/admin/finance/w04/overview') return ok({known_net_vnd:'1956000',gap_vnd:'2310000',problems:[],
              journal_debit_vnd:'1956000',journal_credit_vnd:'1956000',liabilities:{driver_reimbursement:'30000'}})
            if (path==='/admin/finance/w04/reviews') return ok({items:[{id:'review-w04',transaction_id:'receipt-test',
              amount_vnd:'1500000',status:reviewed?'RELEASED':'PENDING',action:'RELEASE',maker_id:15,evidence_version:1,verifier_id:15,
              maker_reason:'EVIDENCE_VERIFIED',maker_evidence:'fixture-original',created_at:timestamp,reason:'AMOUNT_MISMATCH',
              checker_id:reviewed?16:null,policy_owner_role:'CUSTOMER',policy_rule_ids:['policy-fixture']}],next_offset:null})
            if (path==='/admin/finance/w03/funding-reviews/review-w04/decision') {
              if (id!==16 || demo) return fail(403)
              assert.equal(req.postDataJSON().amount_vnd,1500000)
              assert.equal(req.postDataJSON().evidence_version,1)
              decisions++
              reviewed=true
              return ok({id:'review-w04',status:'RELEASED'})
            }
            if (path==='/admin/finance/w04/refunds') return ok({items:[],next_offset:null})
            if (path==='/admin/summary') return ok({total_orders:0,delivered_orders:0})
            if (path==='/admin/mis/finance') return fail(503)
            if (path==='/admin/finance/drivers') return ok({banks:[],withdrawals:[]})
            if (path==='/admin/finance/approval-policy') return ok({single_admin:false})
            return ok([])
          })
          const url={CUSTOMER:'/wallet',SELLER:'/seller?tab=finance',DRIVER:'/driver',ADMIN:'/admin?tab=sellerFinance'}[role]
          const section=page.getByRole('region',{name:role==='ADMIN'?'Đối soát ví':'Chi tiết ví'})
          const login=async()=>{
            await page.goto(origin+'/login')
            await page.getByLabel('Email',{exact:true}).fill('w04-test-'+(role==='ADMIN'?adminId:ids[role])+'@example.invalid')
            await page.getByLabel('Mật khẩu',{exact:true}).fill('fixture-no-live-password')
            await page.locator('form').getByRole('button',{name:'Đăng nhập',exact:true}).click()
            await page.waitForURL(current=>current.pathname!=='/login')
            await page.goto(origin+url)
          }
          await login()
          if (role==='DRIVER') await page.locator('.driverTabs').getByRole('button',{name:'Thu nhập',exact:true}).click()
          try {
            await section.getByText(role==='ADMIN'?'Nghĩa vụ đã xác định':'Lịch sử hoàn tiền',{exact:true}).waitFor()
          } catch(error) {
            throw new Error(role+' '+width+' · '+[...errors,...reactErrors].join(' | ')+' · '+(await page.evaluate(()=>document.body.innerText)).slice(0,350),{cause:error})
          }
          if (role==='ADMIN') {
            await section.getByText(/1\.500\.000.*Chờ xử lý/).click()
            await section.getByText('Cần Financial Admin khác xác nhận.').waitFor()
            assert.equal(await section.getByRole('button',{name:'Xác nhận kết quả'}).count(),0)
          }
          await section.scrollIntoViewIfNeeded()
          assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),role+' '+width)
          assert.equal(await section.getByText(/NaN/).count(),0)
          if (evidence) await page.screenshot({path:join(evidence,role.toLowerCase()+'-'+width+'.png')})
          if (role==='CUSTOMER') {
            await page.getByRole('button',{name:'Nạp tiền',exact:true}).click()
            await page.locator('#wallet-topup-amount').fill('1500000')
            await page.getByRole('button',{name:'Tạo mã VietQR'}).click()
            await page.getByText(/Tiền nạp đang chờ xác nhận/).waitFor()
            assert.equal(await page.getByRole('button',{name:'Nạp tiền',exact:true}).count(),0)
            await page.route('**/finance/w04/wallet*',async route=>{
              await new Promise(resolve=>setTimeout(resolve,50))
              await route.fulfill({status:503,json:{detail:'fixture'}})
            })
            await page.reload()
            await section.getByRole('alert').getByText(/dịch vụ tài chính đang tạm dừng/i).waitFor()
            assert.equal(await section.getByText('Số dư khả dụng').count(),0)
            await page.unroute('**/finance/w04/wallet*')
            await section.getByRole('button',{name:'Tải lại'}).click()
            await section.getByText('Số dư khả dụng').waitFor()
            await page.goto(origin+'/orders/32')
            const order=page.getByRole('region',{name:'Hoàn tiền đơn hàng'})
            await order.getByRole('checkbox').check()
            const accept=order.getByRole('button',{name:'Đồng ý nhận về ví'})
            await accept.evaluate(button=>{ button.click(); button.click() })
            await order.getByText(/hồ sơ vẫn chờ xử lý/i).waitFor()
            assert.equal(consents,1)
            await accept.waitFor({state:'hidden'})
          }
          if (role==='ADMIN') {
            adminId=16
            await page.evaluate(()=>sessionStorage.clear())
            await login()
            await section.getByText(/1\.500\.000.*Chờ xử lý/).click()
            const decisionForm=section.locator('form').filter({has:page.getByRole('button',{name:'Xác nhận kết quả'})})
            await decisionForm.getByLabel('Số tiền đã kiểm chứng (VND)').fill('1500000')
            await decisionForm.getByLabel('Mã lý do').fill('fixture-checked')
            await decisionForm.getByLabel('Mã chứng từ').fill('fixture-checked-evidence')
            await decisionForm.getByRole('button',{name:'Xác nhận kết quả'}).evaluate(button=>{button.click();button.click()})
            await section.getByText(/1\.500\.000.*Đã giải phóng/).waitFor()
            assert.equal(decisions,1)
            demo=true
            await page.reload()
            await page.getByText('Chế độ trình diễn · Chỉ xem thông tin tài chính.').waitFor()
            await section.getByRole('button',{name:'Hoàn tiền',exact:true}).click()
            await section.getByText('Chưa có hồ sơ trong nhóm này.').waitFor()
            assert.equal(await section.getByText('Lập hồ sơ hoàn vào ví nhà bán hoặc tài xế').count(),0)
          }
          assert.deepEqual(errors,[],role+' '+width)
          console.log('PASS W04 browser',role,width)
        } finally { await context.close() }
      }
    }
  } finally {
    await browser.close()
    await server.close()
  }
})
